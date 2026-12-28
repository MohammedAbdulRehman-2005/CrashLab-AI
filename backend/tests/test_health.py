"""Foundation smoke tests for FastAPI /api/health and security headers."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_endpoint_ok_and_no_secret_leak(client: TestClient) -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "crashlab-ai-v3"
    assert body["gemini_credentials_configured"] is False
    assert body["gemini_model_primary"] == "gemini-helium"
    assert body["gemini_model_reasoning"] == "gemini-4-carbon"
    assert body["gemini_store_interactions"] is False
    assert body["registry_document_count"] == 0
    assert "hdfc.bank.in" in body["allowed_issuer_domains"]
    assert "sbicard.com" in body["allowed_issuer_domains"]
    # Confirm key fields are never exposed
    assert "api_key" not in str(body).lower()
    # Security headers
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"


def test_health_lists_core_dependencies(client: TestClient) -> None:
    body = client.get("/api/health").json()
    names = {d["name"]: d["available"] for d in body["dependencies"]}
    for pkg in ("google-genai", "fastapi", "pydantic", "httpx", "playwright", "pymupdf", "pdfplumber", "pypdf"):
        assert names[pkg] is True, f"Expected dependency {pkg} to be installed"
