from typing import Annotated, Any, TypedDict
import operator


class TripGraphState(TypedDict, total=False):
    trip_id: str
    request: dict[str, Any]
    missing_fields: list[str]
    next_step: str
    status: str

    preferences: dict[str, Any]
    memory_matches: list[dict[str, Any]]

    weather: dict[str, Any]
    transport: dict[str, Any]
    hotels: dict[str, Any]
    places: dict[str, Any]
    cuisine: dict[str, Any]
    emergency: dict[str, Any]
    budget: dict[str, Any]
    itinerary: dict[str, Any]
    final_report: dict[str, Any]

    review_approved: bool
    review_attempts: int
    retry_counts: dict[str, int]
    pdf_path: str

    events: Annotated[list[dict[str, str]], operator.add]
    review_issues: Annotated[list[str], operator.add]

