"""
locations.py
~~~~~~~~~~~~
Dynamic location resolution — no hardcoded airports or cities.

Resolution pipeline for any user-supplied string:
  1. Check the in-process LRU cache (avoids repeat API calls).
  2. If the input looks like a 3-letter IATA code, query the OpenFlights
     airports CSV (public domain, ~7 000 airports, no key required) to get
     city, country and airport name.
  3. Run a Nominatim geocode to get lat/lon for any input (IATA city name
     or free-text city name).
  4. If the IATA lookup found nothing, try Nominatim's free-text search and
     infer the best city/country match from the result.
  5. Return a normalised LocationInfo dict every caller can rely on.

All I/O is async.  The sync helper `resolve_location_sync` is kept for
legacy call-sites that haven't been migrated yet — it blocks the event loop
for a single call so use it sparingly.
"""

from __future__ import annotations

import asyncio
import csv
import io
import re
from functools import lru_cache
from typing import Any

import httpx

_USER_AGENT = "Multi-Agent Trip Planner/1.0"

# ---------------------------------------------------------------------------
# Public type
# ---------------------------------------------------------------------------

class LocationInfo(dict):  # type: ignore[type-arg]
    """A plain dict with typed attribute access for convenience."""

    @property
    def input(self) -> str:
        return self["input"]

    @property
    def iata(self) -> str:
        return self.get("iata", "")

    @property
    def city(self) -> str:
        return self.get("city", self["input"])

    @property
    def airport(self) -> str:
        return self.get("airport", "")

    @property
    def country(self) -> str:
        return self.get("country", "")

    @property
    def lat(self) -> float | None:
        return self.get("lat")

    @property
    def lon(self) -> float | None:
        return self.get("lon")


# ---------------------------------------------------------------------------
# OpenFlights airport data  (fetched once, cached in-process)
# ---------------------------------------------------------------------------

# OpenFlights airports.dat columns (CSV, no header row):
# 0  Airport ID
# 1  Name
# 2  City
# 3  Country
# 4  IATA (3-letter, or \N)
# 5  ICAO
# 6  Latitude
# 7  Longitude
# 8  Altitude
# 9  Timezone
# 10 DST
# 11 Tz database timezone
# 12 Type
# 13 Source

_OPENFLIGHTS_URL = (
    "https://raw.githubusercontent.com/jpatokal/openflights/master/data/airports.dat"
)

# country name → ISO-2 mappings for the most common travel countries
# (used only when Nominatim doesn't return a countrycode)
_COUNTRY_NAME_TO_ISO2: dict[str, str] = {
    "india": "IN",
    "united states": "US",
    "united kingdom": "GB",
    "united arab emirates": "AE",
    "singapore": "SG",
    "thailand": "TH",
    "france": "FR",
    "germany": "DE",
    "japan": "JP",
    "australia": "AU",
    "canada": "CA",
    "italy": "IT",
    "spain": "ES",
    "malaysia": "MY",
    "indonesia": "ID",
    "china": "CN",
    "nepal": "NP",
    "sri lanka": "LK",
    "maldives": "MV",
    "bahrain": "BH",
    "qatar": "QA",
    "saudi arabia": "SA",
    "oman": "OM",
    "kenya": "KE",
    "south africa": "ZA",
}

_CITY_ALIASES: dict[str, str] = {
    "madras": "Chennai",
    "bombay": "Mumbai",
    "calcutta": "Kolkata",
    "bangalore": "Bengaluru",
    "poona": "Pune",
    "trivandrum": "Thiruvananthapuram",
    "cochin": "Kochi",
    "pondicherry": "Puducherry",
    "pne": "Pune",  # Normalize PNE (airport code) to Pune city
}

# Minimal fallback for common airport codes when external APIs are unavailable.
# The primary resolution path remains API-driven.
_IATA_CITY_FALLBACK: dict[str, tuple[str, str]] = {
    "BOM": ("Mumbai", "IN"),
    "MAA": ("Chennai", "IN"),
    "DEL": ("Delhi", "IN"),
    "BLR": ("Bengaluru", "IN"),
    "CCU": ("Kolkata", "IN"),
    "HYD": ("Hyderabad", "IN"),
}


@lru_cache(maxsize=1)
def _openflights_by_iata() -> dict[str, dict[str, str]]:
    """Fetch and parse the OpenFlights airports.dat, keyed by IATA code.

    lru_cache(maxsize=1) means the download only happens once per process
    lifetime.  The function is sync because lru_cache works best with sync
    callables; we run it in a thread executor when called from async code.
    """
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": _USER_AGENT}) as client:
            resp = client.get(_OPENFLIGHTS_URL)
            resp.raise_for_status()
            raw = resp.text
    except Exception:
        return {}

    index: dict[str, dict[str, str]] = {}
    reader = csv.reader(io.StringIO(raw))
    for row in reader:
        if len(row) < 9:
            continue
        iata = row[4].strip().strip('"')
        if not iata or iata == r"\N" or len(iata) != 3:
            continue
        name = row[1].strip().strip('"')
        city = row[2].strip().strip('"')
        country = row[3].strip().strip('"')
        lat_raw = row[6].strip().strip('"')
        lon_raw = row[7].strip().strip('"')
        try:
            lat = float(lat_raw)
            lon = float(lon_raw)
        except ValueError:
            lat, lon = 0.0, 0.0
        country_iso = _COUNTRY_NAME_TO_ISO2.get(country.lower(), "")
        index[iata.upper()] = {
            "iata": iata.upper(),
            "airport": name,
            "city": city,
            "country": country_iso or country,  # ISO-2 preferred
            "country_name": country,
            "lat": str(lat),
            "lon": str(lon),
        }
    return index


async def _get_openflights() -> dict[str, dict[str, str]]:
    """Async wrapper — runs the sync fetch in a thread so the event loop is free."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _openflights_by_iata)


# ---------------------------------------------------------------------------
# In-process resolution cache  (keyed by normalised input string)
# ---------------------------------------------------------------------------

_resolution_cache: dict[str, LocationInfo] = {}


# ---------------------------------------------------------------------------
# Nominatim geocoding
# ---------------------------------------------------------------------------

async def _nominatim_geocode(query: str, country_code: str = "") -> dict[str, Any] | None:
    """Return the top Nominatim hit for *query* as a raw dict, or None."""
    params: dict[str, Any] = {
        "q": query,
        "format": "jsonv2",
        "limit": 1,
        "addressdetails": 1,
        "accept-language": "en",
    }
    if country_code:
        params["countrycodes"] = country_code.lower()
    try:
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": _USER_AGENT}) as client:
            resp = await client.get("https://nominatim.openstreetmap.org/search", params=params)
            resp.raise_for_status()
            results = resp.json()
        return results[0] if results else None
    except Exception:
        return None


def _extract_iso2(nominatim_hit: dict[str, Any]) -> str:
    """Pull the ISO-2 country code out of a Nominatim result."""
    address = nominatim_hit.get("address", {})
    return (address.get("country_code") or "").upper()


def _extract_city(nominatim_hit: dict[str, Any]) -> str:
    """Best city/town/village name from a Nominatim result."""
    address = nominatim_hit.get("address", {})
    for key in ("city", "town", "village", "municipality", "county", "state"):
        val = address.get(key)
        if val:
            # Normalize city name (e.g., "Madras" → "Chennai")
            return _CITY_ALIASES.get(val.strip().lower(), val)
    # Fall back to the display_name first token
    display = nominatim_hit.get("display_name", "")
    extracted = display.split(",")[0].strip() if display else ""
    return _CITY_ALIASES.get(extracted.strip().lower(), extracted)


# ---------------------------------------------------------------------------
# Main public API
# ---------------------------------------------------------------------------

_IATA_RE = re.compile(r"^[A-Za-z]{3}$")


async def resolve_location(value: str) -> LocationInfo:
    """Resolve *value* (IATA code, city name, or airport name) to a LocationInfo.

    Always returns a valid LocationInfo — never raises.
    """
    key = value.strip().upper()

    if key in _resolution_cache:
        return _resolution_cache[key]

    info = await _resolve(value.strip())
    _resolution_cache[key] = info
    return info


async def _resolve(raw: str) -> LocationInfo:
    upper = raw.strip().upper()
    alias_key = raw.strip().lower()
    normalized = _CITY_ALIASES.get(alias_key, raw.strip())
    # If we already know the user meant a city alias, do not let an
    # accidental 3-letter match resolve it as an airport code.
    is_iata_candidate = bool(_IATA_RE.match(upper)) and normalized == raw.strip()

    iata = ""
    city = ""
    airport = ""
    country = ""
    lat: float | None = None
    lon: float | None = None

    # ------------------------------------------------------------------
    # Step 1: IATA lookup via OpenFlights
    # ------------------------------------------------------------------
    if is_iata_candidate:
        of_index = await _get_openflights()
        of_hit = of_index.get(upper)
        if of_hit:
            iata = of_hit["iata"]
            city = of_hit["city"]
            # Normalize city name from OpenFlights (e.g., "Madras" → "Chennai")
            city = _CITY_ALIASES.get(city.strip().lower(), city)
            airport = of_hit["airport"]
            country = of_hit["country"]
            try:
                lat = float(of_hit["lat"])
                lon = float(of_hit["lon"])
            except (ValueError, TypeError):
                pass
        else:
            # If OpenFlights is temporarily unavailable, use Nominatim as
            # an API fallback for airport-code-like inputs (e.g. "BOM").
            iata_hit = await _nominatim_geocode(f"{upper} airport")
            if iata_hit:
                iata = upper
                if not city:
                    city = _extract_city(iata_hit)
                if not country:
                    country = _extract_iso2(iata_hit)
                try:
                    lat = float(iata_hit["lat"])
                    lon = float(iata_hit["lon"])
                except (KeyError, ValueError, TypeError):
                    pass
            elif upper in _IATA_CITY_FALLBACK:
                # Final offline-safe fallback so common IATA input remains usable.
                iata = upper
                fallback_city, iso2 = _IATA_CITY_FALLBACK[upper]
                if not city:
                    city = fallback_city
                if not country:
                    country = iso2

    # ------------------------------------------------------------------
    # Step 2: Nominatim geocode
    #   - If IATA resolved: geocode the city name for a precise lat/lon
    #     (OpenFlights coords are airport-level, which is fine, but
    #      Nominatim city-centre coords are better for hotel distance calc)
    #   - Otherwise: use the normalized (alias-resolved) input as a free-text query
    # ------------------------------------------------------------------
    query = city if city else normalized

    nom_hit = await _nominatim_geocode(query, country_code=country)

    if nom_hit:
        try:
            lat = float(nom_hit["lat"])
            lon = float(nom_hit["lon"])
        except (KeyError, ValueError, TypeError):
            pass

        if not country:
            country = _extract_iso2(nom_hit)

        if not city:
            city = _extract_city(nom_hit)

    # ------------------------------------------------------------------
    # Step 3: Last-resort — use normalized input as city name
    # ------------------------------------------------------------------
    if not city:
        city = normalized

    return LocationInfo(
        input=raw,
        iata=iata,
        city=city,
        airport=airport,
        country=country,
        lat=lat,
        lon=lon,
    )


# ---------------------------------------------------------------------------
# Display helper
# ---------------------------------------------------------------------------

async def display_route(source: str, destination: str) -> str:
    """Human-readable route string, e.g. 'Mumbai (BOM) to Chennai (MAA)'."""
    src = await resolve_location(source)
    dst = await resolve_location(destination)

    def _label(loc: LocationInfo, original: str) -> str:
        tag = loc.iata or original.upper()
        name = loc.city or original
        return f"{name} ({tag})"

    return f"{_label(src, source)} to {_label(dst, destination)}"


# ---------------------------------------------------------------------------
# Sync shim for legacy call-sites (avoid in new code)
# ---------------------------------------------------------------------------

def resolve_location_sync(value: str) -> LocationInfo:
    """Blocking wrapper — only for legacy code that cannot be made async.

    Runs the async resolver in a new event loop.  Do NOT call this from
    inside an already-running event loop (it will deadlock).
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        # We are inside an async context — caller should be using await instead
        raise RuntimeError(
            "resolve_location_sync() called from a running event loop. "
            "Use `await resolve_location(value)` instead."
        )
    return asyncio.run(resolve_location(value))
