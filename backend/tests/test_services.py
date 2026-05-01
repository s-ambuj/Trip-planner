from datetime import date

from app.services.itinerary import fallback_itinerary
from app.services.transport import compact_transport_options
from app.services.weather import align_forecast_to_trip


def test_weather_forecast_keeps_trip_dates_when_provider_window_differs():
    aligned, used_proxy = align_forecast_to_trip(
        [
            {"date": "2026-05-01", "max_temp_c": 31, "condition": "Clear"},
            {"date": "2026-05-02", "max_temp_c": 32, "condition": "Cloudy"},
        ],
        date(2026, 6, 10),
        date(2026, 6, 12),
    )

    assert used_proxy is True
    assert [row["date"] for row in aligned] == ["2026-06-10", "2026-06-11", "2026-06-12"]


def test_fallback_itinerary_spreads_different_places_by_day():
    days = fallback_itinerary(
        "Chennai",
        ["Kapaleeshwarar Temple", "Marina Beach", "Fort St George"],
        ["Murugan Idli Shop", "Ratna Cafe", "Pumpkin Tales"],
        ["Mylapore", "George Town", "Besant Nagar"],
        3,
    )

    morning_stops = [day["morning"]["place"] for day in days]
    evening_stops = [day["evening"]["place"] for day in days]
    assert len(set(morning_stops)) == 3
    assert len(set(evening_stops)) == 3


def test_transport_options_are_compact_for_display():
    options = compact_transport_options(
        [{"airline_or_platform": "IndiGo 6E", "price_estimate": "INR 5,200", "duration": "07:15-09:10"}],
        fallback_name="Flight option",
    )

    assert options == [{"name": "IndiGo 6E", "timings": "07:15-09:10", "price": "INR 5,200"}]
