from datetime import date
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


TravelType = Literal["solo", "family", "couple", "business", "friends"]
LuxuryLevel = Literal["budget", "balanced", "luxury"]


class TripRequest(BaseModel):
    source: str = Field(..., min_length=2)
    destination: str = Field(..., min_length=2)
    start_date: date
    end_date: date
    budget: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    travelers: int = Field(..., ge=1, le=20)
    travel_type: TravelType = "solo"
    hotel_preferences: str = "clean, central, well-rated"
    food_preferences: str = "local food"
    transport_preferences: str = "best value"
    places_of_interest: list[str] = Field(default_factory=list)
    luxury_preference: LuxuryLevel = "balanced"
    return_trip: bool = True
    user_id: str = "demo-user"

    @model_validator(mode="after")
    def validate_dates(self) -> "TripRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class StatusEvent(BaseModel):
    agent: str
    status: Literal["started", "completed", "warning", "failed"]
    message: str


class TripPlanResponse(BaseModel):
    trip_id: str = Field(default_factory=lambda: str(uuid4()))
    status: Literal["needs_input", "completed", "failed"]
    missing_fields: list[str] = Field(default_factory=list)
    events: list[StatusEvent] = Field(default_factory=list)
    plan: dict[str, Any] = Field(default_factory=dict)
    pdf_url: str | None = None


class HealthResponse(BaseModel):
    status: str
    services: dict[str, str]
