"""Real Gemini Interactions API smoke test — skipped honestly if GEMINI_API_KEY is unset."""

from __future__ import annotations

import pytest

from backend.config import get_settings
from backend.gemini.smoke_test import main as smoke_main


@pytest.mark.live_gemini
def test_real_gemini_interactions_smoke() -> None:
    settings = get_settings()
    if not settings.has_gemini_credentials:
        pytest.skip("GEMINI_API_KEY not configured in environment; live smoke test blocked.")
    assert smoke_main() == 0
