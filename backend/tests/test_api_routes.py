from fastapi.testclient import TestClient

from app.api import routes
from app.main import app


class FakeGraph:
    async def ainvoke(self, *_args, **_kwargs):
        return {
            "trip_id": "trip-test",
            "status": "completed",
            "missing_fields": [],
            "events": [{"agent": "orchestrator", "status": "completed", "message": "Routing to memory."}],
            "final_report": {"overview": {"summary": "Trip planned."}},
            "pdf_path": "reports/trip-test.pdf",
        }


class FakeMemoryStore:
    def __init__(self):
        self.saved = None

    async def save_trip(self, trip):
        self.saved = trip


def test_plan_trip_persists_json_serializable_events(monkeypatch):
    fake_memory = FakeMemoryStore()
    monkeypatch.setattr(routes, "trip_graph", FakeGraph())
    monkeypatch.setattr(routes, "memory_store", fake_memory)

    client = TestClient(app)
    response = client.post(
        "/api/trips/plan",
        json={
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
            "places_of_interest": ["museums"],
            "luxury_preference": "balanced",
            "return_trip": True,
            "user_id": "test-user",
        },
    )

    assert response.status_code == 200
    assert isinstance(fake_memory.saved["events"][0], dict)
    assert fake_memory.saved["events"][0]["agent"] == "orchestrator"
