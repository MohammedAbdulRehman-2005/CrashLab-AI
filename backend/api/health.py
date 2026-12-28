"""Health & dependency readiness endpoint (never exposes secrets)."""

from __future__ import annotations

import importlib.metadata

from fastapi import APIRouter, Request

from backend.config import get_settings
from backend.schemas.health import DependencyStatus, HealthResponse

router = APIRouter(prefix="/api", tags=["health"])


def _pkg_status(pkg_name: str) -> DependencyStatus:
    try:
        version = importlib.metadata.version(pkg_name)
        return DependencyStatus(name=pkg_name, available=True, version=version)
    except importlib.metadata.PackageNotFoundError:
        return DependencyStatus(
            name=pkg_name, available=False, detail="Package not installed"
        )


@router.get("/health", response_model=HealthResponse)
def get_health(request: Request) -> HealthResponse:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    registry = request.app.state.registry
    deps = [
        _pkg_status("google-genai"),
        _pkg_status("fastapi"),
        _pkg_status("pydantic"),
        _pkg_status("httpx"),
        _pkg_status("playwright"),
        _pkg_status("pymupdf"),
        _pkg_status("pdfplumber"),
        _pkg_status("pypdf"),
    ]
    return HealthResponse(
        status="ok",
        service="crashlab-ai-v3",
        version="0.1.0",
        environment=settings.crashlab_env,
        gemini_credentials_configured=settings.has_gemini_credentials,
        gemini_api_version=settings.gemini_api_version,
        gemini_model_primary=settings.gemini_model_primary,
        gemini_model_reasoning=settings.gemini_model_reasoning,
        gemini_store_interactions=settings.gemini_store_interactions,
        playwright_enabled=settings.crashlab_enable_playwright,
        allowed_issuer_domains=list(settings.allowed_issuer_domains),
        dependencies=deps,
        registry_document_count=registry.count_documents(),
    )
