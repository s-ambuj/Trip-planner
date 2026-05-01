from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from langchain_openai import ChatOpenAI

from app.core.config import get_settings
from app.graph.state import TripGraphState
from app.services.agent_sdk import summarize_with_agents_sdk
from app.memory.store import memory_store
from app.services.itinerary import generate_itinerary, generate_narrative_itinerary
from app.services.pdf import pdf_service
from app.services.transport import choose_optimal_option, compact_transport_options
from app.tools.locations import resolve_location
from app.tools.travel_sources import TravelSources


def get_tools() -> TravelSources:
    """Create fresh API-backed tools with current settings (never cached)."""
    return TravelSources()


# Also keep a function that gets fresh settings for tests/debugging
def get_fresh_settings():
    """Get settings without caching - forces reload from environment."""
    # Clear the lru_cache and get fresh settings
    get_settings.cache_clear()
    return get_settings()


def event(agent: str, status: str, message: str) -> list[dict[str, str]]:
    return [{"agent": agent, "status": status, "message": message}]


def required_missing(request: dict[str, Any]) -> list[str]:
    required = ["source", "destination", "start_date", "end_date", "budget", "travelers"]
    return [field for field in required if request.get(field) in (None, "", [])]


async def orchestrator_agent(state: TripGraphState) -> dict[str, Any]:
    request = state.get("request", {})
    missing = required_missing(request)
    next_step = "needs_input" if missing else "memory"
    return {
        "trip_id": state.get("trip_id") or str(uuid4()),
        "missing_fields": missing,
        "next_step": next_step,
        "events": event("orchestrator", "completed", f"Routing to {next_step}."),
    }


async def user_input_agent(state: TripGraphState) -> dict[str, Any]:
    missing = state.get("missing_fields", [])
    return {
        "status": "needs_input",
        "final_report": {"message": "Please provide the missing fields before planning.", "missing_fields": missing},
        "events": event("user_input_agent", "warning", f"Missing fields: {', '.join(missing)}"),
    }


async def memory_retrieval_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    query = " ".join(
        str(request.get(key, ""))
        for key in ["destination", "travel_type", "hotel_preferences", "food_preferences", "transport_preferences"]
    )
    matches = await memory_store.retrieve_preferences(request.get("user_id", "demo-user"), query)
    preferences = {
        "hotel": request.get("hotel_preferences"),
        "food": request.get("food_preferences"),
        "transport": request.get("transport_preferences"),
        "interests": request.get("places_of_interest", []),
        "memory_count": len(matches),
    }
    return {
        "preferences": preferences,
        "memory_matches": matches,
        "events": event("memory_agent", "completed", f"Retrieved {len(matches)} preference memories."),
    }


async def weather_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    tools = get_tools()
    weather = await tools.weather(
        request["destination"],
        datetime.fromisoformat(request["start_date"]).date(),
        datetime.fromisoformat(request["end_date"]).date(),
    )
    return {"weather": weather, "events": event("weather_agent", "completed", "Weather research complete.")}


async def transport_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    tools = get_tools()
    src_loc = await resolve_location(request["source"])
    dst_loc = await resolve_location(request["destination"])
    cross_border = bool(src_loc.get("country") and dst_loc.get("country") and src_loc.get("country") != dst_loc.get("country"))

    route = await tools.route(request["source"], request["destination"])
    flights = await tools.flights(
        request["source"],
        request["destination"],
        datetime.fromisoformat(request["start_date"]).date(),
        datetime.fromisoformat(request["end_date"]).date(),
        int(request["travelers"]),
        bool(request.get("return_trip", True)),
    )

    trains: dict[str, Any]
    cabs: dict[str, Any]
    if cross_border:
        trains = {
            "source": "not-applicable",
            "route": route.get("route") or f"{src_loc.get('city', request['source'])} to {dst_loc.get('city', request['destination'])}",
            "options": [],
            "note": "Train options are hidden for cross-border journeys.",
        }
        cabs = {
            "source": "not-applicable",
            "route": route.get("route") or f"{src_loc.get('city', request['source'])} to {dst_loc.get('city', request['destination'])}",
            "options": [],
            "note": "Cab options are hidden for cross-border journeys.",
        }
    else:
        trains = await tools.trains(request["source"], request["destination"])
        cabs = await tools.cab_suggestions(request["source"], request["destination"])

    flight_options = compact_transport_options(flights.get("options", []), fallback_name="Flight option")
    train_options = compact_transport_options(trains.get("options", []), fallback_name="Train option") if not cross_border else []
    cab_options = compact_transport_options(cabs.get("options", []), fallback_name="Cab option") if not cross_border else []
    return {
        "transport": {
            "route": route,
            "cross_border": cross_border,
            "recommended": choose_optimal_option(
                flight_options,
                train_options,
                cab_options,
                request.get("transport_preferences", ""),
            ),
            "flights": {"options": flight_options},
            "trains": {"options": train_options},
            "cabs": {"options": cab_options},
        },
        "events": event("transport_agent", "completed", "Transport options generated."),
    }


async def hotel_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    tools = get_tools()
    hotels = await tools.hotels(
        request["destination"],
        float(request["budget"]),
        int(request["travelers"]),
        request.get("luxury_preference", "balanced"),
    )
    return {"hotels": hotels, "events": event("hotel_agent", "completed", "Hotel options generated.")}


async def places_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    tools = get_tools()
    places = await tools.places(request["destination"], request.get("places_of_interest", []))
    cuisine = await tools.cuisine_suggestions(request["destination"], request.get("food_preferences", "local food"))
    emergency = await tools.emergency_contacts(request["destination"])
    return {
        "places": places,
        "cuisine": cuisine,
        "emergency": emergency,
        "events": event("places_agent", "completed", "Attraction, cuisine, and emergency research complete."),
    }


async def budget_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    nights = max(1, (datetime.fromisoformat(request["end_date"]) - datetime.fromisoformat(request["start_date"])).days)
    travelers = int(request["travelers"])
    budget = float(request["budget"])
    splits = {
        "budget": {"hotel": 0.24, "transport": 0.28, "food": 0.18, "activities": 0.14},
        "balanced": {"hotel": 0.30, "transport": 0.25, "food": 0.18, "activities": 0.15},
        "luxury": {"hotel": 0.40, "transport": 0.22, "food": 0.16, "activities": 0.14},
    }.get(request.get("luxury_preference"), {"hotel": 0.30, "transport": 0.25, "food": 0.18, "activities": 0.15})
    hotel_total = budget * splits["hotel"]
    transport_total = budget * splits["transport"]
    food_total = budget * splits["food"]
    activities_total = budget * splits["activities"]
    buffer = max(0, budget - hotel_total - transport_total - food_total - activities_total)
    per_person = round(budget / travelers, 2)
    approved = buffer >= budget * 0.05
    issue = [] if approved else ["Budget buffer is too small; reduce hotel or transport spend."]
    return {
        "budget": {
            "currency": request.get("currency", "USD"),
            "total": budget,
            "per_person": per_person,
            "nights": nights,
            "hotel": round(hotel_total, 2),
            "transport": round(transport_total, 2),
            "food": round(food_total, 2),
            "activities": round(activities_total, 2),
            "buffer": round(buffer, 2),
            "approved": approved,
        },
        "review_issues": issue,
        "events": event("budget_agent", "completed", "Budget estimate and optimization complete."),
    }


async def itinerary_agent(state: TripGraphState) -> dict[str, Any]:
    request = state["request"]
    destination = await resolve_location(request["destination"])
    start = datetime.fromisoformat(request["start_date"])
    end = datetime.fromisoformat(request["end_date"])
    days_count = max(1, (end - start).days + 1)
    briefing = state.get("places", {})
    attractions = briefing.get("attractions", [])
    food_options = briefing.get("food", [])
    areas = briefing.get("areas", [])
    hotels = state.get("hotels", {}).get("recommendations", [])
    base_hotel = hotels[0]["name"] if hotels else f"{destination['city']} Hotel"

    # Try narrative itinerary first (new format with multiple attractions & food)
    try:
        narrative_days = await generate_narrative_itinerary(
            destination["city"],
            base_hotel,
            attractions,
            food_options,
            areas,
            request.get("places_of_interest", []),
            days_count,
        )
    except Exception:
        narrative_days = []

    # Fallback to old format if narrative generation fails
    if not narrative_days:
        try:
            gen_days = await generate_itinerary(
                destination["city"],
                attractions,
                food_options,
                areas,
                request.get("places_of_interest", []),
                days_count,
            )
        except Exception:
            gen_days = []
        
        if not gen_days:
            return {
                "itinerary": {
                    "days": [],
                    "ai_notes": "No API-grounded attractions or food stops were available, so no placeholder itinerary was generated.",
                },
                "events": event("itinerary_agent", "warning", "Itinerary needs real attraction data before it can be generated."),
            }
        
        # Convert old format to display format
        days = []
        for index in range(days_count):
            gen = gen_days[index] if index < len(gen_days) else {}
            morning = gen.get("morning") if isinstance(gen.get("morning"), (dict, str)) else None
            afternoon = gen.get("afternoon") if isinstance(gen.get("afternoon"), (dict, str)) else None
            evening = gen.get("evening") if isinstance(gen.get("evening"), (dict, str)) else None

            def _slot_text(slot):
                if not slot:
                    return "Details pending."
                if isinstance(slot, dict):
                    place = slot.get("place") or slot.get("name") or "Local stop"
                    place = str(place).encode("ascii", "ignore").decode("ascii").strip() or "Local stop"
                    tip = slot.get("tip") or slot.get("try") or ""
                    if not str(place).strip():
                        place = "Local stop"
                    tip_clean = tip.replace("Start from " + base_hotel + ". Visit " + place + ";", "").replace("Start early and keep travel time low.", "").replace("Pair this with nearby stops instead of crossing town.", "").replace("Reserve ahead for popular dinner hours.", "").strip()
                    if tip_clean:
                        return f"{place} – {tip_clean}"
                    return place
                text = str(slot).strip()
                if not text:
                    text = "Local stop"
                return text

            days.append(
                {
                    "day": index + 1,
                    "date": (start.date() + timedelta(days=index)).isoformat(),
                    "title": gen.get("theme") or gen.get("title") or f"Day {index+1}",
                    "morning": _slot_text(morning),
                    "afternoon": _slot_text(afternoon),
                    "evening": _slot_text(evening),
                }
            )
    else:
        # Convert narrative format to display format
        days = []
        for narr_day in narrative_days:
            day_dict = {
                "day": narr_day["day"],
                "date": (start.date() + timedelta(days=narr_day["day"]-1)).isoformat(),
                "title": narr_day["theme"],
                "narrative": narr_day["narrative"],
                "attractions": narr_day.get("attractions", []),
                "lunch": narr_day.get("lunch"),
                "dinner": narr_day.get("dinner"),
            }
            days.append(day_dict)
    
    ai_notes = await synthesize_itinerary_notes(request, days)
    return {
        "itinerary": {"days": days, "ai_notes": ai_notes},
        "events": event("itinerary_agent", "completed", f"Generated {days_count} itinerary days."),
    }


async def final_review_agent(state: TripGraphState) -> dict[str, Any]:
    issues = []
    for field in ["weather", "transport", "hotels", "places", "budget", "itinerary"]:
        if not state.get(field):
            issues.append(f"Missing {field} section.")
    places = state.get("places", {})
    if places and not places.get("attractions"):
        issues.append("Missing real tourist attractions.")
    transport = state.get("transport", {})
    cross_border = bool(transport.get("cross_border")) if transport else False
    for mode in ["flights", "trains", "cabs"]:
        if cross_border and mode in {"trains", "cabs"}:
            continue
        options = transport.get(mode, {}).get("options", []) if transport else []
        if not options or all(str(option.get("price", "")).lower() == "check site" for option in options if isinstance(option, dict)):
            issues.append(f"Missing usable {mode} details.")
    hotels = state.get("hotels", {})
    if hotels and not hotels.get("recommendations"):
        issues.append("Missing hotel recommendations.")
    itinerary = state.get("itinerary", {})
    if itinerary and not itinerary.get("days"):
        issues.append("Missing day-wise itinerary.")
    budget = state.get("budget", {})
    if budget and not budget.get("approved", True):
        issues.append("Budget needs optimization.")
    attempts = int(state.get("review_attempts", 0)) + 1
    approved = not issues or attempts >= 2
    report = build_final_report(state, issues)
    report["agent_sdk"] = await summarize_with_agents_sdk(report)
    return {
        "review_attempts": attempts,
        "review_approved": approved,
        "review_issues": issues,
        "final_report": report,
        "events": event("final_review_agent", "completed" if approved else "warning", "Final review approved." if approved else "Review found issues."),
    }


async def memory_update_agent(state: TripGraphState) -> dict[str, Any]:
    report = state.get("final_report", {})
    summary = report.get("overview", {}).get("summary", "Trip planned.")
    trip = {
        "trip_id": state["trip_id"],
        "request": state["request"],
        "summary": summary,
        "plan": report,
        "events": state.get("events", []),
    }
    await memory_store.save_trip(trip)
    await memory_store.save_preferences(state["trip_id"], state["request"], summary)
    return {"events": event("memory_update_agent", "completed", "Trip history and preferences saved.")}


async def pdf_generator_agent(state: TripGraphState) -> dict[str, Any]:
    path = pdf_service.build_report(state["trip_id"], state.get("final_report", {}))
    return {
        "status": "completed",
        "pdf_path": path,
        "events": event("pdf_generator_agent", "completed", "PDF report generated."),
    }


def build_final_report(state: TripGraphState, issues: list[str]) -> dict[str, Any]:
    request = state.get("request", {})
    route_data = state.get("transport", {}).get("route", {})
    source_city = route_data.get("source_city") or request.get("source", "")
    destination_city = route_data.get("destination_city") or state.get("weather", {}).get("destination") or state.get("places", {}).get("destination") or request.get("destination", "")
    title = f"{source_city} to {destination_city} Trip Plan"
    places = state.get("places", {})
    cuisine = state.get("cuisine", {})
    emergency = state.get("emergency", {})
    return {
        "title": title,
        "overview": {
            "route": f"{source_city} to {destination_city}",
            "summary": f"{request.get('travel_type', 'personal').title()} trip for {request.get('travelers')} traveler(s), {request.get('start_date')} to {request.get('end_date')}.",
            "preference_memory": f"{len(state.get('memory_matches', []))} memories considered.",
            "review_notes": issues or ["Plan passed completeness and budget review."],
        },
        "transport": state.get("transport", {}),
        "hotels": state.get("hotels", {}),
        "weather": state.get("weather", {}),
        "places": places,
        "budget": state.get("budget", {}),
        "itinerary": state.get("itinerary", {}),
        "city_briefing": {
            "destination": destination_city,
            "summary": places.get("summary", f"Live city briefing generated for {destination_city}.") if places else f"Live city briefing generated for {destination_city}",
            "attractions": places.get("attractions", []),
            "food": places.get("food", []),
            "areas": places.get("areas", []),
            "tips": places.get("tips", []),
        },
        "food": {
            "preferences": request.get("food_preferences"),
            "suggestions": cuisine.get("suggestions") or places.get("food") or [],
        },
        "cuisine": {
            "destination": destination_city,
            "preferences": request.get("food_preferences"),
            "suggestions": cuisine.get("suggestions", []),
        },
        "safety": {
            "tips": [
                "Carry passport/ID copies and insurance details.",
                "Save local emergency numbers and embassy contact.",
                "Track weather alerts and transport disruptions daily.",
            ],
            "emergency_contacts": emergency.get("contacts", []),
        },
        "emergency": {
            "destination": destination_city,
            "source": emergency.get("source"),
            "note": emergency.get("note"),
            "contacts": emergency.get("contacts", []),
        },
    }


async def synthesize_itinerary_notes(request: dict[str, Any], days: list[dict[str, Any]]) -> str:
    settings = get_settings()
    if not settings.openai_api_key or not settings.llm_enabled:
        return "LLM synthesis disabled or OpenAI key unavailable; deterministic itinerary generated."
    prompt = (
        "Write a concise travel-planner note for this itinerary. "
        "Mention pacing, budget awareness, and one practical local tip. "
        f"Trip: {request}. Days: {days}"
    )
    try:
        llm = ChatOpenAI(model=settings.openai_model, api_key=settings.openai_api_key, temperature=0.4)
        response = await llm.ainvoke(prompt)
        return str(response.content)
    except Exception as exc:
        return f"LLM synthesis fallback used because the model call failed: {exc}"
