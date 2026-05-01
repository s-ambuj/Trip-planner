import pytest

from app.agents.nodes import required_missing
from app.graph.workflow import route_after_review, route_from_orchestrator, trip_graph


def test_required_missing_detects_core_fields():
    assert required_missing({"source": "NYC", "destination": ""}) == ["destination", "start_date", "end_date", "budget", "travelers"]


def test_orchestrator_router():
    assert route_from_orchestrator({"next_step": "needs_input"}) == "user_input_agent"
    assert route_from_orchestrator({"next_step": "memory"}) == "memory_retrieval_agent"


def test_review_router():
    assert route_after_review({"review_approved": True}) == "memory_update_agent"
    assert route_after_review({"review_approved": False, "review_issues": ["Budget needs optimization."]}) == "budget_agent"
    assert route_after_review({"review_approved": False, "review_issues": ["Missing itinerary."]}) == "itinerary_agent"


@pytest.mark.asyncio
async def test_graph_normalizes_india_airport_codes():
    result = await trip_graph.ainvoke(
        {
            "request": {
                "source": "BOM",
                "destination": "MAA",
                "start_date": "2026-06-10",
                "end_date": "2026-06-12",
                "budget": 36000,
                "currency": "INR",
                "travelers": 2,
                "travel_type": "couple",
                "hotel_preferences": "central boutique",
                "food_preferences": "vegetarian local food",
                "transport_preferences": "flight",
                "places_of_interest": ["temples", "beach"],
                "luxury_preference": "balanced",
                "return_trip": True,
                "user_id": "test-user",
            },
            "events": [],
            "review_issues": [],
            "review_attempts": 0,
            "retry_counts": {},
        }
    )
    assert result["final_report"]["title"] == "Mumbai to Chennai Trip Plan"
    assert result["final_report"]["weather"]["destination"] == "Chennai"
    assert result["final_report"]["places"]["destination"] == "Chennai"
    assert result["final_report"]["budget"]["currency"] == "INR"
    assert result["final_report"]["budget"]["approved"] is True
    assert "morning" in result["final_report"]["itinerary"]["days"][0]
    assert result["final_report"]["city_briefing"]["summary"]
    assert result["final_report"]["places"]["attractions"]
    assert result["final_report"]["food"]["suggestions"]
    assert result["final_report"]["transport"]["trains"]["options"]
    assert result["final_report"]["transport"]["cabs"]["options"]


@pytest.mark.asyncio
async def test_graph_generates_plan_with_fallbacks():
    result = await trip_graph.ainvoke(
        {
            "request": {
                "source": "LAX",
                "destination": "SFO",
                "start_date": "2026-06-10",
                "end_date": "2026-06-12",
                "budget": 1200,
                "currency": "USD",
                "travelers": 2,
                "travel_type": "couple",
                "hotel_preferences": "central boutique",
                "food_preferences": "vegetarian local food",
                "transport_preferences": "flight",
                "places_of_interest": ["museums", "waterfront"],
                "luxury_preference": "balanced",
                "return_trip": True,
                "user_id": "test-user",
            },
            "events": [],
            "review_issues": [],
            "review_attempts": 0,
            "retry_counts": {},
        }
    )
    assert result["status"] == "completed"
    assert result["final_report"]["itinerary"]["days"]
    assert result["pdf_path"].endswith(".pdf")
