from __future__ import annotations

import json
from typing import Any

from app.core.config import get_settings


async def summarize_with_agents_sdk(report: dict[str, Any]) -> dict[str, Any]:
    """Optionally run an OpenAI Agents SDK reviewer over the final plan."""
    settings = get_settings()
    if not settings.openai_api_key or not settings.llm_enabled or not settings.openai_agents_sdk_enabled:
        return {"enabled": False, "summary": "OpenAI Agents SDK reviewer is disabled."}

    try:
        from agents import Agent, Runner
    except Exception as exc:
        return {
            "enabled": False,
            "summary": "Install openai-agents to enable the Agents SDK reviewer.",
            "error": str(exc),
        }

    compact = {
        "overview": report.get("overview", {}),
        "transport": report.get("transport", {}).get("recommended", {}),
        "weather": report.get("weather", {}).get("trip_day_forecast") or report.get("weather", {}).get("forecast", []),
        "budget": report.get("budget", {}),
        "itinerary_days": report.get("itinerary", {}).get("days", []),
    }
    agent = Agent(
        name="Trip Plan Reviewer",
        instructions=(
            "Review the trip plan for practical quality. Return exactly three concise bullets: "
            "best route choice, weather/date caution, and itinerary pacing improvement."
        ),
        model=settings.openai_model,
    )

    try:
        result = await Runner.run(agent, json.dumps(compact, default=str))
        return {"enabled": True, "summary": str(result.final_output)}
    except Exception as exc:
        return {"enabled": False, "summary": "Agents SDK reviewer could not run.", "error": str(exc)}
