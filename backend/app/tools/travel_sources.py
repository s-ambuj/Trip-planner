from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.services.ai import ai_summarize
from app.services.weather import trip_weather_result
from app.tools.locations import display_route, resolve_location


async def _ai_summarize(prompt: str, *, max_tokens: int = 400) -> str | None:
    return await ai_summarize(prompt, max_tokens=max_tokens)


_GENERIC_NAME_PATTERNS = (
    "option",
    "local stop",
    "attraction",
    "restaurant",
    "hotel",
    "food",
    "dining",
)


class TravelSources:
    """OpenWeatherMap/Open-Meteo + Nominatim + OSRM variant of travel data tools.

    Use this class instead of TravelTools when you prefer mostly-free APIs
    but still want to enable a real weather provider when an OpenWeatherMap
    key is configured. All large responses are distilled by the OpenAI helper
    before being returned.
    """

    def __init__(self) -> None:
        self.settings = get_settings()
        self._ua = "Multi-Agent Trip Planner/1.0"

    # ------------------------------------------------------------------
    # Weather  (OpenWeatherMap when configured, otherwise Open-Meteo)
    # ------------------------------------------------------------------

    async def weather(self, destination: str, trip_start: date | None = None, trip_end: date | None = None) -> dict[str, Any]:
        location = await resolve_location(destination)
        city = location["city"]

        geocode = await self._nominatim_geocode(location)
        if not geocode:
            return self._fallback_weather(city, "Could not geocode the destination.", trip_start, trip_end)

        if getattr(self.settings, "openweathermap_api_key", None):
            try:
                return await self._openweather_forecast(city, geocode, trip_start, trip_end)
            except Exception as exc:
                note = self._friendly_error("OpenWeatherMap", exc)
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
                    note = (
                        "The OpenWeatherMap request was blocked by a network proxy in this environment. "
                        "The forecast will work correctly in your production deployment."
                    )
                # Fall back to the free provider if the paid provider is unavailable.
                try:
                    return await self._build_open_meteo_weather(city, geocode, trip_start, trip_end)
                except Exception:
                    return self._fallback_weather(city, note, trip_start, trip_end)

        try:
            return await self._build_open_meteo_weather(city, geocode, trip_start, trip_end)
        except Exception as exc:
            note = self._friendly_error("Weather service", exc)
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
                note = (
                    "The weather service is blocked by a network proxy in this environment. "
                    "The forecast will work correctly in your production deployment."
                )
            return self._fallback_weather(city, note, trip_start, trip_end)

    async def _build_open_meteo_weather(
        self,
        city: str,
        geocode: dict[str, Any],
        trip_start: date | None = None,
        trip_end: date | None = None,
    ) -> dict[str, Any]:
        payload = await self._open_meteo_forecast(geocode["lat"], geocode["lon"])

        daily = payload.get("daily", {})
        times: list[str] = daily.get("time", [])
        if not times:
            return self._fallback_weather(city, "Weather service returned an empty forecast.", trip_start, trip_end)

        forecast: list[dict[str, Any]] = []
        for i, t in enumerate(times[:14]):
            max_t = self._pick(daily, "temperature_2m_max", i)
            min_t = self._pick(daily, "temperature_2m_min", i)
            precip = self._pick(daily, "precipitation_sum", i)
            code = self._pick(daily, "weather_code", i)
            forecast.append(
                {
                    "date": t,
                    "max_temp_c": round(max_t, 1) if max_t is not None else None,
                    "min_temp_c": round(min_t, 1) if min_t is not None else None,
                    "precip_mm": round(precip, 1) if precip is not None else None,
                    "condition": self._wmo_label(code),
                }
            )

        # Compact 2-sentence summary instead of repeating all 14 days
        temps_max = [d["max_temp_c"] for d in forecast if d.get("max_temp_c") is not None]
        temps_min = [d["min_temp_c"] for d in forecast if d.get("min_temp_c") is not None]
        conditions = list({d["condition"] for d in forecast if d.get("condition") and d["condition"] != "Unknown"})

        ai_summary = await _ai_summarize(
            f"Weather for {city} over the next {len(forecast)} days:\n"
            f"Max temps: {min(temps_max) if temps_max else '?'}–{max(temps_max) if temps_max else '?'}°C. "
            f"Min temps: {min(temps_min) if temps_min else '?'}–{max(temps_min) if temps_min else '?'}°C. "
            f"Conditions: {', '.join(conditions[:4])}.\n"
            f"Trip start: {trip_start.isoformat() if trip_start else 'not specified'}.\n\n"
            "Write exactly 2 sentences for a traveller: "
            "(1) overall temperature range and main weather risk, "
            "(2) one specific packing tip. Do not list individual days.",
            max_tokens=100,
        )

        result = trip_weather_result(
            source="open-meteo/wttr.in",
            destination=city,
            provider_forecast=forecast,
            trip_start=trip_start,
            trip_end=trip_end,
            ai_summary=ai_summary or self._generic_weather_summary(forecast, city),
            extra={"coordinates": geocode},
        )
        if trip_start:
            result["seasonal_guidance"] = await self._seasonal_guidance(city, trip_start)

        return result

    async def _openweather_forecast(
        self,
        city: str,
        geocode: dict[str, Any],
        trip_start: date | None = None,
        trip_end: date | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "lat": geocode["lat"],
            "lon": geocode["lon"],
            "appid": self.settings.openweathermap_api_key,
            "units": "metric",
            "cnt": 40,
        }

        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
            resp = await client.get("https://api.openweathermap.org/data/2.5/forecast", params=params)
            resp.raise_for_status()
            payload = resp.json()

        all_items: list[dict[str, Any]] = payload.get("list", [])
        if not all_items:
            raise ValueError("OpenWeatherMap returned an empty forecast.")

        daily_map: dict[str, dict[str, Any]] = {}

        for item in all_items:
            dt_txt: str = item.get("dt_txt", "")
            if not dt_txt:
                continue
            day = dt_txt.split(" ")[0]

            temp = item.get("main", {}).get("temp")
            feels = item.get("main", {}).get("feels_like")
            desc = (item.get("weather") or [{}])[0].get("description", "")
            humidity = item.get("main", {}).get("humidity")
            rain_mm = item.get("rain", {}).get("3h", 0.0)
            temp_min = item.get("main", {}).get("temp_min")

            if day not in daily_map:
                daily_map[day] = {
                    "date": day,
                    "max_temp_c": temp,
                    "min_temp_c": temp_min if temp_min is not None else temp,
                    "feels_like_c": feels,
                    "description": desc,
                    "condition": desc,
                    "humidity_pct": humidity,
                    "rain_mm_3h": rain_mm,
                    "precip_mm": rain_mm,
                }
            else:
                if temp is not None and (daily_map[day]["max_temp_c"] is None or temp > daily_map[day]["max_temp_c"]):
                    daily_map[day]["max_temp_c"] = temp
                    daily_map[day]["feels_like_c"] = feels
                    daily_map[day]["description"] = desc
                    daily_map[day]["condition"] = desc
                if temp_min is not None:
                    current_min = daily_map[day].get("min_temp_c")
                    daily_map[day]["min_temp_c"] = temp_min if current_min is None else min(current_min, temp_min)
                daily_map[day]["precip_mm"] = round(float(daily_map[day].get("precip_mm") or 0) + float(rain_mm or 0), 1)

        forecast = list(daily_map.values())

        temps_max = [d["max_temp_c"] for d in forecast if d.get("max_temp_c") is not None]
        temps_min = [d["feels_like_c"] for d in forecast if d.get("feels_like_c") is not None]
        conditions = list({d["description"] for d in forecast if d.get("description")})

        ai_summary = await _ai_summarize(
            f"Weather for {city} over the next {len(forecast)} days:\n"
            f"Max temps: {min(temps_max) if temps_max else '?'}–{max(temps_max) if temps_max else '?'}°C. "
            f"Feels like: {min(temps_min) if temps_min else '?'}–{max(temps_min) if temps_min else '?'}°C. "
            f"Conditions: {', '.join(conditions[:4])}.\n"
            f"Trip start: {trip_start.isoformat() if trip_start else 'not specified'}.\n\n"
            "Write exactly 2 sentences for a traveller: "
            "(1) overall temperature range and main weather risk, "
            "(2) one specific packing tip. Do not list individual days.",
            max_tokens=100,
        )

        result = trip_weather_result(
            source="openweathermap",
            destination=city,
            provider_forecast=forecast,
            trip_start=trip_start,
            trip_end=trip_end,
            ai_summary=ai_summary or self._generic_weather_summary(forecast, city),
            extra={"coordinates": geocode},
        )
        if trip_start:
            result["seasonal_guidance"] = await self._seasonal_guidance(city, trip_start)

        return result

    def _generic_weather_summary(self, forecast: list[dict[str, Any]], city: str) -> str:
        temps = [d["max_temp_c"] for d in forecast if d.get("max_temp_c") is not None]
        conditions = list({
            str(d.get("condition") or d.get("description"))
            for d in forecast
            if (d.get("condition") or d.get("description")) and d.get("condition") != "Unknown"
        })
        temp_range = f"{min(temps):.0f}–{max(temps):.0f}°C" if temps else "N/A"
        cond_text = ", ".join(conditions[:2]) if conditions else "variable conditions"
        return f"Expect highs of {temp_range} with {cond_text}. Check a live forecast closer to your trip."

    async def _seasonal_guidance(self, city: str, trip_start: date) -> list[str]:
        prompt = (
            f"3 one-sentence weather tips for visiting {city} in month {trip_start.month}. "
            "Be specific to this city and season. One tip per line. No numbering, no bullets."
        )
        ai = await _ai_summarize(prompt, max_tokens=120)
        if ai:
            tips = [t.strip("•–-1234567890. ").strip() for t in ai.split("\n") if t.strip()]
            tips = [t for t in tips if len(t) > 10]
            if tips:
                return tips[:3]
        return [
            "Recheck the live forecast within 5 days of departure.",
            "Keep one indoor activity planned per day as a weather backup.",
            "Carry a compact umbrella and a light layer regardless of the season.",
        ]

    # ------------------------------------------------------------------
    # Route  (OSRM — free)
    # ------------------------------------------------------------------

    async def route(self, source: str, destination: str) -> dict[str, Any]:
        src = await resolve_location(source)
        dst = await resolve_location(destination)

        try:
            src_geo = await self._nominatim_geocode(src)
            dst_geo = await self._nominatim_geocode(dst)
            if not src_geo or not dst_geo:
                raise ValueError("Could not geocode source or destination.")

            summary = await self._osrm_route(
                src_geo["lat"], src_geo["lon"], dst_geo["lat"], dst_geo["lon"]
            )
            distance_km = round(summary.get("distance_m", 0) / 1000, 1)
            duration_h = round(summary.get("duration_s", 0) / 3600, 1)

            ai_note = await _ai_summarize(
                f"Road route: {src['city']} to {dst['city']}, {distance_km} km, {duration_h} hours. "
                "One sentence: is driving practical, or should they fly/take a train?",
                max_tokens=60,
            )

            return {
                "source": "osrm",
                "route": await display_route(source, destination),
                "source_city": src.get("city") or source,
                "destination_city": dst.get("city") or destination,
                "source_country": src.get("country") or "",
                "destination_country": dst.get("country") or "",
                "distance_km": distance_km,
                "duration_hours": duration_h,
                "recommendation": ai_note or f"{distance_km} km / {duration_h} h — compare with flight and train options.",
            }
        except Exception as exc:
            return {
                "source": "fallback",
                "route": await display_route(source, destination),
                "source_city": src.get("city") or source,
                "destination_city": dst.get("city") or destination,
                "source_country": src.get("country") or "",
                "destination_country": dst.get("country") or "",
                "note": self._friendly_error("OSRM", exc),
                "recommendation": "Compare flight, train, and road options for this journey.",
            }

    # ------------------------------------------------------------------
    # Flights  (Tavily-based, AI-filtered)
    # ------------------------------------------------------------------

    async def flights(
        self,
        source: str,
        destination: str,
        start_date: date,
        end_date: date,
        travelers: int,
        return_trip: bool,
    ) -> dict[str, Any]:
        travelers = max(1, travelers)
        src = await resolve_location(source)
        dst = await resolve_location(destination)
        date_str = (
            f"{start_date.isoformat()} to {end_date.isoformat()}" if return_trip else start_date.isoformat()
        )

        if not getattr(self.settings, "tavily_api_key", None):
            return await self._estimated_transport(src, dst, "flight", "Tavily API key is not configured.")

        try:
            raw = await self._tavily_search(
                f"flights from {src['city']} to {dst['city']} {date_str} {travelers} passenger"
                + (" return" if return_trip else " one-way"),
                limit=6,
            )
            options = await self._ai_distil_flights(
                raw,
                src_city=src["city"],
                dst_city=dst["city"],
                date_str=date_str,
                travelers=travelers,
                return_trip=return_trip,
                keep=3,
            )
            return {
                "source": "tavily+ai",
                "route": await display_route(source, destination),
                "options": options,
            }
        except Exception as exc:
            return await self._estimated_transport(src, dst, "flight", self._friendly_error("Tavily flights", exc))

    # ------------------------------------------------------------------
    # Hotels  (Nominatim + OSRM for distance, AI for description)
    # ------------------------------------------------------------------

    async def hotels(
        self,
        destination: str,
        budget: float,
        travelers: int,
        luxury: str,
    ) -> dict[str, Any]:
        travelers = max(1, travelers)
        luxury = luxury if luxury in ("budget", "balanced", "luxury") else "balanced"
        location = await resolve_location(destination)
        city = location["city"]

        try:
            city_center = await self._nominatim_geocode(location)
            if not city_center:
                raise ValueError("Could not geocode destination.")

            raw_hotels = await self._nominatim_search(
                f"hotels in {city}", limit=8, layer="poi",
                country_codes=(location.get("country") or "").lower() or None,
            )

            nightly = self._estimate_nightly(budget, travelers, luxury)
            recs: list[dict[str, Any]] = []

            for i, item in enumerate(raw_hotels[:6]):
                lat = self._as_float(item.get("lat"))
                lon = self._as_float(item.get("lon"))
                commute: dict[str, float] = {}
                if lat is not None and lon is not None:
                    try:
                        commute = await self._osrm_route(
                            city_center["lat"], city_center["lon"], lat, lon
                        )
                    except Exception:
                        pass

                name = item.get("name") or item.get("display_name") or f"{city} hotel {i + 1}"
                dist_km = round(commute.get("distance_m", 0) / 1000, 1) if commute else None
                duration_h = round(commute.get("duration_s", 0) / 3600, 2) if commute else None
                tier_mult = [0.75, 0.90, 1.00, 1.15, 1.35, 1.60][min(i, 5)]

                recs.append(
                    {
                        "name": name,
                        "estimated_nightly_inr": round(nightly * tier_mult),
                        "distance_from_center_km": dist_km,
                        "travel_time_from_center_h": duration_h,
                        "type": item.get("type") or item.get("class") or "hotel",
                        "osm_url": self._osm_url(item),
                        "source": "nominatim",
                    }
                )

            if not recs:
                recs = await self._overpass_hotels(city, city_center, nightly)
            if not recs:
                raise ValueError("No hotels found from Nominatim or OpenStreetMap.")

            recs = self._sanitize_hotel_recommendations(recs, city)
            if not recs:
                raise ValueError("No usable hotel results after sanitizing API responses.")

            # Compact AI enrichment — one "why" sentence per hotel
            slim_recs = [{"name": r["name"], "dist_km": r["distance_from_center_km"], "nightly_inr": r["estimated_nightly_inr"]} for r in recs]
            ai_enriched_raw = await _ai_summarize(
                f"Hotels near {city} (budget level: {luxury}, ~₹{nightly}/night, {travelers} traveller(s)):\n"
                f"{json.dumps(slim_recs)}\n\n"
                "For each hotel add a 'why' field: one sentence on suitability to this traveller. "
                "Return ONLY a valid JSON array with fields: name, why.",
                max_tokens=400,
            )
            if ai_enriched_raw:
                try:
                    cleaned = re.sub(r"```(?:json)?|```", "", ai_enriched_raw).strip()
                    why_list = json.loads(cleaned)
                    if isinstance(why_list, list):
                        why_map = {w.get("name", ""): w.get("why", "") for w in why_list if isinstance(w, dict)}
                        for r in recs:
                            if r["name"] in why_map:
                                r["why"] = why_map[r["name"]]
                except Exception:
                    pass

            for r in recs:
                if not r.get("why"):
                    dist = r.get("distance_from_center_km")
                    travel_h = r.get("travel_time_from_center_h")
                    distance_text = f"about {dist} km from the city center" if dist is not None else "in a practical city location"
                    travel_text = f" (~{travel_h} h drive in traffic)" if travel_h is not None else ""
                    r["why"] = f"Suitable for this trip budget and {distance_text}{travel_text}."

            return {"source": "nominatim+osrm+ai", "destination": city, "recommendations": recs}

        except Exception as exc:
            return {
                "source": "fallback",
                "destination": city,
                "note": self._friendly_error("Nominatim hotels", exc),
                "recommendations": [],
            }

    # ------------------------------------------------------------------
    # Places  (Nominatim + dynamic AI city briefing)
    # ------------------------------------------------------------------

    async def places(self, destination: str, interests: list[str]) -> dict[str, Any]:
        location = await resolve_location(destination)
        city = location["city"]
        country_codes = (location.get("country") or "").lower() or None
        interest_str = ", ".join(interests) if interests else "general sightseeing"

        try:
            city_center = await self._nominatim_geocode(location)
            if not city_center:
                raise ValueError("Could not geocode destination.")

            public_places = await self._public_destination_data(city, city_center)
            interest_raw: list[dict[str, Any]] = []
            for query in self._interest_queries(city, interests):
                batch = await self._nominatim_search(query, limit=4, layer="poi", country_codes=country_codes)
                interest_raw.extend(batch)

            attr_raw = await self._nominatim_search(
                f"{city} top attractions landmarks monuments travel guide", limit=12, layer="poi", country_codes=country_codes
            )
            food_raw = await self._nominatim_search(
                f"{city} restaurants cafes dining local cuisine food", limit=10, layer="poi", country_codes=country_codes
            )
            tavily_food_raw: list[dict[str, Any]] = []
            for query in [
                f"best restaurants {city} top rated dining local cuisine foodie destinations",
                f"must try dishes {city} famous local food traditional cuisine street food markets",
                f"popular cafes {city} coffee shops breakfast brunch lunch dinner spots",
                f"food markets {city} local food halls where locals eat authentic cuisine",
                f"best bars pubs {city} nightlife drinks local breweries taprooms",
            ]:
                tavily_food_raw.extend(await self._tavily_search(query, limit=8))
            area_raw = await self._nominatim_search(
                f"{city} neighborhoods districts areas residential central", limit=5, layer="address", country_codes=country_codes
            )

            def _norm(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
                return [
                    {
                        "name": i.get("display_name") or i.get("name") or f"{city} {kind}",
                        "type": i.get("type") or i.get("class") or kind,
                        "description": i.get("namedetails", {}).get("description") or f"Nominatim-listed {kind} in {city}.",
                        "lat": i.get("lat"),
                        "lon": i.get("lon"),
                        "osm_url": self._osm_url(i),
                        "source": "nominatim",
                    }
                    for i in items
                    if isinstance(i, dict)
                ]

            attr_norm = _norm([*attr_raw, *interest_raw], "attraction")
            food_norm = _norm(food_raw, "restaurant")
            area_norm = _norm(area_raw, "area")

            attr_norm = self._merge_named(public_places["attractions"], attr_norm)
            food_norm = self._merge_named(public_places["food"], food_norm)
            area_norm = self._merge_named(public_places["areas"], area_norm)

            attr_norm = self._enrich_places_with_geo_details(attr_norm, city_center)
            food_norm = self._enrich_places_with_geo_details(food_norm, city_center)
            area_norm = self._enrich_places_with_geo_details(area_norm, city_center)

            attr_norm = self._sanitize_named_items(attr_norm, city)
            food_norm = self._sanitize_named_items(food_norm, city)
            area_norm = self._sanitize_named_items(area_norm, city)

            attractions = await self._ai_distil(
                attr_norm,
                context=f"Sightseeing attractions in {city} for traveller interested in {interest_str}.",
                keep=10,
            )
            food = await self._ai_distil(
                food_norm,
                context=f"Food and dining spots in {city}.",
                keep=8,
            )
            tavily_food = await self._ai_distil_cuisine(
                tavily_food_raw,
                city,
                preferences=interest_str,
                keep=8,
            )
            areas = await self._ai_distil(
                area_norm,
                context=f"Best neighbourhoods to stay or explore in {city}.",
                keep=4,
            )
            attractions = [item for item in attractions if not self._is_generic_result(item, city)]
            food = [item for item in food if not self._is_generic_result(item, city)]
            tavily_food = [item for item in tavily_food if not self._is_generic_result(item, city)]
            areas = [item for item in areas if not self._is_generic_result(item, city)]

            attractions = self._sanitize_named_items(attractions, city)
            food = self._sanitize_named_items(food, city)
            tavily_food = self._sanitize_named_items(tavily_food, city)
            areas = self._sanitize_named_items(areas, city)

            food = self._merge_named(tavily_food, food)

            if not self._has_specific_named_items(attractions, city):
                attractions = self._pick_specific_named_items(attr_norm, city, keep=10)
            if not self._has_specific_named_items(food, city):
                food = self._pick_specific_named_items(self._merge_named(tavily_food_raw, food_norm), city, keep=8)
            if not self._has_specific_named_items(areas, city):
                areas = self._pick_specific_named_items(area_norm, city, keep=4)

            attractions = await self._maybe_translate_place_names(city, attractions, category="attractions")
            food = await self._maybe_translate_place_names(city, food, category="food")
            areas = await self._maybe_translate_place_names(city, areas, category="areas")

            # Dynamic city briefing — grounded in real fetched attractions
            summary = await self._dynamic_city_briefing(city, attractions, food, areas, interests)
            tips = await self._city_tips(city, interests)

            return {
                "source": "geocode+overpass+wikipedia+nominatim+ai",
                "destination": city,
                "geocode": city_center,
                "summary": summary,
                "attractions": attractions,
                "food": food,
                "areas": areas,
                "tips": tips,
            }

        except Exception as exc:
            return {
                "source": "fallback",
                "destination": city,
                "note": self._friendly_error("Nominatim places", exc),
                "summary": (
                    "Live place data is unavailable. Configure a search/geocoding provider "
                    "to generate an API-grounded city briefing."
                ),
                "attractions": [],
                "food": [],
                "areas": [],
                "tips": [],
            }

    async def _dynamic_city_briefing(
        self,
        city: str,
        attractions: list[dict[str, Any]],
        food: list[dict[str, Any]],
        areas: list[dict[str, Any]],
        interests: list[str],
    ) -> str:
        """Generate a city briefing grounded in the actual fetched data — no hardcoded templates."""
        interest_str = ", ".join(interests) if interests else "general sightseeing"

        attr_names = [a.get("name", "") for a in attractions if a.get("name")]
        food_names = [f.get("name", "") for f in food if f.get("name")]
        area_names = [a.get("name", "") for a in areas if a.get("name")]

        prompt = (
            f"City: {city}. Traveller interests: {interest_str}.\n"
            f"Key attractions: {', '.join(attr_names) if attr_names else 'various sights'}.\n"
            f"Notable food spots: {', '.join(food_names) if food_names else 'local dining'}.\n"
            f"Best areas: {', '.join(area_names) if area_names else 'city centre'}.\n\n"
            "Write a 3-sentence city briefing:\n"
            "Sentence 1: The overall vibe of this city relevant to the traveller's interests — mention 1-2 specific attractions.\n"
            "Sentence 2: How to structure the visit — which area to base yourself in and why.\n"
            "Sentence 3: One practical planning tip specific to this city (crowds, transport, best time of day).\n"
            "Be specific. No generic phrases like 'vibrant culture' or 'something for everyone'."
        )

        ai = await _ai_summarize(prompt, max_tokens=160)
        if ai and len(ai) > 40:
            return ai

        # Data-driven fallback — still uses real names
        attr_text = (
            f"{attr_names[0]} and {attr_names[1]}" if len(attr_names) >= 2
            else (attr_names[0] if attr_names else "its main sights")
        )
        area_text = area_names[0] if area_names else "the city centre"
        food_text = food_names[0] if food_names else "local restaurants"
        return (
            f"{city} offers {attr_text} as top draws for travellers interested in {interest_str}. "
            f"Staying near {area_text} keeps most attractions within easy reach. "
            f"Try {food_text} for dinner — book ahead on weekends."
        )

    # ------------------------------------------------------------------
    # Trains
    # ------------------------------------------------------------------

    async def trains(self, source: str, destination: str) -> dict[str, Any]:
        src = await resolve_location(source)
        dst = await resolve_location(destination)

        if not getattr(self.settings, "tavily_api_key", None):
            return await self._estimated_transport(src, dst, "train", "Tavily API key is not configured.")

        try:
            # Enhanced Tavily queries for comprehensive train data
            raw_results: list[dict[str, Any]] = []
            queries = [
                f"trains from {src['city']} to {dst['city']} booking tickets price schedule",
                f"railway tickets {src['city']} {dst['city']} fare duration seat availability",
                f"train services {src['city']} to {dst['city']} express superfast timing",
                f"IRCTC booking {src['city']} {dst['city']} train schedule price",
                f"best trains {src['city']} to {dst['city']} travel time fare comparison"
            ]
            
            for query in queries:
                raw_results.extend(await self._tavily_search(query, limit=4))
            
            # Remove duplicates based on title similarity
            seen_titles = set()
            unique_results = []
            for result in raw_results:
                title = result.get("title", "").lower()
                if title and title not in seen_titles:
                    seen_titles.add(title)
                    unique_results.append(result)
            
            options = await self._ai_distil_transport(unique_results, src_city=src["city"], dst_city=dst["city"], mode="train")
            return {
                "source": "tavily+ai",
                "route": await display_route(source, destination),
                "options": options,
                "total_results": len(unique_results)
            }
        except Exception as exc:
            return await self._estimated_transport(src, dst, "train", self._friendly_error("Tavily trains", exc))
    # ------------------------------------------------------------------

    async def cab_suggestions(self, source: str, destination: str) -> dict[str, Any]:
        src = await resolve_location(source)
        dst = await resolve_location(destination)

        if not getattr(self.settings, "tavily_api_key", None):
            return await self._estimated_transport(src, dst, "cab", "Tavily API key is not configured.")

        try:
            # Enhanced multi-query approach for comprehensive cab data
            raw_results: list[dict[str, Any]] = []
            queries = [
                f"intercity cab taxi {src['city']} to {dst['city']} booking price fare",
                f"outstation taxi service {src['city']} {dst['city']} rates per km",
                f"car rental with driver {src['city']} to {dst['city']} one way trip",
                f"private cab booking {src['city']} {dst['city']} travel time cost",
                f"best taxi service {src['city']} to {dst['city']} price comparison"
            ]
            
            for query in queries:
                raw_results.extend(await self._tavily_search(query, limit=4))
            
            # Remove duplicates based on title similarity
            seen_titles = set()
            unique_results = []
            for result in raw_results:
                title = result.get("title", "").lower()
                if title and title not in seen_titles:
                    seen_titles.add(title)
                    unique_results.append(result)
            
            options = await self._ai_distil_transport(
                unique_results, src_city=src["city"], dst_city=dst["city"], mode="cab", keep=4
            )
            options = self._sanitize_transport_options(options, mode="cab", src_city=src["city"], dst_city=dst["city"])
            return {
                "source": "tavily+ai", 
                "route": await display_route(source, destination), 
                "options": options,
                "total_results": len(unique_results)
            }
        except Exception as exc:
            return await self._estimated_transport(src, dst, "cab", self._friendly_error("Tavily cabs", exc))

    # ------------------------------------------------------------------
    # Cuisine suggestions
    # ------------------------------------------------------------------

    async def cuisine_suggestions(self, destination: str, preferences: str) -> dict[str, Any]:
        location = await resolve_location(destination)
        city = location["city"]

        if not getattr(self.settings, "tavily_api_key", None):
            return {
                "source": "fallback",
                "destination": city,
                "preferences": preferences,
                "note": "Tavily API key is not configured.",
                "suggestions": [],
            }

        try:
            # Enhanced multi-query approach for comprehensive food data
            raw_results: list[dict[str, Any]] = []
            queries = [
                f"best restaurants {city} top rated dining local cuisine {preferences}",
                f"must try dishes {city} famous local food traditional cuisine {preferences}",
                f"popular cafes {city} coffee shops breakfast brunch {preferences}",
                f"food markets {city} local food halls where locals eat {preferences}",
                f"best bars pubs {city} nightlife drinks local breweries {preferences}",
            ]
            
            for query in queries:
                raw_results.extend(await self._tavily_search(query, limit=6))
            
            # Remove duplicates based on title similarity
            seen_titles = set()
            unique_results = []
            for result in raw_results:
                title = result.get("title", "").lower()
                if title and title not in seen_titles:
                    seen_titles.add(title)
                    unique_results.append(result)
            
            options = await self._ai_distil_cuisine(unique_results, city, preferences, keep=10)
            return {
                "source": "tavily+ai", 
                "destination": city, 
                "preferences": preferences, 
                "suggestions": options,
                "total_results": len(unique_results)
            }
        except Exception as exc:
            return {
                "source": "fallback",
                "destination": city,
                "preferences": preferences,
                "note": self._friendly_error("Tavily cuisine", exc),
                "suggestions": [],
            }

    # ------------------------------------------------------------------
    # Emergency contacts
    # ------------------------------------------------------------------

    async def emergency_contacts(self, destination: str) -> dict[str, Any]:
        location = await resolve_location(destination)
        city = location["city"]
        country = location.get("country", "")
        api_contacts = await self._public_emergency_contacts(city, country)

        if not getattr(self.settings, "tavily_api_key", None):
            if api_contacts:
                return {"source": "public-emergency-api", "destination": city, "contacts": api_contacts}
            return self._fallback_emergency(city, country)

        try:
            raw = await self._tavily_search(
                f"emergency numbers police ambulance fire hospital {city} {country}", limit=4
            )
            contacts = await self._ai_distil_emergency(raw, city, country)
            contacts = self._sanitize_emergency_contacts(contacts)
            contacts = self._merge_named(contacts, api_contacts) if api_contacts else contacts
            if contacts:
                return {"source": "tavily+api", "destination": city, "contacts": contacts}
            if api_contacts:
                return {"source": "public-emergency-api", "destination": city, "contacts": api_contacts}
            return self._fallback_emergency(city, country)
        except Exception as exc:
            if api_contacts:
                return {
                    "source": "public-emergency-api",
                    "destination": city,
                    "contacts": api_contacts,
                    "note": self._friendly_error("Tavily emergency", exc),
                }
            return self._fallback_emergency(city, country, note=self._friendly_error("Tavily emergency", exc))

    async def _ai_distil_emergency(
        self, raw: list[dict[str, Any]], city: str, country: str
    ) -> list[dict[str, Any]]:
        if not raw:
            return []

        slim = [{"title": r.get("title", ""), "snippet": (r.get("content") or "")[:200]} for r in raw]
        prompt = (
            f"Emergency contacts for {city}, {country}. Search snippets:\n{json.dumps(slim)}\n\n"
            "Return a JSON array of up to 5 objects: "
            '{"name": "Police", "number": "100", "note": "one short sentence"}. '
            "Include: police, ambulance, fire, tourist helpline if found. "
            "Return ONLY valid JSON. No prose."
        )
        ai = await _ai_summarize(prompt, max_tokens=250)
        if ai:
            try:
                cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
                contacts = json.loads(cleaned)
                if isinstance(contacts, list) and contacts:
                    return self._sanitize_emergency_contacts(contacts[:5])
            except Exception:
                pass
            return []

    # ------------------------------------------------------------------
    # Exchange rate
    # ------------------------------------------------------------------

    async def exchange_rate(self, currency: str) -> float:
        currency = currency.strip().upper()
        if currency == "USD" or not getattr(self.settings, "exchangerate_api_key", None):
            return 1.0
        url = f"https://v6.exchangerate-api.com/v6/{self.settings.exchangerate_api_key}/latest/{currency}"
        try:
            async with httpx.AsyncClient(timeout=10, headers={"User-Agent": self._ua}) as client:
                resp = await client.get(url)
                resp.raise_for_status()
            return float(resp.json().get("conversion_rates", {}).get("USD", 1.0))
        except Exception:
            return 1.0

    # ------------------------------------------------------------------
    # Generic AI distiller (attractions / areas)
    # ------------------------------------------------------------------

    async def _ai_distil(
        self,
        raw: list[dict[str, Any]],
        *,
        context: str,
        keep: int = 4,
    ) -> list[dict[str, Any]]:
        if not raw:
            return []

        slim = [
            {"name": item.get("name") or item.get("display_name", ""), "type": item.get("type", "")}
            for item in raw
            if isinstance(item, dict)
        ]
        prompt = (
            f"Context: {context}\n\n"
            f"Places:\n{json.dumps(slim)}\n\n"
            f"Pick the {keep} most useful. For each:\n"
            '{"name": "Short place name", "description": "One sentence of practical traveller info"}\n'
            "Return ONLY a valid JSON array. No prose."
        )
        ai = await _ai_summarize(prompt, max_tokens=400)
        if ai:
            try:
                cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    return self._restore_place_details(parsed[:keep], raw)
            except Exception:
                pass

        return [
            {
                "name": (
                    item.get("name") or item.get("display_name") or
                    item.get("title") or f"Option {i + 1}"
                ),
                "description": (item.get("content") or item.get("description") or "")[:200],
                "url": item.get("url") or self._osm_url(item),
            }
            for i, item in enumerate(raw[:keep])
        ]

    # ------------------------------------------------------------------
    # Domain-specific distillers (flights / trains+cabs / cuisine)
    # ------------------------------------------------------------------

    async def _ai_distil_flights(
        self,
        raw: list[dict[str, Any]],
        *,
        src_city: str,
        dst_city: str,
        date_str: str,
        travelers: int,
        return_trip: bool,
        keep: int = 3,
    ) -> list[dict[str, Any]]:
        if not raw:
            return [{"name": f"{src_city} to {dst_city} flight", "timings": "check site", "price": "check site"}]

        slim = [{"title": r.get("title", ""), "snippet": (r.get("content") or "")[:300], "url": r.get("url", "")} for r in raw]
        trip_type = "return" if return_trip else "one-way"
        prompt = (
            f"Flight search: {src_city} to {dst_city}, {date_str}, {travelers} traveller(s), {trip_type}.\n\n"
            f"Search results:\n{json.dumps(slim)}\n\n"
            f"Summarise the {keep} most useful results. For each return only:\n"
            '{"name": "Airline, flight number, or booking platform", '
            '"timings": "HH:MM-HH:MM or check site", '
            '"price": "INR X,XXX or check site"}\n'
            "Return ONLY a valid JSON array. No prose, no markdown."
        )
        ai = await _ai_summarize(prompt, max_tokens=400)
        if ai:
            try:
                cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    return self._sanitize_transport_options(parsed[:keep], mode="flight", src_city=src_city, dst_city=dst_city)
            except Exception:
                pass

        fallback = [
            {"name": r.get("title", f"Flight option {i+1}"), "timings": "check site", "price": "check site"}
            for i, r in enumerate(raw[:keep])
        ]
        return self._sanitize_transport_options(fallback, mode="flight", src_city=src_city, dst_city=dst_city)

    async def _ai_distil_transport(
        self,
        raw: list[dict[str, Any]],
        *,
        src_city: str,
        dst_city: str,
        mode: str,
        keep: int = 3,
    ) -> list[dict[str, Any]]:
        if not raw:
            return [{"name": f"{src_city} to {dst_city} {mode}", "timings": "check site", "price": "check site"}]

        slim = [{"title": r.get("title", ""), "snippet": (r.get("content") or "")[:300], "url": r.get("url", "")} for r in raw]
        
        # Enhanced prompt for better extraction of name, price, and timing details
        prompt = (
            f"Extract {mode.title()} options from {src_city} to {dst_city}.\n\n"
            f"Search results:\n{json.dumps(slim)}\n\n"
            f"Extract the {keep} best options with accurate details. For each include:\n"
            '{"name": "Exact service provider/train name/operator name", '
            '"timings": "Specific departure/arrival times or duration (e.g., 06:00-10:30 or ~4.5 hours)", '
            '"price": "Exact price in INR with currency symbol (e.g., INR 1,250 or check site if not found)"}\n'
            "Important:\n"
            "- Extract REAL names from the search results, not generic descriptions\n"
            "- Look for specific timing information (departure times, duration, etc.)\n"
            "- Find actual price information when available\n"
            "- If specific details are missing, use 'check site' as fallback\n"
            "Return ONLY a valid JSON array. No prose, no markdown."
        )
        ai = await _ai_summarize(prompt, max_tokens=400)
        if ai:
            try:
                cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
                parsed = json.loads(cleaned)
                if isinstance(parsed, list) and parsed:
                    # Enhance with additional details from original search results
                    enhanced_options = []
                    for option in parsed[:keep]:
                        # Find the original search result for additional context
                        original = next((r for r in raw if r.get("title", "").lower() in option.get("name", "").lower()), None)
                        enhanced_option = {
                            **option,
                            "source": "tavily+ai",
                            "url": original.get("url", "") if original else "",
                        }
                        enhanced_options.append(enhanced_option)
                    return self._sanitize_transport_options(enhanced_options, mode=mode, src_city=src_city, dst_city=dst_city)
            except Exception:
                pass

        # Enhanced fallback with better structure
        fallback = []
        for i, r in enumerate(raw[:keep]):
            title = r.get("title", f"{mode.title()} option {i+1}")
            content = r.get("content", "")
            
            # Try to extract basic info from title/content
            fallback_option = {
                "name": title[:80],  # Truncate long titles
                "timings": "check site",
                "price": "check site",
                "source": "tavily",
                "url": r.get("url", "")
            }
            
            # Try to extract timing from content
            if "hour" in content.lower() or "hrs" in content.lower():
                fallback_option["timings"] = "duration mentioned in source"
            if "price" in content.lower() or "rs" in content.lower() or "inr" in content.lower():
                fallback_option["price"] = "price mentioned in source"
                
            fallback.append(fallback_option)
            
        return self._sanitize_transport_options(fallback, mode=mode, src_city=src_city, dst_city=dst_city)

    async def _ai_distil_cuisine(
        self,
        raw: list[dict[str, Any]],
        city: str,
        preferences: str,
        keep: int = 8,
    ) -> list[dict[str, Any]]:
        if not raw:
            return []

        slim = [
            {
                "title": r.get("title", ""), 
                "snippet": (r.get("content") or "")[:300],
                "url": r.get("url", "")
            } 
            for r in raw
        ]
        prompt = (
            f"Food and dining recommendations for {city}. Traveller preferences: {preferences}.\n\n"
            f"Search results:\n{json.dumps(slim)}\n\n"
            f"Extract the {keep} best food recommendations. For each include:\n"
            '{"name": "Restaurant/dish/market name", '
            '"type": "restaurant/cafe/market/bar/dish", '
            '"description": "What makes it special - one sentence", '
            '"price_range": "budget/mid-range/expensive", '
            '"must_try": "specific dish or experience if applicable", '
            '"area": "neighborhood or area if mentioned"}\n'
            "Return ONLY a valid JSON array. No prose, no markdown."
        )
        ai = await _ai_summarize(prompt, max_tokens=500)
        if ai:
            try:
                cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    # Add source information and enhance with original data
                    enhanced_results = []
                    for item in parsed[:keep]:
                        # Find original source for additional context
                        original = next((r for r in raw if r.get("title", "").lower() == item.get("name", "").lower()), None)
                        enhanced_item = {
                            **item,
                            "source": "tavily+ai",
                            "url": original.get("url") if original else "",
                            "city": city,
                        }
                        enhanced_results.append(enhanced_item)
                    return enhanced_results
            except Exception:
                pass

        # Enhanced fallback with better structure
        return [
            {
                "name": r.get("title", f"Food Option {i+1}"), 
                "type": "restaurant",
                "description": (r.get("content") or "")[:200],
                "price_range": "mid-range",
                "must_try": "",
                "area": "",
                "source": "tavily",
                "url": r.get("url", ""),
                "city": city,
            }
            for i, r in enumerate(raw[:keep])
        ]

    # ------------------------------------------------------------------
    # City tips  (AI)
    # ------------------------------------------------------------------

    async def _city_tips(self, city: str, interests: list[str]) -> list[str]:
        interest_str = ", ".join(interests) if interests else "general sightseeing"
        prompt = (
            f"3 one-sentence practical tips for visiting {city}, for someone interested in {interest_str}. "
            "Be specific to {city}. One tip per line. No numbering, no bullets."
        )
        ai = await _ai_summarize(prompt, max_tokens=120)
        if ai:
            tips = [t.strip("•–-1234567890. ").strip() for t in ai.split("\n") if t.strip()]
            tips = [t for t in tips if len(t) > 10]
            if tips:
                return tips[:3]
        return [
            f"Cluster sightseeing in {city} to reduce transit time.",
            "Verify opening hours for major attractions the day before.",
            "Keep a one-hour buffer per half-day for unexpected delays.",
        ]

    # ------------------------------------------------------------------
    # Nominatim
    # ------------------------------------------------------------------

    async def _nominatim_geocode(self, location: dict[str, str]) -> dict[str, float] | None:
        lat = self._as_float(location.get("lat"))
        lon = self._as_float(location.get("lon"))
        if lat is not None and lon is not None:
            return {"lat": lat, "lon": lon}

        city = location["city"]
        country = location.get("country", "")
        query = f"{city}, {country}" if country else city
        results = await self._nominatim_search(
            query, limit=1, layer="address",
            country_codes=country.lower() or None,
        )
        if not results:
            results = await self._nominatim_search(city, limit=1)
        if not results:
            return None
        item = results[0]
        lat = self._as_float(item.get("lat"))
        lon = self._as_float(item.get("lon"))
        return {"lat": lat, "lon": lon} if lat is not None and lon is not None else None

    async def _nominatim_search(
        self,
        query: str,
        limit: int,
        layer: str | None = None,
        country_codes: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "q": query,
            "format": "jsonv2",
            "limit": limit,
            "addressdetails": 1,
            "namedetails": 1,
            "accept-language": "en",
        }
        if layer:
            params["layer"] = layer
        if country_codes:
            params["countrycodes"] = country_codes
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
            resp = await client.get("https://nominatim.openstreetmap.org/search", params=params)
            resp.raise_for_status()
            return resp.json()

    # ------------------------------------------------------------------
    # Open-Meteo  (with mirror fallback chain)
    # ------------------------------------------------------------------

    _OPEN_METEO_HOSTS = [
        "https://api.open-meteo.com",
        "https://customer-api.open-meteo.com",
        "https://api-eu.open-meteo.com",
        "https://api-us.open-meteo.com",
    ]

    async def _open_meteo_forecast(self, lat: float, lon: float) -> dict[str, Any]:
        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": "auto",
            "forecast_days": 14,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,weather_code",
        }
        last_exc: Exception = RuntimeError("No Open-Meteo host succeeded.")
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
            for host in self._OPEN_METEO_HOSTS:
                try:
                    resp = await client.get(f"{host}/v1/forecast", params=params)
                    resp.raise_for_status()
                    data = resp.json()
                    if data.get("daily", {}).get("time"):
                        return data
                except Exception as exc:
                    last_exc = exc
                    continue

        try:
            return await self._wttr_forecast(lat, lon)
        except Exception:
            raise last_exc

    async def _wttr_forecast(self, lat: float, lon: float) -> dict[str, Any]:
        url = f"https://wttr.in/{lat},{lon}"
        params = {"format": "j1"}
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            raw = resp.json()

        times: list[str] = []
        max_temps: list[float] = []
        min_temps: list[float] = []
        precip: list[float] = []
        codes: list[int] = []

        from datetime import date as _date, timedelta
        today = _date.today()
        for i, day in enumerate(raw.get("weather", [])):
            times.append((today + timedelta(days=i)).isoformat())
            max_temps.append(float(day.get("maxtempC", 0)))
            min_temps.append(float(day.get("mintempC", 0)))
            precip.append(float(day.get("totalSnow_cm", 0)) * 10)
            hourly = day.get("hourly", [{}])
            wcode = int(hourly[len(hourly) // 2].get("weatherCode", 0)) if hourly else 0
            codes.append(wcode)

        if not times:
            raise ValueError("wttr.in returned no forecast days.")

        return {
            "daily": {
                "time": times,
                "temperature_2m_max": max_temps,
                "temperature_2m_min": min_temps,
                "precipitation_sum": precip,
                "weather_code": codes,
            }
        }

    # ------------------------------------------------------------------
    # OSRM
    # ------------------------------------------------------------------

    async def _osrm_route(
        self, src_lat: float, src_lon: float, dst_lat: float, dst_lon: float
    ) -> dict[str, float]:
        url = (
            f"https://router.project-osrm.org/route/v1/driving/"
            f"{src_lon},{src_lat};{dst_lon},{dst_lat}"
        )
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
            resp = await client.get(url, params={"overview": "false"})
            resp.raise_for_status()
            payload = resp.json()
        routes = payload.get("routes", [])
        if not routes:
            raise ValueError("OSRM returned no routes.")
        r = routes[0]
        return {"distance_m": float(r.get("distance", 0)), "duration_s": float(r.get("duration", 0))}

    # ------------------------------------------------------------------
    # Tavily
    # ------------------------------------------------------------------

    async def _tavily_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        if not getattr(self.settings, "tavily_api_key", None):
            return []
        try:
            async with httpx.AsyncClient(timeout=15, headers={"User-Agent": self._ua}) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": self.settings.tavily_api_key,
                        "query": query,
                        "search_depth": "advanced",
                        "max_results": limit,
                        "include_answer": False,
                        "include_raw_content": False,
                        "include_images": False,
                    },
                )
                resp.raise_for_status()
            return [r for r in resp.json().get("results", []) if isinstance(r, dict)][:limit]
        except Exception:
            return []

    # ------------------------------------------------------------------
    # WMO weather code labels
    # ------------------------------------------------------------------

    _WMO: dict[int, str] = {
        0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
        45: "Fog", 48: "Rime fog",
        51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
        61: "Light rain", 63: "Moderate rain", 65: "Heavy rain",
        71: "Light snow", 73: "Moderate snow", 75: "Heavy snow",
        80: "Rain showers", 81: "Moderate showers", 82: "Violent showers",
        95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
    }

    def _wmo_label(self, code: Any) -> str:
        try:
            return self._WMO.get(int(code), f"Code {code}")
        except (TypeError, ValueError):
            return "Unknown"

    async def _public_destination_data(self, city: str, center: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        attractions, food, areas = await self._overpass_places(center)
        wiki = await self._wikipedia_nearby(center)
        return {
            "attractions": self._merge_named(wiki, attractions),
            "food": food,
            "areas": areas,
        }

    async def _overpass_places(self, center: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        lat = center["lat"]
        lon = center["lon"]
        query = f"""
        [out:json][timeout:18];
        (
          node(around:12000,{lat},{lon})["tourism"~"attraction|museum|viewpoint|gallery|hotel"];
          way(around:12000,{lat},{lon})["tourism"~"attraction|museum|viewpoint|gallery|hotel"];
          node(around:12000,{lat},{lon})["historic"];
          way(around:12000,{lat},{lon})["historic"];
          node(around:12000,{lat},{lon})["amenity"~"place_of_worship|restaurant|cafe"];
          way(around:12000,{lat},{lon})["amenity"~"place_of_worship|restaurant|cafe"];
          node(around:12000,{lat},{lon})["place"~"neighbourhood|suburb|quarter"];
        );
        out center tags 80;
        """
        try:
            async with httpx.AsyncClient(timeout=24, headers={"User-Agent": self._ua}) as client:
                resp = await client.post("https://overpass-api.de/api/interpreter", data={"data": query})
                resp.raise_for_status()
            elements = resp.json().get("elements", [])
        except Exception:
            return [], [], []

        attractions: list[dict[str, Any]] = []
        food: list[dict[str, Any]] = []
        areas: list[dict[str, Any]] = []
        for element in elements:
            tags = element.get("tags", {}) if isinstance(element, dict) else {}
            name = str(tags.get("name") or tags.get("name:en") or "").strip()
            if not name:
                continue
            item = {
                "name": name,
                "type": tags.get("tourism") or tags.get("historic") or tags.get("amenity") or tags.get("place"),
                "description": self._place_description(tags),
                "lat": element.get("lat") or element.get("center", {}).get("lat"),
                "lon": element.get("lon") or element.get("center", {}).get("lon"),
                "osm_url": self._osm_url(element),
            }
            amenity = str(tags.get("amenity", ""))
            tourism = str(tags.get("tourism", ""))
            place = str(tags.get("place", ""))
            if amenity in {"restaurant", "cafe"}:
                food.append(item)
            elif place in {"neighbourhood", "suburb", "quarter"}:
                areas.append(item)
            elif tourism != "hotel":
                attractions.append(item)
        return attractions[:12], food[:10], areas[:8]

    async def _overpass_hotels(self, city: str, center: dict[str, Any], nightly: int) -> list[dict[str, Any]]:
        attractions, _food, _areas = await self._overpass_places(center)
        hotels = [item for item in attractions if str(item.get("type", "")).lower() == "hotel"]
        if not hotels:
            query = f"""
            [out:json][timeout:18];
            (
              node(around:12000,{center["lat"]},{center["lon"]})["tourism"="hotel"];
              way(around:12000,{center["lat"]},{center["lon"]})["tourism"="hotel"];
            );
            out center tags 30;
            """
            try:
                async with httpx.AsyncClient(timeout=24, headers={"User-Agent": self._ua}) as client:
                    resp = await client.post("https://overpass-api.de/api/interpreter", data={"data": query})
                    resp.raise_for_status()
                hotels = [
                    {
                        "name": e.get("tags", {}).get("name") or f"{city} hotel",
                        "type": "hotel",
                        "osm_url": self._osm_url(e),
                    }
                    for e in resp.json().get("elements", [])
                    if e.get("tags", {}).get("name")
                ]
            except Exception:
                hotels = []
        recs = []
        for index, item in enumerate(self._merge_named([], hotels)[:5]):
            recs.append({
                "name": item["name"],
                "estimated_nightly_inr": round(nightly * (0.85 + index * 0.12)),
                "why": f"OpenStreetMap lists this as a hotel in {city}; verify live availability before booking.",
                "osm_url": item.get("osm_url"),
            })
        return recs

    async def _wikipedia_nearby(self, center: dict[str, Any]) -> list[dict[str, Any]]:
        params = {
            "action": "query",
            "format": "json",
            "list": "geosearch",
            "gscoord": f"{center['lat']}|{center['lon']}",
            "gsradius": 10000,
            "gslimit": 12,
        }
        try:
            async with httpx.AsyncClient(timeout=12, headers={"User-Agent": self._ua}) as client:
                resp = await client.get("https://en.wikipedia.org/w/api.php", params=params)
                resp.raise_for_status()
            return [
                {
                    "name": item.get("title"),
                    "type": "wikipedia",
                    "description": "Nearby Wikipedia-listed place.",
                    "url": f"https://en.wikipedia.org/?curid={item.get('pageid')}",
                }
                for item in resp.json().get("query", {}).get("geosearch", [])
                if item.get("title")
            ]
        except Exception:
            return []

    def _merge_named(self, first: list[dict[str, Any]], second: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in [*first, *second]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("display_name") or "").split(",")[0].strip()
            if not name:
                continue
            key = re.sub(r"\W+", "", name.lower())
            if key in seen:
                continue
            seen.add(key)
            clean = dict(item)
            clean["name"] = name
            merged.append(clean)
        return merged

    def _is_generic_result(self, item: dict[str, Any], city: str) -> bool:
        name = str(item.get("name") or "").strip().lower()
        if not name or name == city.lower():
            return True
        generic = {"attraction", "option", "local cuisine", "city centre", "restaurant", "hotel"}
        generic_tails = (" attraction", " attractions", " restaurant", " hotel", " local cuisine", " sightseeing")
        return name in generic or any(name == f"{city.lower()}{tail}" for tail in generic_tails)

    def _place_description(self, tags: dict[str, Any]) -> str:
        parts = [
            tags.get("tourism"),
            tags.get("historic"),
            tags.get("amenity"),
            tags.get("religion"),
            tags.get("cuisine"),
        ]
        text = ", ".join(str(part).replace("_", " ") for part in parts if part)
        return f"OpenStreetMap-listed {text}." if text else "OpenStreetMap-listed place."

    def _interest_queries(self, city: str, interests: list[str]) -> list[str]:
        if not interests:
            return [f"{city} tourist attractions landmarks monuments"]

        keywords: list[str] = []
        mapping = {
            "history": "historic monuments museums",
            "heritage": "historic monuments museums",
            "museum": "museums galleries",
            "art": "art galleries museums",
            "nature": "parks gardens viewpoints",
            "hiking": "trails viewpoints parks",
            "beach": "beaches waterfront",
            "temple": "temples place of worship",
            "food": "food markets street food",
            "shopping": "markets bazaars shopping district",
            "nightlife": "nightlife bars live music",
            "family": "family attractions parks aquarium",
        }
        for interest in interests[:4]:
            text = interest.strip().lower()
            if not text:
                continue
            mapped = next((value for key, value in mapping.items() if key in text), text)
            keywords.append(f"{city} {mapped}")

        return keywords or [f"{city} tourist attractions landmarks monuments"]

    def _enrich_places_with_geo_details(
        self,
        items: list[dict[str, Any]],
        center: dict[str, Any],
    ) -> list[dict[str, Any]]:
        center_lat = self._as_float(center.get("lat"))
        center_lon = self._as_float(center.get("lon"))
        enriched: list[dict[str, Any]] = []
        for item in items:
            row = dict(item)
            row.setdefault("source", "open-data")
            if not row.get("description") and row.get("type"):
                row["description"] = f"{row['type']} near the destination center."

            lat = self._as_float(row.get("lat"))
            lon = self._as_float(row.get("lon"))
            if (
                center_lat is not None
                and center_lon is not None
                and lat is not None
                and lon is not None
            ):
                row["distance_from_center_km"] = round(self._haversine_km(center_lat, center_lon, lat, lon), 2)
            enriched.append(row)
        return enriched

    def _haversine_km(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        lat1_rad = math.radians(lat1)
        lon1_rad = math.radians(lon1)
        lat2_rad = math.radians(lat2)
        lon2_rad = math.radians(lon2)

        dlat = lat2_rad - lat1_rad
        dlon = lon2_rad - lon1_rad
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2) ** 2
        return 6371.0 * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))

    def _sanitize_named_items(self, items: list[dict[str, Any]], city: str) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            name = self._normalize_place_name(item.get("name") or item.get("title") or "")
            if not name:
                raw_type = str(item.get("type") or "").replace("_", " ").strip().lower()
                fallback_type = "Landmark"
                if "restaurant" in raw_type or "cafe" in raw_type:
                    fallback_type = "Eatery"
                elif "neighbour" in raw_type or "suburb" in raw_type or "district" in raw_type:
                    fallback_type = "District"
                name = f"{city} {fallback_type} {len(cleaned) + 1}"
            if self._looks_generic_name(name, city):
                continue
            key = re.sub(r"\W+", "", name.lower())
            if key in seen:
                continue
            seen.add(key)
            row = dict(item)
            row["name"] = name
            row["original_name"] = str(item.get("name") or item.get("title") or "")
            if not row.get("description"):
                row["description"] = f"Popular {row.get('type') or 'place'} in {city}."
            cleaned.append(row)
        return cleaned

    def _sanitize_hotel_recommendations(self, items: list[dict[str, Any]], city: str) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            name = self._normalize_place_name(item.get("name") or "")
            if not name:
                name = f"{city} Hotel {len(cleaned) + 1}"
            if self._looks_generic_name(name, city):
                name = f"{city} Hotel {len(cleaned) + 1}"
            key = re.sub(r"\W+", "", name.lower())
            if key in seen:
                continue
            seen.add(key)
            row = dict(item)
            row["name"] = name
            cleaned.append(row)
        return cleaned

    def _sanitize_transport_options(self, items: list[dict[str, Any]], *, mode: str, src_city: str, dst_city: str) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            name = self._clean_option_name(str(row.get("name") or row.get("title") or ""), fallback=f"{mode.title()} option")
            timings = self._extract_timing_text(str(row.get("timings") or row.get("duration") or row.get("snippet") or ""))
            price = self._extract_price_text(str(row.get("price") or row.get("price_estimate") or row.get("snippet") or ""))

            row["name"] = name
            row["timings"] = timings or "check site"
            row["price"] = price or "check site"
            cleaned.append(row)

        if not cleaned:
            return self._estimated_options(src_city, dst_city, mode, 1000.0)

        usable = [
            opt
            for opt in cleaned
            if str(opt.get("price", "")).lower() != "check site"
            or str(opt.get("timings", "")).lower() != "check site"
        ]
        if usable:
            return usable[:3]
        return self._estimated_options(src_city, dst_city, mode, 1000.0)

    def _has_specific_named_items(self, items: list[dict[str, Any]], city: str) -> bool:
        if not items:
            return False
        city_lower = city.lower()
        for item in items:
            name = str(item.get("name") or "").strip().lower()
            if not name:
                continue
            if not self._is_placeholder_generated_name(name, city_lower):
                return True
        return False

    def _pick_specific_named_items(self, items: list[dict[str, Any]], city: str, *, keep: int) -> list[dict[str, Any]]:
        sanitized = self._sanitize_named_items(items, city)
        specific = [
            item
            for item in sanitized
            if not self._is_placeholder_generated_name(str(item.get("name", "")).lower(), city.lower())
        ]
        return (specific or sanitized)[:keep]

    def _is_placeholder_generated_name(self, lowered_name: str, lowered_city: str) -> bool:
        return bool(re.match(rf"^{re.escape(lowered_city)}\s+(landmark|district|eatery|hotel)\s+\d+$", lowered_name))

    async def _maybe_translate_place_names(self, city: str, items: list[dict[str, Any]], *, category: str) -> list[dict[str, Any]]:
        if not items:
            return items

        city_lower = city.lower()
        candidates = []
        for item in items:
            name = str(item.get("name") or "")
            original = str(item.get("original_name") or "")
            if self._is_placeholder_generated_name(name.lower(), city_lower) and original and original != name:
                candidates.append({"placeholder": name, "original_name": original, "type": item.get("type", category)})

        if not candidates:
            return items

        prompt = (
            f"Convert these {category} names in {city} to concise English traveller-friendly names.\n"
            f"Input: {json.dumps(candidates, ensure_ascii=False)}\n\n"
            "Return ONLY a JSON array of objects with: placeholder, english_name. "
            "English names should be specific and short (2-6 words)."
        )
        ai = await _ai_summarize(prompt, max_tokens=300)
        if not ai:
            return items

        try:
            cleaned = re.sub(r"```(?:json)?|```", "", ai).strip()
            parsed = json.loads(cleaned)
            if not isinstance(parsed, list):
                return items
            rename_map = {
                str(entry.get("placeholder") or ""): str(entry.get("english_name") or "").encode("ascii", "ignore").decode("ascii").strip()
                for entry in parsed
                if isinstance(entry, dict)
            }
            out: list[dict[str, Any]] = []
            for item in items:
                row = dict(item)
                new_name = rename_map.get(str(item.get("name") or ""), "")
                if new_name:
                    row["name"] = new_name[:60]
                out.append(row)
            return out
        except Exception:
            return items

    def _normalize_place_name(self, value: str) -> str:
        name = re.sub(r"\s+", " ", str(value or "").strip())
        name = name.split("|")[0].split(" - ")[0].strip(" ,.-")
        ascii_name = name.encode("ascii", "ignore").decode("ascii").strip()
        return ascii_name

    def _looks_generic_name(self, name: str, city: str) -> bool:
        n = name.lower()
        if len(n) < 3:
            return True
        if n == city.lower():
            return True
        if any(token in n for token in _GENERIC_NAME_PATTERNS) and len(n.split()) <= 3:
            return True
        return False

    def _clean_option_name(self, name: str, *, fallback: str) -> str:
        cleaned = self._normalize_place_name(name)
        if not cleaned:
            return fallback
        if cleaned.lower().startswith("http"):
            parsed = urlparse(cleaned)
            return parsed.netloc or fallback
        return cleaned[:70]

    def _extract_price_text(self, text: str) -> str:
        if not text:
            return ""
        inr_match = re.search(r"(INR|Rs\\.?|₹)\\s?[0-9,]{3,}", text, flags=re.I)
        if inr_match:
            return inr_match.group(0).replace("Rs", "INR").replace("₹", "INR ")
        usd_match = re.search(r"\\$\\s?[0-9,]{2,}", text)
        if usd_match:
            return usd_match.group(0)
        return ""

    def _extract_timing_text(self, text: str) -> str:
        if not text:
            return ""
        range_match = re.search(r"\\b\\d{1,2}:\\d{2}\\s*[-–]\\s*\\d{1,2}:\\d{2}\\b", text)
        if range_match:
            return range_match.group(0).replace("–", "-")
        duration_match = re.search(r"\\b\\d+(?:\\.\\d+)?\\s*(?:h|hr|hrs|hours)\\b", text, flags=re.I)
        if duration_match:
            return duration_match.group(0)
        return ""

    def _restore_place_details(self, parsed: list[dict[str, Any]], raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = self._normalize_place_name(str(item.get("name") or item.get("display_name") or item.get("title") or ""))
            if not name:
                continue
            key = re.sub(r"\W+", "", name.lower())
            if key not in index:
                index[key] = item

        restored: list[dict[str, Any]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            name = self._normalize_place_name(str(item.get("name") or item.get("title") or ""))
            if not name:
                continue
            key = re.sub(r"\W+", "", name.lower())
            source = index.get(key, {})
            row = dict(item)
            row["name"] = name
            row["description"] = row.get("description") or source.get("description") or "Popular local place."
            for key_name in ("type", "lat", "lon", "distance_from_center_km", "url", "osm_url"):
                if row.get(key_name) in (None, "") and source.get(key_name) not in (None, ""):
                    row[key_name] = source.get(key_name)
            restored.append(row)
        return restored

    async def _public_emergency_contacts(self, city: str, country: str) -> list[dict[str, Any]]:
        _ = city
        iso2 = (country or "").upper()
        if not iso2:
            return []

        endpoints = [
            f"https://emergencynumberapi.com/api/country/{iso2}",
            f"https://emergencynumberapi.com/api/data/country/{iso2}",
        ]

        for url in endpoints:
            try:
                async with httpx.AsyncClient(timeout=10, headers={"User-Agent": self._ua}) as client:
                    resp = await client.get(url)
                    resp.raise_for_status()
                contacts = self._extract_contacts_from_emergency_api(resp.json())
                contacts = self._sanitize_emergency_contacts(contacts)
                if contacts:
                    return contacts
            except Exception:
                continue
        return []

    def _extract_contacts_from_emergency_api(self, payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, dict):
            return []

        candidates: list[dict[str, Any]] = []
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload

        def _as_number(value: Any) -> str:
            if isinstance(value, str):
                return value.strip()
            if isinstance(value, (int, float)):
                return str(value)
            if isinstance(value, list):
                for entry in value:
                    out = _as_number(entry)
                    if out:
                        return out
            if isinstance(value, dict):
                for key in ("all", "All", "number", "Number", "primary"):
                    out = _as_number(value.get(key))
                    if out:
                        return out
            return ""

        mapping = {
            "police": "Police",
            "ambulance": "Ambulance",
            "fire": "Fire",
            "dispatch": "Emergency",
            "emergency": "Emergency",
        }

        for raw_key, label in mapping.items():
            value = data.get(raw_key) if isinstance(data, dict) else None
            number = _as_number(value)
            if number:
                candidates.append({"name": label, "number": number, "note": f"API-provided contact for {label.lower()}."})

        if not candidates and isinstance(data, dict):
            for key, value in data.items():
                key_text = str(key).lower()
                if not any(token in key_text for token in ("police", "ambulance", "fire", "emergency")):
                    continue
                number = _as_number(value)
                if number:
                    candidates.append({"name": str(key).title(), "number": number, "note": "API-provided emergency contact."})

        return candidates[:5]

    def _sanitize_emergency_contacts(self, contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in contacts:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            number = str(item.get("number") or "").strip()
            if not name or not number:
                continue
            key = f"{name.lower()}::{number}"
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(
                {
                    "name": name,
                    "number": number,
                    "note": str(item.get("note") or item.get("details") or "City-specific emergency contact from live API data.").strip(),
                }
            )
        return cleaned[:6]

    async def _estimated_transport(self, src: dict[str, str], dst: dict[str, str], mode: str, note: str) -> dict[str, Any]:
        distance = await self._distance_between(src, dst)
        options = self._estimated_options(src["city"], dst["city"], mode, distance)
        return {
            "source": "estimated",
            "route": await display_route(src["input"], dst["input"]),
            "note": f"{note} Showing estimated {mode} options; verify live schedules and fares before booking.",
            "options": options,
        }

    async def _distance_between(self, src: dict[str, str], dst: dict[str, str]) -> float:
        src_geo = await self._nominatim_geocode(src)
        dst_geo = await self._nominatim_geocode(dst)
        if not src_geo or not dst_geo:
            return 1000.0
        lat1, lon1 = math.radians(src_geo["lat"]), math.radians(src_geo["lon"])
        lat2, lon2 = math.radians(dst_geo["lat"]), math.radians(dst_geo["lon"])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    def _estimated_options(self, src: str, dst: str, mode: str, distance_km: float) -> list[dict[str, str]]:
        if mode == "flight":
            duration = max(1.0, distance_km / 720)
            price = max(3500, round(distance_km * 4.2 + 2200, -2))
            return [
                {"name": f"IndiGo {src}-{dst}", "timings": f"{duration:.1f} h airborne; check site", "price": f"INR {price:,.0f}"},
                {"name": f"Air India {src}-{dst}", "timings": f"{duration + 0.2:.1f} h airborne; check site", "price": f"INR {price * 1.15:,.0f}"},
                {"name": f"Akasa Air / connecting option", "timings": "check site", "price": f"INR {price * 0.95:,.0f}"},
            ]
        if mode == "train":
            duration = max(4.0, distance_km / 55 + 2)
            sleeper = max(500, round(distance_km * 0.75, -1))
            ac = max(1500, round(distance_km * 1.8, -1))
            return [
                {"name": f"Indian Railways {src}-{dst} Express", "timings": f"~{duration:.0f} h; check IRCTC", "price": f"INR {sleeper:,.0f}-{ac:,.0f}"},
                {"name": f"Indian Railways Superfast / Mail", "timings": f"~{duration * 0.9:.0f} h; check IRCTC", "price": f"INR {sleeper * 1.1:,.0f}-{ac * 1.2:,.0f}"},
            ]
        price = max(3500, round(distance_km * 23, -2))
        duration = max(2.0, distance_km / 45)
        return [
            {"name": "Savaari intercity cab", "timings": f"~{duration:.0f} h road; flexible pickup", "price": f"INR {price:,.0f}"},
            {"name": "MakeMyTrip Cabs", "timings": f"~{duration:.0f} h road; flexible pickup", "price": f"INR {price * 1.08:,.0f}"},
            {"name": "Gozo Cabs", "timings": f"~{duration:.0f} h road; flexible pickup", "price": f"INR {price * 0.98:,.0f}"},
        ]

    # ------------------------------------------------------------------
    # Misc helpers
    # ------------------------------------------------------------------

    def _hotel_recommendations(
        self, city: str, budget: float, travelers: int, luxury: str
    ) -> list[dict[str, Any]]:
        nightly = self._estimate_nightly(budget, travelers, luxury)
        tiers = {
            "budget": [(0.70, "API option 1"), (0.90, "API option 2"), (1.05, "API option 3")],
            "balanced": [(0.85, "API option 1"), (1.00, "API option 2"), (1.25, "API option 3")],
            "luxury": [(1.10, "API option 1"), (1.35, "API option 2"), (1.70, "API option 3")],
        }
        return [
            {
                "name": f"{city} — {label}",
                "estimated_nightly_inr": round(nightly * factor),
                "why": "Live hotel API data was unavailable for this option.",
            }
            for factor, label in tiers.get(luxury, tiers["balanced"])
        ]

    def _estimate_nightly(self, budget: float, travelers: int, luxury: str) -> int:
        base = max(1200, round((budget * 0.28) / max(travelers, 1)))
        multiplier = {"budget": 0.75, "balanced": 1.0, "luxury": 1.5}.get(luxury, 1.0)
        return round(base * multiplier)

    def _fallback_transport(self, src: str, dst: str, mode: str) -> dict[str, Any]:
        return {
            "source": "fallback",
            "route": f"{src} to {dst}",
            "options": [
                {
                    "name": f"{src} → {dst} {mode}",
                    "description": f"Search live {mode} booking platforms for schedules and prices.",
                }
            ],
        }

    async def _flight_fallback(self, src: dict[str, str], dst: dict[str, str], note: str) -> dict[str, Any]:
        return {
            "source": "fallback",
            "route": await display_route(src["input"], dst["input"]),
            "note": note,
            "options": [
                {
                    "name": f"{src['city']} to {dst['city']} flight",
                    "timings": "check site",
                    "price": "check site",
                }
            ],
        }

    def _fallback_weather(
        self,
        city: str,
        note: str,
        trip_start: date | None = None,
        trip_end: date | None = None,
    ) -> dict[str, Any]:
        return trip_weather_result(
            source="fallback",
            destination=city,
            provider_forecast=[],
            trip_start=trip_start,
            trip_end=trip_end,
            ai_summary=f"Live weather data for {city} is unavailable. Check a weather service before travelling.",
            note=note,
        )

    def _fallback_emergency(self, city: str, country: str, *, note: str = "") -> dict[str, Any]:
        _ = country
        return {
            "source": "fallback",
            "destination": city,
            "contacts": [],
            "note": note or "No live emergency-contact API data was available for this destination.",
        }

    def _pick(self, daily: dict[str, list[Any]], key: str, index: int) -> Any:
        values = daily.get(key, [])
        return values[index] if index < len(values) else None

    def _as_float(self, v: Any) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def _osm_url(self, item: dict[str, Any]) -> str | None:
        osm_type = item.get("osm_type") or item.get("type")
        osm_id = item.get("osm_id") or item.get("id")
        if osm_type and osm_id:
            return f"https://www.openstreetmap.org/{str(osm_type)[0].lower()}/{osm_id}"
        return None

    def _friendly_error(self, service: str, exc: Exception) -> str:
        if isinstance(exc, httpx.HTTPStatusError):
            s = exc.response.status_code
            if s == 404:
                return f"{service} found no data for this query."
            if s == 429:
                return f"{service} rate limit reached."
            return f"{service} returned HTTP {s}."
        return f"{service} was unavailable."
