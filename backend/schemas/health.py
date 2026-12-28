"""Health & readiness schemas."""

from __future__ import annotations

from backend.schemas.common import StrictBaseModel


class DependencyStatus(StrictBaseModel):
    name: str
    available: bool
    version: str | None = None
    detail: str | None = None


class HealthResponse(StrictBaseModel):
    status: str
    service: str
    version: str
    environment: str
    gemini_credentials_configured: bool
    gemini_api_version: str
    gemini_model_primary: str
    gemini_model_reasoning: str
    gemini_store_interactions: bool
    playwright_enabled: bool
    allowed_issuer_domains: list[str]
    dependencies: list[DependencyStatus]
    registry_document_count: int
