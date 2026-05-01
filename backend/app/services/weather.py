from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def date_range(start: date, end: date | None = None) -> list[date]:
    end = end or start
    days: list[date] = []
    cur = start
    while cur <= end:
        days.append(cur)
        cur += timedelta(days=1)
    return days


def align_forecast_to_trip(
    provider_days: list[dict[str, Any]],
    trip_start: date | None,
    trip_end: date | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Return forecast rows labelled with the actual trip dates.

    Providers only expose short forecast windows. When a trip date is outside
    that window, the nearest provider row is used as a weather proxy but the
    displayed date remains the traveller's trip date.
    """
    if not trip_start:
        return provider_days, False

    by_date = {str(item.get("date")): item for item in provider_days if item.get("date")}
    aligned: list[dict[str, Any]] = []
    used_proxy = False

    for day in date_range(trip_start, trip_end):
        iso = day.isoformat()
        if iso in by_date:
            aligned.append(dict(by_date[iso]))
            continue
        if not provider_days:
            used_proxy = True
            aligned.append({"date": iso, "note": "Live forecast is not available for this trip date."})
            continue
        nearest = min(
            provider_days,
            key=lambda item: abs((date.fromisoformat(str(item["date"])) - day).days),
        )
        proxy = dict(nearest)
        proxy["date"] = iso
        proxy["note"] = "Nearest available forecast used as a proxy for this trip date."
        aligned.append(proxy)
        used_proxy = True

    return aligned, used_proxy


def trip_weather_result(
    *,
    source: str,
    destination: str,
    provider_forecast: list[dict[str, Any]],
    trip_start: date | None,
    trip_end: date | None,
    ai_summary: str,
    note: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    trip_forecast, used_proxy = align_forecast_to_trip(provider_forecast, trip_start, trip_end)
    display_forecast = trip_forecast if trip_start else provider_forecast
    result: dict[str, Any] = {
        "source": source,
        "destination": destination,
        "forecast": display_forecast,
        "trip_day_forecast": trip_forecast if trip_start else [],
        "provider_forecast": provider_forecast,
        "ai_summary": ai_summary,
    }
    if note:
        result["note"] = note
    if used_proxy:
        result["note"] = (
            "Some trip dates are outside the live forecast window. "
            "Those rows keep your trip dates and use the nearest available forecast as a proxy."
        )
    if extra:
        result.update(extra)
    return result
