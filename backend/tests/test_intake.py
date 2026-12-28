"""Comprehensive tests for Phase 1 Multimodal Redacted Intake Parser & API.

Covers:
1. Deterministic pre-LLM PII scrubbing (`scrub_intake_text`) and log-redaction safety.
2. FastAPI router tests (`POST /api/charge-verifier/parse-intake`):
   - Invalid image MIME / magic bytes / corrupt payload -> HTTP 422
   - Oversized (> 5 MiB) multipart & JSON base64 uploads -> HTTP 413
   - Empty / invalid requests -> HTTP 400 / 422
   - Missing GEMINI_API_KEY -> HTTP 503 with zero hardcoded fallback
   - Upstream Gemini invocation error / invalid JSON -> HTTP 502
   - Unmatched & ambiguous products -> `matched_product_id=None` + honest `missing_fields`
   - Unambiguous HDFC Millennia match (multimodal PNG + JSON + JPEG + WEBP)
3. Real live `gemini-helium` Interactions API smoke test (`@pytest.mark.live_gemini`).
"""

from __future__ import annotations

import base64
import io
import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.acquisition.registry import ContractRegistry
from backend.api import intake as intake_api
from backend.config import Settings, get_settings
from backend.schemas.charge_verification import ChargeType
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, utc_now
from backend.schemas.evidence import (
    DocumentKind,
    DocumentRecord,
    PageEvidence,
    SecurityInspectionSummary,
)
from backend.schemas.phase1 import MAX_INTAKE_IMAGE_BYTES, IntakeParseResponse
from backend.services.intake_parser import (
    GeminiIntakeParser,
    scrub_intake_text,
)


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------


class _FakeInteractions:
    def __init__(
        self, response_text: str | None = None, error: Exception | None = None
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._response_text = response_text
        self._error = error

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return SimpleNamespace(id="int_intake_mock_001", output_text=self._response_text)


class _FakeClient:
    def __init__(
        self, response_text: str | None = None, error: Exception | None = None
    ) -> None:
        self.interactions = _FakeInteractions(response_text=response_text, error=error)


def _make_valid_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (24, 24)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=(20, 40, 80))
    img.save(buf, format=fmt)
    return buf.getvalue()


def _seed_doc(
    registry: ContractRegistry,
    *,
    document_id: str,
    issuer: str,
    product_name: str,
    variant: str | None,
    effective_from: date | None = None,
    effective_until: date | None = None,
) -> DocumentRecord:
    record = DocumentRecord(
        document_id=document_id,
        document_sha256="a" * 64,
        issuer=issuer,
        product_name=product_name,
        variant=variant,
        document_kind=DocumentKind.TERMS_AND_CONDITIONS,
        title=f"{issuer} {product_name}",
        file_path=f"documents/{document_id}.pdf",
        retrieved_at=utc_now(),
        effective_from=effective_from,
        effective_until=effective_until,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        page_count=1,
        security_summary=SecurityInspectionSummary(
            file_size_bytes=1024,
            page_count=1,
            is_encrypted=False,
            has_javascript=False,
            has_launch_action=False,
            has_embedded_files=False,
            has_open_action=False,
        ),
    )
    page = PageEvidence(
        evidence_id=f"{document_id}_p1",
        document_id=document_id,
        page_number=1,
        text="Test contract page",
        char_count=18,
        has_text_layer=True,
    )
    return registry.save_document(record, [page])


def _make_intake_test_app(
    settings: Settings,
    registry: ContractRegistry,
    *,
    fake_client: Any | None = None,
) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.registry = registry
    if fake_client is not None:
        app.state.intake_parser = GeminiIntakeParser(
            settings=settings, registry=registry, client=fake_client
        )
    app.include_router(intake_api.router)
    return app


# ---------------------------------------------------------------------------
# 1. Deterministic Pre-LLM PII Scrubbing Unit Tests
# ---------------------------------------------------------------------------


def test_scrub_intake_text_redacts_pan_id_otp_cvv_email_phone_with_exact_count() -> None:
    raw = (
        "Alert: Rs. 1,062.00 Late Payment Fee debited on card 4111 1111 1111 1111 "
        "(alt 1234-5678-9012-3456, Aadhaar 123456789012) on 15-May-2026 (2026-05-15). "
        "Total Due INR 25,000. OTP 482910, OTP is 123456, CVV 123, MPIN: 9988. "
        "Email user.name+1@bank-example.in or call +91-9876543210 / 9876543210."
    )

    sanitized, count, categories = scrub_intake_text(raw)

    # Exact redaction count:
    # 1 email + 4 secrets (OTP 482910, OTP is 123456, CVV 123, MPIN: 9988)
    # + 2 phones (+91-9876543210, 9876543210)
    # + 3 IDs (4111 1111 1111 1111, 1234-5678-9012-3456, 123456789012) = 10
    assert count == 10
    assert set(categories) == {"email", "otp_or_cvv", "phone", "card_or_id_digits"}

    # Raw PII must be completely absent
    for secret in (
        "4111 1111 1111 1111",
        "1234-5678-9012-3456",
        "123456789012",
        "482910",
        "123456",
        "CVV 123",
        "9988",
        "user.name+1@bank-example.in",
        "+91-9876543210",
        "9876543210",
    ):
        assert secret not in sanitized

    # Expected deterministic placeholders
    assert "[REDACTED_ID]" in sanitized
    assert "[REDACTED_SECRET]" in sanitized
    assert "[REDACTED_EMAIL]" in sanitized
    assert "[REDACTED_PHONE]" in sanitized

    # Financial amounts and dates MUST stay completely intact!
    assert "Rs. 1,062.00" in sanitized
    assert "INR 25,000" in sanitized
    assert "15-May-2026" in sanitized
    assert "2026-05-15" in sanitized


def test_scrub_intake_text_handles_glued_otp_and_preserves_clean_financial_text() -> None:
    glued = (
        "Alert: Rs. 1,062.00 Late Payment Fee (incl. GST) debited on your "
        "HDFC Bank Millennia Credit Card xx4111 on 15-Aug-2026. "
        "Total Due Rs. 12,500.00. Call 9876543210 orOTP 839201"
    )
    sanitized, count, categories = scrub_intake_text(glued)
    assert count == 2
    assert set(categories) == {"otp_or_cvv", "phone"}
    assert "9876543210" not in sanitized
    assert "839201" not in sanitized
    assert "Rs. 1,062.00" in sanitized
    assert "Rs. 12,500.00" in sanitized
    assert "15-Aug-2026" in sanitized
    assert "xx4111" in sanitized

    clean = (
        "HDFC Bank Millennia Credit Card: Rs. 1,062.00 Late Payment Fee on 15-May-2026 "
        "(statement 2026-05-15). Total Due INR 25,000."
    )
    sanitized_clean, zero_count, empty_cats = scrub_intake_text(clean)
    assert sanitized_clean == clean
    assert zero_count == 0
    assert empty_cats == []


def test_parser_never_sends_or_logs_unredacted_pii(
    test_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    fake_payload = json.dumps(
        {
            "issuer": "HDFC Bank",
            "card_variant": "Millennia",
            "charge_type": "late_payment_fee",
            "reported_amount_inr": "1062.00",
            "tax_included": True,
            "transaction_date": "2026-08-15",
            "confidence_notes": [],
        }
    )
    fake_client = _FakeClient(response_text=fake_payload)
    parser = GeminiIntakeParser(test_settings, registry, client=fake_client)

    raw_pan = "4111 1111 1111 1111"
    raw_otp = "839201"
    raw_phone = "9876543210"
    raw_email = "private.holder@example.com"
    raw_alert = (
        f"Card {raw_pan} charged Rs. 1,062.00 Late Payment Fee on 15-Aug-2026. "
        f"Contact {raw_email} or {raw_phone}, OTP {raw_otp}."
    )

    with caplog.at_level(logging.DEBUG, logger="backend.services.intake_parser"):
        resp = parser.parse(alert_text=raw_alert)

    assert resp.pii_redacted_count == 4
    assert len(fake_client.interactions.calls) == 1
    sent_text = fake_client.interactions.calls[0]["input"][-1]["text"]

    for secret in (raw_pan, raw_otp, raw_phone, raw_email):
        assert secret not in sent_text
        assert secret not in (resp.sanitized_text_preview or "")
        assert secret not in caplog.text


# ---------------------------------------------------------------------------
# 2. FastAPI Router & Contract Tests (Offline, Deterministic)
# ---------------------------------------------------------------------------


def test_parse_intake_rejects_invalid_image_magic_mime_and_corrupt_files_with_422(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    app = _make_intake_test_app(
        test_settings, registry, fake_client=_FakeClient(response_text="{}")
    )
    client = TestClient(app)

    # 1. PDF bytes disguised as PNG
    res_pdf_as_png = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("renamed.png", b"%PDF-1.7\nfake", "image/png")},
    )
    assert res_pdf_as_png.status_code == 422

    # 2. Windows PE (.exe) magic disguised as JPEG
    res_exe_as_jpg = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("payload.jpg", b"MZ\x90\x00\x03\x00fakeexe", "image/jpeg")},
    )
    assert res_exe_as_jpg.status_code == 422

    # 3. Disallowed MIME type
    res_bad_mime = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("doc.pdf", b"%PDF-1.7\nfake", "application/pdf")},
    )
    assert res_bad_mime.status_code == 422

    # 4. Valid PNG magic bytes but corrupt / truncated body (rejected by Pillow)
    res_corrupt_png = client.post(
        "/api/charge-verifier/parse-intake",
        files={
            "screenshot": (
                "corrupt.png",
                b"\x89PNG\r\n\x1a\n" + b"not_a_real_ihdr_chunk",
                "image/png",
            )
        },
    )
    assert res_corrupt_png.status_code == 422

    # 5. Valid PNG bytes declared with mismatched MIME (image/jpeg)
    valid_png = _make_valid_image_bytes("PNG")
    res_mime_mismatch = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("mismatch.jpg", valid_png, "image/jpeg")},
    )
    assert res_mime_mismatch.status_code == 422

    # 6. JSON base64 with PDF bytes disguised as PNG
    res_json_bad_magic = client.post(
        "/api/charge-verifier/parse-intake",
        json={
            "image_base64": base64.b64encode(b"%PDF-1.4\nnot an image").decode("ascii"),
            "image_mime_type": "image/png",
        },
    )
    assert res_json_bad_magic.status_code == 422


def test_parse_intake_rejects_oversized_image_with_413(test_settings: Settings) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    app = _make_intake_test_app(
        test_settings, registry, fake_client=_FakeClient(response_text="{}")
    )
    client = TestClient(app)

    oversized = b"\x89PNG\r\n\x1a\n" + (b"\x00" * MAX_INTAKE_IMAGE_BYTES)
    assert len(oversized) > MAX_INTAKE_IMAGE_BYTES

    res_multipart = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("huge.png", oversized, "image/png")},
    )
    assert res_multipart.status_code == 413

    # Also verify >5MB base64 payload over application/json returns 413
    oversized_b64 = base64.b64encode(oversized).decode("ascii")
    res_json = client.post(
        "/api/charge-verifier/parse-intake",
        json={"image_base64": oversized_b64, "image_mime_type": "image/png"},
    )
    assert res_json.status_code == 413


def test_parse_intake_rejects_empty_requests_with_400_or_422(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    app = _make_intake_test_app(
        test_settings, registry, fake_client=_FakeClient(response_text="{}")
    )
    client = TestClient(app)

    # Empty JSON object
    res_empty_json = client.post("/api/charge-verifier/parse-intake", json={})
    assert res_empty_json.status_code in {400, 422}

    # Whitespace-only alert_text in JSON
    res_blank_json = client.post(
        "/api/charge-verifier/parse-intake", json={"alert_text": "   "}
    )
    assert res_blank_json.status_code in {400, 422}

    # Empty multipart form
    res_blank_form = client.post(
        "/api/charge-verifier/parse-intake", data={"alert_text": "   "}
    )
    assert res_blank_form.status_code in {400, 422}

    # Completely empty body with no content-type
    res_no_ct = client.post("/api/charge-verifier/parse-intake")
    assert res_no_ct.status_code in {400, 422}


def test_parse_intake_missing_api_key_returns_503_with_zero_fallback(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    # test_settings has GEMINI_API_KEY="" and GOOGLE_API_KEY="", and NO fake client injected
    app = _make_intake_test_app(test_settings, registry, fake_client=None)
    client = TestClient(app)

    res = client.post(
        "/api/charge-verifier/parse-intake",
        json={"alert_text": "Rs. 1,062.00 Late Payment Fee debited on 15-Aug-2026."},
    )
    assert res.status_code == 503
    assert "gemini_api_key" in res.json()["detail"].lower()


def test_parse_intake_gemini_invocation_error_returns_502(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    app = _make_intake_test_app(
        test_settings,
        registry,
        fake_client=_FakeClient(error=RuntimeError("upstream unavailable")),
    )
    client = TestClient(app)

    res = client.post(
        "/api/charge-verifier/parse-intake",
        json={"alert_text": "Rs. 590.00 Renewal Fee charged on 10-Jun-2026."},
    )
    assert res.status_code == 502


def test_parse_intake_unmatched_and_ambiguous_products_never_guess(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    _seed_doc(
        registry,
        document_id="doc_hdfc_millennia_v1",
        issuer="HDFC Bank",
        product_name="HDFC Bank Millennia Credit Card",
        variant="Millennia",
        effective_from=date(2025, 4, 25),
    )
    _seed_doc(
        registry,
        document_id="doc_hdfc_master_mitc",
        issuer="HDFC Bank",
        product_name="HDFC Bank Personal Credit Cards (Master MITC)",
        variant="Personal MITC English",
        effective_from=date(2025, 4, 1),
    )

    # 1. Unregistered issuer ("Axis Bank" / "Magnus")
    axis_payload = json.dumps(
        {
            "issuer": "Axis Bank",
            "card_variant": "Magnus",
            "charge_type": "renewal_fee",
            "reported_amount_inr": "14750.00",
            "tax_included": True,
            "statement_date": None,
            "transaction_date": "2026-06-01",
            "confidence_notes": ["Extracted from SMS text."],
        }
    )
    app_axis = _make_intake_test_app(
        test_settings, registry, fake_client=_FakeClient(response_text=axis_payload)
    )
    res_axis = TestClient(app_axis).post(
        "/api/charge-verifier/parse-intake",
        json={
            "alert_text": "Axis Bank Magnus Credit Card renewal fee Rs. 14,750.00 (incl. GST) on 01-Jun-2026."
        },
    )
    assert res_axis.status_code == 200
    parsed_axis = IntakeParseResponse.model_validate(res_axis.json())
    assert parsed_axis.issuer == "Axis Bank"
    assert parsed_axis.card_variant == "Magnus"
    assert parsed_axis.matched_product_id is None
    assert parsed_axis.matched_document_id is None
    assert "product_id" in parsed_axis.missing_fields
    assert "statement_date" in parsed_axis.missing_fields
    assert parsed_axis.reported_amount_inr == Decimal("14750.00")
    assert parsed_axis.requires_user_confirmation is True
    assert any("Axis Bank" in note for note in parsed_axis.confidence_notes)

    # 2. Ambiguous issuer-only ("HDFC Bank" with card_variant=None when 2 HDFC products exist)
    hdfc_ambig_payload = json.dumps(
        {
            "issuer": "HDFC Bank",
            "card_variant": None,
            "charge_type": "late_payment_fee",
            "reported_amount_inr": "1062.00",
            "tax_included": True,
            "transaction_date": "2026-08-15",
            "confidence_notes": [],
        }
    )
    app_ambig = _make_intake_test_app(
        test_settings,
        registry,
        fake_client=_FakeClient(response_text=hdfc_ambig_payload),
    )
    res_ambig = TestClient(app_ambig).post(
        "/api/charge-verifier/parse-intake",
        json={
            "alert_text": "HDFC Bank Credit Card charged Rs. 1,062.00 Late Payment Fee on 15-Aug-2026."
        },
    )
    assert res_ambig.status_code == 200
    parsed_ambig = IntakeParseResponse.model_validate(res_ambig.json())
    assert parsed_ambig.matched_product_id is None
    assert parsed_ambig.matched_document_id is None
    assert "product_id" in parsed_ambig.missing_fields
    assert any("multiple" in note.lower() for note in parsed_ambig.confidence_notes)


def test_parse_intake_unambiguous_hdfc_millennia_multimodal_and_json(
    test_settings: Settings,
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    _seed_doc(
        registry,
        document_id="doc_hdfc_millennia_2025",
        issuer="HDFC Bank",
        product_name="HDFC Bank Millennia Credit Card",
        variant="Millennia",
        effective_from=date(2025, 4, 25),
        effective_until=date(2026, 7, 19),
    )
    _seed_doc(
        registry,
        document_id="doc_hdfc_millennia_2026",
        issuer="HDFC Bank",
        product_name="HDFC Bank Millennia Credit Card",
        variant="Millennia",
        effective_from=date(2026, 7, 20),
        effective_until=None,
    )
    _seed_doc(
        registry,
        document_id="doc_hdfc_master_mitc",
        issuer="HDFC Bank",
        product_name="HDFC Bank Personal Credit Cards (Master MITC)",
        variant="Personal MITC English",
        effective_from=date(2025, 4, 1),
    )

    millennia_payload = json.dumps(
        {
            "issuer": "HDFC Bank",
            "card_variant": "Millennia",
            "charge_type": "late_payment_fee",
            "reported_amount_inr": "1062.00",
            "tax_included": True,
            "statement_date": "2026-08-12",
            "transaction_date": "2026-08-15",
            "payment_due_date": "2026-08-10",
            "outstanding_balance_inr": "12500.00",
            "transaction_amount_inr": None,
            "transaction_category": None,
            "is_dcc_transaction": None,
            "confidence_notes": ["Extracted from screenshot and SMS text."],
        }
    )
    fake_client = _FakeClient(response_text=millennia_payload)
    app = _make_intake_test_app(test_settings, registry, fake_client=fake_client)
    client = TestClient(app)

    png_bytes = _make_valid_image_bytes("PNG")
    res_multi = client.post(
        "/api/charge-verifier/parse-intake",
        data={
            "alert_text": (
                "Alert: Rs. 1,062.00 Late Payment Fee (incl. GST) on HDFC Bank Millennia Credit Card "
                "on 15-Aug-2026. Total Due Rs. 12,500.00. Call 9876543210 orOTP 839201"
            )
        },
        files={"screenshot": ("alert.png", png_bytes, "image/png")},
    )
    assert res_multi.status_code == 200
    parsed = IntakeParseResponse.model_validate(res_multi.json())

    assert parsed.source_modality == "multimodal"
    assert parsed.matched_product_id == "hdfc-bank__hdfc-bank-millennia-credit-card__millennia"
    assert parsed.matched_document_id == "doc_hdfc_millennia_2026"
    assert parsed.charge_type == ChargeType.LATE_PAYMENT_FEE
    assert parsed.reported_amount_inr == Decimal("1062.00")
    assert parsed.outstanding_balance_inr == Decimal("12500.00")
    assert parsed.transaction_date == date(2026, 8, 15)
    assert parsed.statement_date == date(2026, 8, 12)
    assert parsed.payment_due_date == date(2026, 8, 10)
    assert parsed.tax_included is True
    assert parsed.pii_redacted_count == 2
    assert set(parsed.pii_redacted_categories) == {"otp_or_cvv", "phone"}
    assert parsed.missing_fields == []
    assert parsed.requires_user_confirmation is True
    assert parsed.model_id == "gemini-helium"
    assert parsed.api_version == "v1"
    assert parsed.interaction_id == "int_intake_mock_001"

    # Verify Interactions API contract sent to google-genai
    assert len(fake_client.interactions.calls) == 1
    call = fake_client.interactions.calls[0]
    assert call["model"] == "gemini-helium"
    assert call["store"] is False
    assert call["response_format"]["type"] == "text"
    assert call["response_format"]["mime_type"] == "application/json"
    assert "properties" in call["response_format"]["schema"]
    assert call["input"][0]["type"] == "image"
    assert call["input"][0]["mime_type"] == "image/png"
    assert call["input"][1]["type"] == "text"
    assert "<untrusted_intake" in call["input"][1]["text"]
    assert "9876543210" not in call["input"][1]["text"]
    assert "839201" not in call["input"][1]["text"]

    # Also verify valid JPEG & WEBP image-only requests via JSON and multipart
    jpeg_bytes = _make_valid_image_bytes("JPEG")
    res_jpeg = client.post(
        "/api/charge-verifier/parse-intake",
        json={
            "image_base64": base64.b64encode(jpeg_bytes).decode("ascii"),
            "image_mime_type": "image/jpeg",
        },
    )
    assert res_jpeg.status_code == 200
    assert res_jpeg.json()["source_modality"] == "image"
    assert res_jpeg.json()["sanitized_text_preview"] is None

    webp_bytes = _make_valid_image_bytes("WEBP")
    res_webp = client.post(
        "/api/charge-verifier/parse-intake",
        files={"screenshot": ("shot.webp", webp_bytes, "image/webp")},
    )
    assert res_webp.status_code == 200
    assert res_webp.json()["source_modality"] == "image"


# ---------------------------------------------------------------------------
# 3. Real Live `gemini-helium` Interactions API Smoke Test
# ---------------------------------------------------------------------------


@pytest.mark.live_gemini
def test_live_gemini_helium_redacted_intake_smoke() -> None:
    settings = get_settings()
    if not settings.has_gemini_credentials:
        pytest.skip("GEMINI_API_KEY not configured in environment; live smoke test skipped.")

    registry = ContractRegistry(Path(settings.registry_db_path))
    parser = GeminiIntakeParser(settings=settings, registry=registry)

    alert = (
        "Alert: Rs. 1,062.00 Late Payment Fee (incl. GST) debited on your "
        "HDFC Bank Millennia Credit Card xx4111 on 15-Aug-2026. "
        "Total Due Rs. 12,500.00. Call 9876543210 orOTP 839201"
    )
    resp = parser.parse(alert_text=alert)

    assert resp.pii_redacted_count >= 2
    assert "9876543210" not in (resp.sanitized_text_preview or "")
    assert "839201" not in (resp.sanitized_text_preview or "")
    assert resp.charge_type == ChargeType.LATE_PAYMENT_FEE
    assert resp.reported_amount_inr == Decimal("1062.00")
    assert resp.transaction_date == date(2026, 8, 15)
    assert resp.requires_user_confirmation is True
    assert resp.model_id == settings.gemini_model_primary
    assert resp.api_version == settings.gemini_api_version
    assert isinstance(resp.interaction_id, str)
    # Against live data/registry.db, HDFC Bank Millennia Credit Card must unambiguously match
    assert resp.matched_product_id == "hdfc-bank__hdfc-bank-millennia-credit-card__millennia"
    assert resp.matched_document_id is not None
