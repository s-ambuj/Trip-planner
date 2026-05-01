from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from langsmith import traceable, tracing_context

from app.core.config import get_settings
from app.graph.workflow import trip_graph
from app.memory.store import memory_store
from app.models.schemas import HealthResponse, TripPlanResponse, TripRequest


router = APIRouter()
settings = get_settings()


@traceable(name="langsmith_trip_planner_trace_check")
def _trace_check(project: str) -> dict[str, str]:
    return {"status": "ok", "project": project}


@traceable(name="multi_agent_trip_planner")
async def _run_trip_planner(payload: TripRequest, request_data: dict[str, Any]) -> dict[str, Any]:
    return await trip_graph.ainvoke(
        {
            "request": request_data,
            "events": [],
            "review_issues": [],
            "review_attempts": 0,
            "retry_counts": {},
        },
        config={
            "configurable": {"thread_id": f"trip-{payload.user_id}"},
            "run_name": "multi_agent_trip_planner",
            "tags": ["trip-planner", "langgraph", payload.destination],
            "metadata": {
                "user_id": payload.user_id,
                "source": payload.source,
                "destination": payload.destination,
                "project": settings.langsmith_project,
            },
        },
    )


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    configured = {
        "openai": "configured" if settings.openai_api_key else "missing",
        "openai_agents_sdk": "enabled" if settings.openai_agents_sdk_enabled else "disabled",
        "openweathermap": "configured" if settings.openweathermap_api_key else "missing",
        "open_meteo": "configured",
        "tomtom": "configured" if settings.tomtom_api_key else "missing",
        "tavily": "configured" if settings.tavily_api_key else "missing",
        "serper": "configured" if settings.serper_api_key else "missing",
        "rapidapi": "configured" if settings.rapidapi_key else "missing",
        "langsmith": "configured" if settings.langsmith_api_key else "missing",
        "langsmith_tracing": "enabled" if str(settings.langsmith_tracing).lower() == "true" and settings.langsmith_api_key else "disabled",
        "langsmith_project": settings.langsmith_project,
        **memory_store.service_status,
    }
    return HealthResponse(status="ok", services=configured)


@router.post("/tracing/test")
async def tracing_test() -> dict[str, str]:
    tracing_enabled = str(settings.langsmith_tracing).lower() == "true" and bool(settings.langsmith_api_key)
    with tracing_context(enabled=tracing_enabled, project_name=settings.langsmith_project):
        return _trace_check(settings.langsmith_project)


@router.post("/trips/plan", response_model=TripPlanResponse)
async def plan_trip(payload: TripRequest) -> TripPlanResponse:
    request_data = payload.model_dump(mode="json")
    tracing_enabled = str(settings.langsmith_tracing).lower() == "true" and bool(settings.langsmith_api_key)
    with tracing_context(enabled=tracing_enabled, project_name=settings.langsmith_project):
        state = await _run_trip_planner(payload, request_data)

    trip_id = state["trip_id"]
    pdf_url = f"/api/trips/{trip_id}/pdf" if state.get("pdf_path") else None
    response = TripPlanResponse(
        trip_id=trip_id,
        status=state.get("status", "completed"),
        missing_fields=state.get("missing_fields", []),
        events=state.get("events", []),
        plan=state.get("final_report", {}),
        pdf_url=pdf_url,
    )
    if response.status == "completed":
        await memory_store.save_trip(jsonable_encoder(
            {
                "trip_id": trip_id,
                "request": request_data,
                "summary": response.plan.get("overview", {}).get("summary", "Trip planned."),
                "plan": response.plan,
                "pdf_path": state.get("pdf_path"),
                "events": response.events,
            }
        ))
    return response


@router.get("/trips/{trip_id}")
async def get_trip(trip_id: str) -> dict[str, Any]:
    trip = await memory_store.get_trip(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    return trip


@router.get("/trips/{trip_id}/pdf")
async def get_trip_pdf(trip_id: str) -> FileResponse:
    trip = await memory_store.get_trip(trip_id)
    path = trip.get("pdf_path") if trip else str(Path(settings.reports_dir) / f"{trip_id}.pdf")
    
    # Ensure we have the absolute path
    if not Path(path).is_absolute():
        path = Path(settings.reports_dir) / path
    
    if not path or not Path(path).exists():
        raise HTTPException(status_code=404, detail="PDF not found")
    
    # Return with proper headers for iframe embedding
    return FileResponse(
        path, 
        filename=f"trip-plan-{trip_id}.pdf", 
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename=\"trip-plan-{trip_id}.pdf\"",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET",
            "Access-Control-Allow-Headers": "*",
        }
    )
