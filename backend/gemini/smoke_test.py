"""Minimal real Gemini Interactions API smoke test CLI.

Usage:
    python -m backend.gemini.smoke_test
"""

from __future__ import annotations

import json
import sys

from pydantic import BaseModel

from backend.config import get_settings
from backend.gemini.client import (
    GeminiInvocationError,
    GeminiNotConfiguredError,
    build_genai_client,
    create_structured_interaction,
)


class SmokeTestResponse(BaseModel):
    status: str
    model_echo: str
    note: str


def main() -> int:
    settings = get_settings()
    try:
        client = build_genai_client(settings)
    except GeminiNotConfiguredError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 2

    try:
        raw_json, interaction_id = create_structured_interaction(
            client,
            model=settings.gemini_model_primary,
            input_payload=(
                "Respond with status='ok', model_echo set to the model name you are running as "
                "(or 'gemini-helium'), and note='smoke_test_passed'."
            ),
            system_instruction="Return strictly JSON matching the schema.",
            json_schema=SmokeTestResponse.model_json_schema(),
            store=False,
            timeout_seconds=30.0,
        )
        parsed = SmokeTestResponse.model_validate_json(raw_json)
        print(
            json.dumps(
                {
                    "ok": True,
                    "api_version": settings.gemini_api_version,
                    "model": settings.gemini_model_primary,
                    "interaction_id": interaction_id,
                    "parsed": parsed.model_dump(),
                },
                indent=2,
            )
        )
        return 0
    except (GeminiInvocationError, Exception) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
