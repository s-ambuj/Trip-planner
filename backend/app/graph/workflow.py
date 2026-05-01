from __future__ import annotations

from typing import Literal

from langgraph.graph import END, START, StateGraph

from app.agents.nodes import (
    budget_agent,
    final_review_agent,
    hotel_agent,
    itinerary_agent,
    memory_retrieval_agent,
    memory_update_agent,
    orchestrator_agent,
    pdf_generator_agent,
    places_agent,
    transport_agent,
    user_input_agent,
    weather_agent,
)
from app.graph.state import TripGraphState


def route_from_orchestrator(state: TripGraphState) -> Literal["user_input_agent", "memory_retrieval_agent"]:
    if state.get("next_step") == "needs_input":
        return "user_input_agent"
    return "memory_retrieval_agent"


def research_fanout(_: TripGraphState) -> list[str]:
    return ["weather_agent", "transport_agent", "hotel_agent", "places_agent"]


def route_after_review(state: TripGraphState) -> Literal["memory_update_agent", "budget_agent", "itinerary_agent"]:
    if state.get("review_approved"):
        return "memory_update_agent"
    issues = " ".join(state.get("review_issues", [])).lower()
    if "budget" in issues:
        return "budget_agent"
    return "itinerary_agent"


def build_trip_graph():
    builder = StateGraph(TripGraphState)

    builder.add_node("orchestrator", orchestrator_agent)
    builder.add_node("user_input_agent", user_input_agent)
    builder.add_node("memory_retrieval_agent", memory_retrieval_agent)
    builder.add_node("weather_agent", weather_agent)
    builder.add_node("transport_agent", transport_agent)
    builder.add_node("hotel_agent", hotel_agent)
    builder.add_node("places_agent", places_agent)
    builder.add_node("budget_agent", budget_agent)
    builder.add_node("itinerary_agent", itinerary_agent)
    builder.add_node("final_review_agent", final_review_agent)
    builder.add_node("memory_update_agent", memory_update_agent)
    builder.add_node("pdf_generator_agent", pdf_generator_agent)

    builder.add_edge(START, "orchestrator")
    builder.add_conditional_edges(
        "orchestrator",
        route_from_orchestrator,
        {
            "user_input_agent": "user_input_agent",
            "memory_retrieval_agent": "memory_retrieval_agent",
        },
    )
    builder.add_edge("user_input_agent", END)

    builder.add_conditional_edges(
        "memory_retrieval_agent",
        research_fanout,
        ["weather_agent", "transport_agent", "hotel_agent", "places_agent"],
    )
    builder.add_edge(["weather_agent", "transport_agent", "hotel_agent", "places_agent"], "budget_agent")
    builder.add_edge("budget_agent", "itinerary_agent")
    builder.add_edge("itinerary_agent", "final_review_agent")
    builder.add_conditional_edges(
        "final_review_agent",
        route_after_review,
        {
            "memory_update_agent": "memory_update_agent",
            "budget_agent": "budget_agent",
            "itinerary_agent": "itinerary_agent",
        },
    )
    builder.add_edge("memory_update_agent", "pdf_generator_agent")
    builder.add_edge("pdf_generator_agent", END)

    return builder.compile()


trip_graph = build_trip_graph()

