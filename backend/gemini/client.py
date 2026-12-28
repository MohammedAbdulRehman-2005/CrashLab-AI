"""Real Google Gen AI Interactions API client wrapper.

Uses google-genai >= 3.8.0 (Interactions API stable on v1).
Never fabricates responses and never falls back to hardcoded bank fees.
"""

from __future__ import annotations

from typing import Any

from google import genai

from backend.config import Settings


class GeminiNotConfiguredError(RuntimeError):
    """Raised when GEMINI_API_KEY / GOOGLE_API_KEY is not configured."""


class GeminiInvocationError(RuntimeError):
    """Raised when the real Gemini Interactions API call fails."""


def build_genai_client(settings: Settings) -> genai.Client:
    api_key = settings.effective_gemini_api_key
    if not api_key:
        raise GeminiNotConfiguredError(
            "GEMINI_API_KEY is not configured. Live Gemini extraction is unavailable; "
            "no hardcoded fee fallback is used."
        )
    return genai.Client(
        api_key=api_key,
        http_options={"api_version": settings.gemini_api_version},
    )


def create_structured_interaction(
    client: Any,
    *,
    model: str,
    input_payload: Any,
    system_instruction: str,
    json_schema: dict[str, Any],
    store: bool = False,
    timeout_seconds: float = 120.0,
) -> tuple[str, str]:
    """Call the Interactions API with May 2026 `response_format` structured output schema.

    Returns (output_text, interaction_id).
    """
    try:
        interaction = client.interactions.create(
            model=model,
            input=input_payload,
            system_instruction=system_instruction,
            store=store,
            timeout=timeout_seconds,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": json_schema,
            },
        )
    except Exception as exc:
        raise GeminiInvocationError(f"Gemini Interactions API call failed: {exc}") from exc

    output_text = getattr(interaction, "output_text", None)
    if not output_text or not isinstance(output_text, str):
        raise GeminiInvocationError(
            "Gemini Interactions API returned no output_text payload."
        )
    interaction_id = str(getattr(interaction, "id", "") or "")
    return output_text, interaction_id
