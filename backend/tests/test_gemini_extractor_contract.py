"""Unit tests verifying Interactions API SDK contract and NO hardcoded fee fallback.

IMPORTANT: These tests use a mock client object strictly to validate request schema shape,
error propagation, and absence of fallback logic. They are NOT live Gemini measurements.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.pipeline import ContractCompilerPipeline
from backend.config import Settings
from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError
from backend.gemini.extractor import GeminiContractExtractor
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin


class _FakeInteractions:
    def __init__(self, response_text: str | None = None, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._response_text = response_text
        self._error = error

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return SimpleNamespace(id="int_mock_001", output_text=self._response_text)


class _FakeClient:
    def __init__(self, response_text: str | None = None, error: Exception | None = None) -> None:
        self.interactions = _FakeInteractions(response_text=response_text, error=error)


def test_missing_api_key_returns_503_with_no_hardcoded_fallback(
    client: TestClient, sample_contract_pdf: bytes
) -> None:
    up = client.post(
        "/api/registry/upload",
        files={"file": ("mitc.pdf", sample_contract_pdf, "application/pdf")},
        data={"issuer": "Sample", "product_name": "Card"},
    ).json()
    doc_id = up["document"]["document_id"]

    res = client.post("/api/compiler/extract", json={"document_id": doc_id})
    assert res.status_code == 503
    assert "no hardcoded fee fallback" in res.json()["detail"].lower()


def test_extractor_uses_may_2026_interactions_response_format_and_store_false(
    test_settings: Settings, sample_contract_pdf: bytes
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, registry)
    doc, pages = acq.ingest_pdf_bytes(
        sample_contract_pdf,
        issuer="Sample Test Bank",
        product_name="Sample Test Card",
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
    )

    payload = json.dumps(
        {
            "effective_from": "2025-04-01",
            "extracted_rules": [
                {
                    "rule_id": "r_joining_01",
                    "rule_type": "joining_fee",
                    "product_scope": "Sample Test Card",
                    "summary": "Joining fee Rs. 500",
                    "unit": "INR",
                    "amount_inr": "500",
                    "page_number": 1,
                    "source_quote": "Joining Fee: Rs. 500 plus applicable GST.",
                }
            ],
            "abstentions": [],
        }
    )
    fake_client = _FakeClient(response_text=payload)
    extractor = GeminiContractExtractor(test_settings, client=fake_client)
    pipeline = ContractCompilerPipeline(test_settings, registry, extractor=extractor)
    report = pipeline.compile_document_live(doc.document_id)

    assert len(fake_client.interactions.calls) == 1
    call = fake_client.interactions.calls[0]
    assert call["model"] == "gemini-helium"
    assert call["store"] is False
    assert "response_mime_type" not in call
    assert call["response_format"]["type"] == "text"
    assert call["response_format"]["mime_type"] == "application/json"
    assert "properties" in call["response_format"]["schema"]
    assert call["input"][0]["type"] == "document"
    assert call["input"][0]["mime_type"] == "application/pdf"
    assert "<untrusted_document" in call["input"][1]["text"]

    assert report.origin == RuleOrigin.LIVE_GEMINI_EXTRACTED
    assert report.summary_counts["verified_textual_structural"] == 1


def test_extractor_raises_on_api_failure_and_bad_json_without_fallback(
    test_settings: Settings, sample_contract_pdf: bytes
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, registry)
    doc, pages = acq.ingest_pdf_bytes(
        sample_contract_pdf,
        issuer="Sample",
        product_name="Card",
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
    )

    failing = GeminiContractExtractor(test_settings, client=_FakeClient(error=RuntimeError("boom")))
    with pytest.raises(GeminiInvocationError):
        failing.extract(doc, pages)

    bad_json = GeminiContractExtractor(test_settings, client=_FakeClient(response_text="{not json"))
    with pytest.raises(GeminiInvocationError):
        bad_json.extract(doc, pages)

    no_key = GeminiContractExtractor(test_settings)
    with pytest.raises(GeminiNotConfiguredError):
        no_key.extract(doc, pages)


def test_verify_envelope_refuses_live_origin_spoofing(
    client: TestClient, sample_contract_pdf: bytes
) -> None:
    up = client.post(
        "/api/registry/upload",
        files={"file": ("mitc.pdf", sample_contract_pdf, "application/pdf")},
        data={"issuer": "Sample", "product_name": "Card"},
    ).json()
    doc_id = up["document"]["document_id"]
    res = client.post(
        f"/api/compiler/verify-envelope?document_id={doc_id}&origin=live_gemini_extracted",
        json={"extracted_rules": []},
    )
    assert res.status_code == 400
