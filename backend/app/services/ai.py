from __future__ import annotations

from app.core.config import get_settings


async def ai_summarize(prompt: str, *, max_tokens: int = 400) -> str | None:
    """Return a short AI summary, or None when AI is unavailable."""
    settings = get_settings()
    if not getattr(settings, "openai_api_key", None) or not getattr(settings, "llm_enabled", True):
        return None
    try:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.openai_api_key)
        response = await client.chat.completions.create(
            model=getattr(settings, "openai_model", "gpt-4o-mini"),
            max_tokens=max_tokens,
            temperature=0.3,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a concise travel assistant. Be brief, specific, and practical. "
                        "No markdown headers. No filler phrases. Return only exactly what is requested."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        )
        text = response.choices[0].message.content or ""
        return text.strip() or None
    except Exception:
        return None
