"""Tests for real PyMuPDF bounding-box cropping, CONFLICTING_CLAUSES, and execution transparency."""

from __future__ import annotations

import struct
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.acquisition.cropper import locate_document_evidence, render_evidence_crop_png
from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.charge_verifier import verify_charge
from backend.compiler.pipeline import compile_from_envelope
from backend.config import Settings, get_settings
from backend.main import create_app
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    ChargeType,
    ChargeVerificationRequest,
    FindingStatus,
)
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin, SemanticVerificationStatus
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule
from backend.tests.conftest import make_pdf_bytes


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    w, h = struct.unpack(">II", png_bytes[16:24])
    return w, h


def test_pymupdf_quote_and_table_cropping_and_routes(
    test_settings: Settings, sample_contract_pdf: bytes
) -> None:
    app = create_app(settings_override=test_settings)
    with TestClient(app) as tc:
        up = tc.post(
            "/api/registry/upload",
            files={"file": ("sample_mitc.pdf", sample_contract_pdf, "application/pdf")},
            data={
                "issuer": "Sample Test Bank",
                "product_name": "Sample Test Card",
                "document_kind": "mitc",
            },
        )
        assert up.status_code == 200
        doc_id = up.json()["document"]["document_id"]

        # Full page PNG dimensions for comparison
        full_res = tc.get(f"/api/registry/documents/{doc_id}/pages/1/image")
        assert full_res.status_code == 200
        full_w, full_h = _png_dimensions(full_res.content)

        # 1. Locate exact quote on page 1
        quote = "Joining Fee: Rs. 500 plus applicable GST."
        loc_res = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/locate",
            params={"quote": quote},
        )
        assert loc_res.status_code == 200
        loc = loc_res.json()
        assert loc["found"] is True
        assert loc["bbox"] is not None and len(loc["bbox"]) == 4
        assert loc["page_width"] > 0 and loc["page_height"] > 0
        assert loc["crop_image_url"].startswith(
            f"/api/registry/documents/{doc_id}/pages/1/crop?bbox="
        )

        # 2. Fetch cropped PNG via crop_image_url -> valid PNG smaller than full page!
        crop_res = tc.get(loc["crop_image_url"])
        assert crop_res.status_code == 200
        assert crop_res.headers["content-type"] == "image/png"
        crop_w, crop_h = _png_dimensions(crop_res.content)
        assert crop_w > 20 and crop_h > 15
        assert crop_h < full_h

        # 3. Direct quote crop endpoint also works
        quote_crop_res = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/crop",
            params={"quote": quote},
        )
        assert quote_crop_res.status_code == 200
        assert quote_crop_res.content.startswith(b"\x89PNG\r\n\x1a\n")

        # 4. Table bbox extraction & table_index crop endpoint
        pages_res = tc.get(f"/api/registry/documents/{doc_id}/pages")
        assert pages_res.status_code == 200
        p1_tables = pages_res.json()[0]["tables"]
        assert len(p1_tables) >= 1
        assert p1_tables[0]["bbox"] is not None
        assert p1_tables[0]["crop_image_url"] is not None

        tbl_crop_res = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/crop",
            params={"table_index": 0},
        )
        assert tbl_crop_res.status_code == 200
        tw, th = _png_dimensions(tbl_crop_res.content)
        assert tw > 50 and th > 40 and th < full_h

        # 5. Missing quote -> locate returns found=False; crop returns 404 (never fabricates!)
        miss_loc = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/locate",
            params={"quote": "This nonexistent phrase never appears anywhere on page 1."},
        )
        assert miss_loc.status_code == 200
        assert miss_loc.json()["found"] is False
        assert miss_loc.json()["crop_image_url"] is None

        miss_crop = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/crop",
            params={"quote": "This nonexistent phrase never appears anywhere on page 1."},
        )
        assert miss_crop.status_code == 404

        # 6. Malformed bbox -> 400
        bad_bbox = tc.get(
            f"/api/registry/documents/{doc_id}/pages/1/crop",
            params={"bbox": "100,100,50,50"},
        )
        assert bad_bbox.status_code == 400


def test_real_ingested_official_pdf_pymupdf_cropping() -> None:
    """Verify real PyMuPDF cropping directly on the real acquired HDFC Bank PDFs in data/registry.db."""
    settings = get_settings()
    if not settings.registry_db_path.exists():
        pytest.skip("data/registry.db not present.")
    reg = ContractRegistry(settings.registry_db_path)
    doc = reg.get_document("doc_ce5f2a1bfb3f_7acc61") or reg.get_document("doc_b8e7729995fc_34eef3")
    if doc is None:
        pytest.skip("Real HDFC PDF not present in local data/registry.db.")

    pages = reg.get_pages(doc.document_id)
    page1 = pages[0]
    quote = (
        "5% CashBack on 10 Online Merchants"
        if doc.document_id == "doc_ce5f2a1bfb3f_7acc61"
        else "PART I KEY FACT STATEMENT"
    )
    target_page = 2 if doc.document_id == "doc_ce5f2a1bfb3f_7acc61" else 1
    loc, crop_url = locate_document_evidence(doc, settings, target_page, quote=quote)
    assert loc.found is True
    assert loc.bbox is not None
    assert crop_url is not None

    crop_path, _ = render_evidence_crop_png(doc, settings, target_page, quote=quote)
    assert crop_path.is_file()
    crop_w, crop_h = _png_dimensions(crop_path.read_bytes())
    assert crop_w > 40 and crop_h > 20
    if page1.image_height:
        assert crop_h < page1.image_height


def test_conflicting_clauses_dates_interest_free_and_fees_with_dual_page_refs(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    page1 = (
        "SECTION A — SUMMARY SCHEDULE\n"
        "Effective from: 2025-04-01\n"
        "Renewal Membership Fee: Rs. 500 per annum plus GST (effective 2025-04-01).\n"
        "Finance Charges: 3.50% per month (42.00% APR) on daily reducing balance. "
        "Interest-free period up to 50 days.\n"
        "Goods and Services Tax (GST): 18% applicable on all fees.\n"
    )
    page2 = (
        "SECTION B — DETAILED TERMS\n"
        "Revised Renewal Membership Fee: Rs. 999 per annum plus GST (effective 2025-06-01).\n"
        "Interest Charges: 3.50% per month (42.00% APR) on daily reducing balance. "
        "Interest-free credit period is up to 45 days.\n"
    )
    pdf = make_pdf_bytes([page1, page2], title="Conflicting Clauses Contract")
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="Conflict Test Bank",
        product_name="Dual Clause Card",
        variant="Standard",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    doc = doc.model_copy(update={"effective_from": date(2025, 4, 1)})
    reg.save_document(doc, pages)

    env = ExtractionEnvelope(
        effective_from="2025-04-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="ren_page1",
                rule_type="renewal_fee",
                product_scope="Standard",
                summary="Renewal fee Rs. 500 effective 2025-04-01",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                effective_from="2025-04-01",
                page_number=1,
                source_quote="Renewal Membership Fee: Rs. 500 per annum plus GST (effective 2025-04-01).",
            ),
            RawExtractedRule(
                rule_id="ren_page2",
                rule_type="renewal_fee",
                product_scope="Standard",
                summary="Renewal fee Rs. 999 effective 2025-06-01",
                unit="INR",
                amount_inr="999.00",
                gst_applicable=True,
                effective_from="2025-06-01",
                page_number=2,
                source_quote="Revised Renewal Membership Fee: Rs. 999 per annum plus GST (effective 2025-06-01).",
            ),
            RawExtractedRule(
                rule_id="int_page1",
                rule_type="interest_rate",
                product_scope="Standard",
                summary="Finance charge 42% APR, 50 days interest-free",
                unit="percent_per_month",
                percent_value="3.50",
                annual_apr_percent="42.00",
                methodology="daily_reducing_balance",
                interest_free_max_days=50,
                effective_from="2025-04-01",
                page_number=1,
                source_quote="Interest-free period up to 50 days.",
            ),
            RawExtractedRule(
                rule_id="int_page2",
                rule_type="interest_rate",
                product_scope="Standard",
                summary="Finance charge 42% APR, 45 days interest-free",
                unit="percent_per_month",
                percent_value="3.50",
                annual_apr_percent="42.00",
                methodology="daily_reducing_balance",
                interest_free_max_days=45,
                effective_from="2025-04-01",
                page_number=2,
                source_quote="Interest-free credit period is up to 45 days.",
            ),
            RawExtractedRule(
                rule_id="gst_p1",
                rule_type="tax_rule",
                product_scope="Standard",
                summary="GST 18%",
                unit="percent",
                percent_value="18",
                tax_name="GST",
                effective_from="2025-04-01",
                page_number=1,
                source_quote="Goods and Services Tax (GST): 18% applicable on all fees.",
            ),
        ],
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

    # Verify structured CONFLICTING_CLAUSES findings across ALL three dimensions!
    dims = {(c.rule_type, c.conflict_dimension) for c in report.conflicting_clauses}
    assert ("renewal_fee", "effective_dates") in dims
    assert ("renewal_fee", "renewal_fee_amount_or_terms") in dims
    assert ("interest_rate", "interest_free_max_days") in dims

    for c in report.conflicting_clauses:
        assert c.finding_code == "CONFLICTING_CLAUSES"
        assert c.page_a == 1 and c.page_b == 2
        assert c.crop_url_a is not None and "/crop?bbox=" in c.crop_url_a
        assert c.crop_url_b is not None and "/crop?bbox=" in c.crop_url_b

    by_id = {r.raw_rule_id: r for r in report.rules}
    assert by_id["ren_page1"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT
    assert by_id["ren_page2"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT
    assert by_id["int_page1"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT
    assert by_id["int_page2"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT
    # Transparency fields present on VerifiedRuleResult
    assert by_id["gst_p1"].quote_bbox is not None
    assert by_id["gst_p1"].crop_image_url is not None
    assert by_id["gst_p1"].raw_extracted_rule_json is not None
    assert by_id["gst_p1"].compiled_rule_schema is not None
    assert by_id["gst_p1"].compiled_rule_schema["parameters_model"] == "TaxRuleParams"

    # Charge Verifier MUST strictly ABSTAIN with CONFLICTING_CLAUSES (never guess!)
    res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="conflict-test-bank__dual-clause-card__standard",
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("590.00"),
            fee_assessment_date=date(2025, 7, 1),
        ),
    )
    assert res.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert res.confidence == AssessmentConfidence.ABSTAIN
    assert "CONFLICTING_CLAUSES" in res.abstention_or_status_reason
    assert len(res.conflicting_clauses) >= 2
    assert all(c.page_a == 1 and c.page_b == 2 for c in res.conflicting_clauses)
    assert len(res.evidence_references) == 2
    assert all(e.crop_image_url is not None for e in res.evidence_references)
    assert res.raw_extracted_rule_json is not None
    assert res.compiled_rule_schema is not None


def test_charge_verifier_api_exposes_transparency_and_crops(
    test_settings: Settings, sample_contract_pdf: bytes
) -> None:
    app = create_app(settings_override=test_settings)
    with TestClient(app) as tc:
        up = tc.post(
            "/api/registry/upload",
            files={"file": ("mitc_trans.pdf", sample_contract_pdf, "application/pdf")},
            data={
                "issuer": "Transparency Bank",
                "product_name": "Audit Card",
                "document_kind": "mitc",
            },
        )
        doc_id = up.json()["document"]["document_id"]
        reg = app.state.registry
        doc = reg.get_document(doc_id)
        pages = reg.get_pages(doc_id)
        doc = doc.model_copy(update={"effective_from": date(2025, 4, 1)})
        reg.save_document(doc, pages)

        env = ExtractionEnvelope(
            effective_from="2025-04-01",
            extracted_rules=[
                RawExtractedRule(
                    rule_id="tr_joining",
                    rule_type="joining_fee",
                    product_scope="Audit Card",
                    summary="Joining fee Rs. 500 + GST",
                    unit="INR",
                    amount_inr="500.00",
                    gst_applicable=True,
                    page_number=1,
                    source_quote="Joining Fee: Rs. 500 plus applicable GST.",
                ),
                RawExtractedRule(
                    rule_id="tr_gst",
                    rule_type="tax_rule",
                    product_scope="Audit Card",
                    summary="GST 18%",
                    unit="percent",
                    percent_value="18.00",
                    tax_name="GST",
                    page_number=1,
                    source_quote="Goods and Services Tax (GST): 18% applicable on all fees and charges.",
                ),
            ],
        )
        compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

        vres = tc.post(
            "/api/charge-verifier/verify",
            json={
                "product_id": "transparency-bank__audit-card",
                "charge_type": "joining_fee",
                "reported_amount_inr": "700.00",
                "tax_included": True,
                "fee_assessment_date": "2025-06-15",
            },
        )
        assert vres.status_code == 200
        body = vres.json()
        assert body["finding_status"] == "potential_discrepancy"
        assert body["monetary_difference_inr"] == "110.00"
        assert body["raw_extracted_rule_json"]["rule_id"] == "tr_joining"
        assert body["compiled_rule_schema"]["parameters_model"] == "JoiningFeeParams"
        assert len(body["calculation_steps"]) >= 3
        assert len(body["evidence_references"]) >= 1
        crop_url = body["evidence_references"][0]["crop_image_url"]
        assert crop_url is not None and "/crop?bbox=" in crop_url

        # Fetch the exact crop_image_url returned by /api/charge-verifier/verify!
        img_res = tc.get(crop_url)
        assert img_res.status_code == 200
        assert img_res.headers["content-type"] == "image/png"
        assert img_res.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_explicit_bbox_cache_hit_skips_pdf_disk_read(
    test_settings: Settings, sample_contract_pdf: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prove explicit-bbox cache hit returns immediately without calling _read_registered_pdf_bytes()."""
    from backend.acquisition import cropper

    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)
    doc, _ = acq.ingest_pdf_bytes(
        sample_contract_pdf,
        issuer="Cache Fastpath Bank",
        product_name="Speed Card",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )

    loc, _ = locate_document_evidence(
        doc, test_settings, 1, quote="Joining Fee: Rs. 500 plus applicable GST."
    )
    assert loc.found and loc.bbox is not None

    # First render populates cache on disk
    first_path, _ = render_evidence_crop_png(
        doc, test_settings, 1, explicit_bbox=loc.bbox
    )
    assert first_path.is_file()

    # Second render with explicit_bbox MUST NOT invoke _read_registered_pdf_bytes()
    def _fail_if_called(*args: object, **kwargs: object) -> bytes:
        raise AssertionError("_read_registered_pdf_bytes() was called on an explicit-bbox cache hit!")

    monkeypatch.setattr(cropper, "_read_registered_pdf_bytes", _fail_if_called)
    second_path, second_loc = render_evidence_crop_png(
        doc, test_settings, 1, explicit_bbox=loc.bbox
    )
    assert second_path == first_path
    assert second_loc.found is True
    assert second_loc.bbox == loc.bbox


def test_approximate_match_sets_flag_and_widens_horizontal_crop(
    test_settings: Settings,
) -> None:
    """Prove pymupdf_start_phrase / pymupdf_word_prefix sets is_approximate_match=True and widens crop."""
    pdf = make_pdf_bytes(
        [
            "SECTION 1 — LATE PAYMENT FEE TABLE\n"
            "Rs. 5001 to Rs. 10000 balance slab attracts Rs. 850 plus GST.\n"
        ],
        title="Approx Crop Test",
    )
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)
    doc, _ = acq.ingest_pdf_bytes(
        pdf,
        issuer="Approx Bank",
        product_name="Approx Card",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )

    # Exact short phrase vs noisy trailing phrase that triggers pymupdf_start_phrase / pymupdf_word_prefix
    exact_quote = "Rs. 5001 to Rs. 10000"
    approx_quote = "Rs. 5001 to Rs. 10000 nonexistent trailing mismatch token xyz"

    exact_loc, exact_url = locate_document_evidence(doc, test_settings, 1, quote=exact_quote)
    approx_loc, approx_url = locate_document_evidence(doc, test_settings, 1, quote=approx_quote)

    assert exact_loc.found is True
    assert exact_loc.is_approximate_match is False
    assert exact_url is not None and "approx=1" not in exact_url

    assert approx_loc.found is True
    assert approx_loc.match_strategy in {"pymupdf_start_phrase", "pymupdf_word_prefix"}
    assert approx_loc.is_approximate_match is True
    assert approx_url is not None and "approx=1" in approx_url

    exact_png, _ = render_evidence_crop_png(doc, test_settings, 1, quote=exact_quote)
    approx_png, _ = render_evidence_crop_png(doc, test_settings, 1, quote=approx_quote)
    exact_w, _ = _png_dimensions(exact_png.read_bytes())
    approx_w, _ = _png_dimensions(approx_png.read_bytes())
    assert approx_w > exact_w


def test_financial_direction_benefit_vs_charge_and_conflict_severity_split(
    test_settings: Settings,
) -> None:
    """Prove financial_direction ('benefit' vs 'charge'), benefit prose, and non-blocking metadata warning vs blocking conflict."""
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    page1 = (
        "Published on 20th Jul 2026\n"
        "CashBack on Online Partners: 5% capped at Rs. 1000 per month.\n"
        "Joining Fee: Rs. 500 plus applicable GST.\n"
        "Goods and Services Tax (GST): 18% applicable on all fees.\n"
    )
    page2 = (
        "Published on 25th Apr 2025\n"
        "Renewal Membership Fee: Rs. 500 per annum plus GST.\n"
        "Revised Renewal Membership Fee: Rs. 999 per annum plus GST.\n"
    )
    pdf = make_pdf_bytes([page1, page2], title="Severity Split Test")
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="Direction Bank",
        product_name="Rewards Card",
        variant="Prime",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    doc = doc.model_copy(update={"effective_from": date(2026, 7, 20)})
    reg.save_document(doc, pages)

    env = ExtractionEnvelope(
        effective_from="2026-07-20",
        extracted_rules=[
            RawExtractedRule(
                rule_id="pub_p1",
                rule_type="document_applicability",
                product_scope="Prime",
                summary="Page 1 states publication date 20th Jul 2026.",
                raw_date_text="Published on 20th Jul 2026",
                page_number=1,
                source_quote="Published on 20th Jul 2026",
            ),
            RawExtractedRule(
                rule_id="pub_p2",
                rule_type="document_applicability",
                product_scope="Prime",
                summary="Page 2 states publication date 25th Apr 2025.",
                raw_date_text="Published on 25th Apr 2025",
                page_number=2,
                source_quote="Published on 25th Apr 2025",
            ),
            RawExtractedRule(
                rule_id="cb_online",
                rule_type="cashback_limit",
                product_scope="Prime",
                summary="5% online cashback capped at Rs. 1000/month",
                unit="percent",
                category="online",
                percent_value="5.00",
                cap_inr="1000.00",
                period="monthly",
                page_number=1,
                source_quote="CashBack on Online Partners: 5% capped at Rs. 1000 per month.",
            ),
            RawExtractedRule(
                rule_id="jf_p1",
                rule_type="joining_fee",
                product_scope="Prime",
                summary="Joining fee Rs. 500 + GST",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                page_number=1,
                source_quote="Joining Fee: Rs. 500 plus applicable GST.",
            ),
            RawExtractedRule(
                rule_id="ren_a",
                rule_type="renewal_fee",
                product_scope="Prime",
                summary="Renewal fee Rs. 500 + GST",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                page_number=2,
                source_quote="Renewal Membership Fee: Rs. 500 per annum plus GST.",
            ),
            RawExtractedRule(
                rule_id="ren_b",
                rule_type="renewal_fee",
                product_scope="Prime",
                summary="Renewal fee Rs. 999 + GST",
                unit="INR",
                amount_inr="999.00",
                gst_applicable=True,
                page_number=2,
                source_quote="Revised Renewal Membership Fee: Rs. 999 per annum plus GST.",
            ),
            RawExtractedRule(
                rule_id="gst_18",
                rule_type="tax_rule",
                product_scope="Prime",
                summary="GST 18%",
                unit="percent",
                percent_value="18.00",
                tax_name="GST",
                page_number=1,
                source_quote="Goods and Services Tax (GST): 18% applicable on all fees.",
            ),
        ],
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

    meta_warnings = [
        c for c in report.conflicting_clauses if c.conflict_severity == "document_metadata_warning"
    ]
    rule_blocks = [
        c for c in report.conflicting_clauses if c.conflict_severity == "blocking_rule_conflict"
    ]
    assert len(meta_warnings) == 1 and meta_warnings[0].is_blocking is False
    assert len(rule_blocks) == 1 and rule_blocks[0].is_blocking is True

    # 1. Cashback verification: financial_direction == "benefit", NON-BLOCKING metadata warning attached,
    #    verification STILL COMPUTES discrepancy cleanly and uses benefit wording (never calls shortfall a charge!)
    cb_res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="direction-bank__rewards-card__prime",
            charge_type=ChargeType.CASHBACK_CAP_EXCLUSION,
            reported_amount_inr=Decimal("750.00"),
            tax_included=False,
            transaction_amount_inr=Decimal("25000.00"),
            transaction_category="online",
            fee_assessment_date=date(2026, 8, 1),
        ),
    )
    assert cb_res.financial_direction == "benefit"
    assert cb_res.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert cb_res.monetary_difference_inr == Decimal("-250.00")
    assert len(cb_res.conflicting_clauses) == 1
    assert cb_res.conflicting_clauses[0].conflict_severity == "document_metadata_warning"
    assert cb_res.conflicting_clauses[0].is_blocking is False
    assert "cashback" in cb_res.consumer_clarification_template.lower()
    assert "billed on" not in cb_res.consumer_clarification_template.lower()
    assert "levied in excess" not in cb_res.consumer_clarification_template.lower()
    assert cb_res.evidence_references[0].match_strategy is not None
    assert cb_res.evidence_references[0].is_approximate_match is False

    # 2. Joining fee verification: financial_direction == "charge", non-blocking metadata warning does not block
    jf_res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="direction-bank__rewards-card__prime",
            charge_type=ChargeType.JOINING_FEE,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 8, 1),
        ),
    )
    assert jf_res.financial_direction == "charge"
    assert jf_res.finding_status == FindingStatus.CONSISTENT

    # 3. Renewal fee verification: blocking_rule_conflict FORCES hard abstention (insufficient_evidence)
    ren_res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="direction-bank__rewards-card__prime",
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 8, 1),
        ),
    )
    assert ren_res.financial_direction == "charge"
    assert ren_res.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert ren_res.confidence == AssessmentConfidence.ABSTAIN
    assert any(
        c.conflict_severity == "blocking_rule_conflict" and c.is_blocking is True
        for c in ren_res.conflicting_clauses
    )


def test_scoped_conflict_detection_subtypes_variants_and_revisions(
    test_settings: Settings,
) -> None:
    """Prove scoped conflict detection in compiler_v1.1:
    - forex_markup vs dcc_markup do NOT conflict;
    - distinct card variants (Emeralde Private Metal vs Emeralde vs Coral vs MakeMyTrip) do NOT conflict;
    - cleanly partitioned 'Current Charges' vs w.e.f. 2026-01-15 revision do NOT conflict (and pre-D abstains);
    - contradictory same (rule_type, fee_subtype, normalized_card_variant) overlapping rules DO raise blocking_rule_conflict.
    """
    from backend.compiler.interpreter import evaluate_rule
    from backend.schemas.common import VerificationStatus
    from backend.schemas.rules import RuleType
    from backend.schemas.verification import EvaluationRequest, EvaluationStatus

    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    page1 = (
        "Foreign currency transactions**\n"
        "Mark-up of 3.50%.\n"
        "Exception:\n"
        "1. Mark-up of 2% will be levied for Emeralde Private Metal Credit Card, Emeralde Private Credit Card and Emeralde Credit Card (w.e.f. Nov 15, 2024)\n"
        "2. No Forex Mark-up will be levied on the MakeMyTrip ICICI Bank Credit Card (w.e.f. Nov 10, 2026)\n"
        "Dynamic Currency Conversion Fee\n"
        "Current Charges | Charges w.e.f. Jan 15, 2026\n"
        "1% Dynamic Currency Conversion fee will be applied on all transactions conducted in Indian currency.\n"
        "3.5% Dynamic Currency Conversion fee will be applied on all transactions conducted in Indian currency w.e.f. Jan 15, 2026.\n"
        "1. 2% Dynamic Currency Conversion fee will be levied for ICICI Bank Emeralde Credit Card.\n"
        "Goods and Services Tax (GST): 18% applicable on all fees.\n"
    )
    pdf = make_pdf_bytes([page1], title="Scoped Multi-Variant MITC")
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="ICICI Bank",
        product_name="ICICI Credit Cards (Master MITC)",
        variant="Master Schedule",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )

    env = ExtractionEnvelope(
        effective_from=None,
        extracted_rules=[
            # Emeralde forex_markup (2%, w.e.f. 2024-11-15)
            RawExtractedRule(
                rule_id="fx_emeralde",
                rule_type="foreign_transaction_fee",
                product_scope="ICICI Bank Emeralde Credit Card",
                summary="2% forex markup for Emeralde w.e.f. Nov 15, 2024",
                unit="percent",
                percent_value="2",
                gst_applicable=True,
                effective_from="2024-11-15",
                raw_date_text="w.e.f. Nov 15, 2024",
                page_number=1,
                source_quote="1. Mark-up of 2% will be levied for Emeralde Private Metal Credit Card, Emeralde Private Credit Card and Emeralde Credit Card (w.e.f. Nov 15, 2024)",
            ),
            # Emeralde dcc_markup (2%, w.e.f. 2026-01-15) — distinct subtype from fx_emeralde!
            RawExtractedRule(
                rule_id="dcc_emeralde",
                rule_type="foreign_transaction_fee",
                product_scope="ICICI Bank Emeralde Credit Card",
                summary="2% Dynamic Currency Conversion fee for Emeralde w.e.f. Jan 15, 2026",
                unit="percent",
                percent_value="2",
                dcc_markup_percent="2",
                gst_applicable=True,
                effective_from="2026-01-15",
                raw_date_text="Charges w.e.f. Jan 15, 2026",
                page_number=1,
                source_quote="1. 2% Dynamic Currency Conversion fee will be levied for ICICI Bank Emeralde Credit Card.",
            ),
            # Distinct variant: Emeralde Private Metal forex_markup (2%)
            RawExtractedRule(
                rule_id="fx_emeralde_metal",
                rule_type="foreign_transaction_fee",
                product_scope="Emeralde Private Metal Credit Card",
                summary="2% forex markup for Emeralde Private Metal w.e.f. Nov 15, 2024",
                unit="percent",
                percent_value="2",
                gst_applicable=True,
                effective_from="2024-11-15",
                raw_date_text="w.e.f. Nov 15, 2024",
                page_number=1,
                source_quote="1. Mark-up of 2% will be levied for Emeralde Private Metal Credit Card, Emeralde Private Credit Card and Emeralde Credit Card (w.e.f. Nov 15, 2024)",
            ),
            # Distinct variant: MakeMyTrip forex_markup (0%, w.e.f. 2026-11-10)
            RawExtractedRule(
                rule_id="fx_mmt",
                rule_type="foreign_transaction_fee",
                product_scope="MakeMyTrip ICICI Bank Credit Card",
                summary="0% forex markup for MakeMyTrip w.e.f. Nov 10, 2026",
                unit="percent",
                percent_value="0",
                gst_applicable=True,
                effective_from="2026-11-10",
                raw_date_text="w.e.f. Nov 10, 2026",
                page_number=1,
                source_quote="2. No Forex Mark-up will be levied on the MakeMyTrip ICICI Bank Credit Card (w.e.f. Nov 10, 2026)",
            ),
            # Cleanly partitioned Coral DCC: undated 'Current Charges' (1%) vs w.e.f. 2026-01-15 (3.5%)
            RawExtractedRule(
                rule_id="dcc_coral_current",
                rule_type="foreign_transaction_fee",
                product_scope="ICICI Bank Coral Credit Card",
                summary="Current Charges 1% Dynamic Currency Conversion fee for Coral",
                unit="percent",
                percent_value="3.50",
                dcc_markup_percent="1",
                gst_applicable=True,
                effective_from=None,
                raw_date_text="Current Charges",
                page_number=1,
                source_quote="1% Dynamic Currency Conversion fee will be applied on all transactions conducted in Indian currency.",
            ),
            RawExtractedRule(
                rule_id="dcc_coral_rev",
                rule_type="foreign_transaction_fee",
                product_scope="ICICI Bank Coral Credit Card",
                summary="Revised 3.5% Dynamic Currency Conversion fee for Coral w.e.f. Jan 15, 2026",
                unit="percent",
                percent_value="3.50",
                dcc_markup_percent="3.5",
                gst_applicable=True,
                effective_from="2026-01-15",
                raw_date_text="Charges w.e.f. Jan 15, 2026",
                page_number=1,
                source_quote="3.5% Dynamic Currency Conversion fee will be applied on all transactions conducted in Indian currency w.e.f. Jan 15, 2026.",
            ),
        ],
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

    # Zero blocking conflicts across distinct subtypes, variants, and pre/post revision partition!
    assert [c for c in report.conflicting_clauses if c.is_blocking] == []
    by_id = {r.raw_rule_id: r for r in report.rules}
    assert by_id["fx_emeralde"].verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
    assert by_id["fx_emeralde"].rule is not None and by_id["fx_emeralde"].rule.fee_subtype == "forex_markup"
    assert by_id["dcc_emeralde"].verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
    assert by_id["dcc_emeralde"].rule is not None and by_id["dcc_emeralde"].rule.fee_subtype == "dcc_markup"
    assert by_id["dcc_coral_rev"].verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
    # Pre-revision undated 'Current Charges' stays UNVERIFIED so pre-2026-01-15 strictly abstains!
    assert by_id["dcc_coral_current"].verification_status == VerificationStatus.UNVERIFIED

    # Interpreter selects forex_markup for Emeralde (2%)
    fx_res = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            as_of_date=date(2026, 2, 15),
            context={
                "foreign_tx_inr": "83425.75",
                "variant": "ICICI Bank Emeralde Credit Card",
                "is_dcc_transaction": False,
            },
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert fx_res.status == EvaluationStatus.COMPUTED
    assert fx_res.rule_id == "fx_emeralde"
    assert fx_res.total_amount_inr == Decimal("1968.85")

    # Interpreter selects dcc_markup for Coral post-Jan-15-2026 (3.5%)
    coral_post = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            as_of_date=date(2026, 4, 20),
            context={
                "foreign_tx_inr": "31250.00",
                "variant": "ICICI Bank Coral Credit Card",
                "is_dcc_transaction": True,
            },
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert coral_post.status == EvaluationStatus.COMPUTED
    assert coral_post.rule_id == "dcc_coral_rev"
    assert coral_post.total_amount_inr == Decimal("1290.63")

    # Coral pre-revision date (< 2026-01-15) MUST strictly abstain!
    coral_pre = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            as_of_date=date(2025, 12, 1),
            context={
                "foreign_tx_inr": "31250.00",
                "variant": "ICICI Bank Coral Credit Card",
                "is_dcc_transaction": True,
            },
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert coral_pre.status == EvaluationStatus.ABSTAIN

    # Now prove contradictory overlapping clauses on the SAME (rule_type, fee_subtype, normalized_variant)
    # DO raise blocking_rule_conflict! ("Emeralde Credit Card" == "ICICI Bank Emeralde Credit Card")
    conflict_env = ExtractionEnvelope(
        effective_from=None,
        extracted_rules=[
            RawExtractedRule(
                rule_id="fx_em_a",
                rule_type="foreign_transaction_fee",
                product_scope="Emeralde Credit Card",
                summary="2% forex markup",
                unit="percent",
                percent_value="2",
                gst_applicable=True,
                effective_from="2024-11-15",
                page_number=1,
                source_quote="1. Mark-up of 2% will be levied for Emeralde Private Metal Credit Card, Emeralde Private Credit Card and Emeralde Credit Card (w.e.f. Nov 15, 2024)",
            ),
            RawExtractedRule(
                rule_id="fx_em_b",
                rule_type="foreign_transaction_fee",
                product_scope="ICICI Bank Emeralde Credit Card",
                summary="3.50% contradictory forex markup",
                unit="percent",
                percent_value="3.50",
                gst_applicable=True,
                effective_from="2024-11-15",
                page_number=1,
                source_quote="Mark-up of 3.50%.",
            ),
        ],
    )
    conflict_report = compile_from_envelope(
        conflict_env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg
    )
    blocking = [c for c in conflict_report.conflicting_clauses if c.is_blocking]
    assert len(blocking) == 1
    assert blocking[0].conflict_severity == "blocking_rule_conflict"
    assert blocking[0].rule_type == "foreign_transaction_fee"


def test_effective_date_source_provenance_and_historical_abstention(
    test_settings: Settings,
) -> None:
    """Prove effective_date_source records explicit_clause, table_footer (incl. real HDFC P10
    'w.e.f 1st August'24' pattern), document_header, and None (preserving ho_06 historical abstention).
    """
    from backend.compiler.interpreter import evaluate_rule
    from backend.schemas.common import VerificationStatus
    from backend.schemas.rules import RuleType
    from backend.schemas.verification import EvaluationRequest, EvaluationStatus

    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    # 1. HDFC P10 real section structure: earlier unrelated section w.e.f. 1st July 2025,
    #    followed by section v. Finance charges table + footer "(new changes w.e.f 1st August'24)"
    #    (ASCII apostrophe for PyMuPDF Type1 helv test PDF; Unicode \u2019 also tested directly below)
    hdfc_p10_like = (
        "Updated on 21th December'26\n"
        "Version 4.25 Dated - December 2026\n"
        "w. Wallet Loading (excl PayZapp) - W.e.f. 1st July 2025, 1% fee will be levied on Wallet loading.\n"
        "iv. Interest free (grace Period): The interest free credit period could range from 20 to 50 days.\n"
        "v. Finance charges for both revolving credit and cash advances:\n"
        "Variant Charges (excluding GST) Monthly Annually\n"
        "Infinia, Infinia (Metal Edition) 1.99% 23.88%\n"
        "All other variants 3.75% 45.0%\n"
        "(new changes w.e.f 1st August'24)\n"
        "Finance charge calculated by average Daily Balance Method.\n"
        "vi. Overdue interest charges: Late Payment Charges apply.\n"
    )
    # 2. ICICI P10 real structure: undated base 3.50%, numbered variant exceptions with future dates,
    #    and separate DCC section — base clause MUST NOT inherit variant or DCC dates (ho_06 invariant!)
    icici_p10_like = (
        "Foreign currency transactions**\n"
        "Mark-up of 3.50%. A refund initiated by the customer will also attract a 3.5% Mark-up fee.\n"
        "Exception:\n"
        "1. Mark-up of 2% will be levied for Emeralde Credit Card (w.e.f. Nov 15, 2024)\n"
        "2. No Forex Mark-up will be levied on the MakeMyTrip ICICI Bank Credit Card (w.e.f. Nov 10, 2026)\n"
        "Dynamic Currency Conversion Fee\n"
        "Current Charges | Charges w.e.f. Jan 15, 2026\n"
        "3.5% Dynamic Currency Conversion fee will be applied on all transactions.\n"
    )
    pdf = make_pdf_bytes([hdfc_p10_like, icici_p10_like], title="Date Provenance Verification")
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="HDFC Bank",
        product_name="Provenance Test Card",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )

    env = ExtractionEnvelope(
        effective_from=None,
        extracted_rules=[
            # Table footer inheritance (HDFC P10: must inherit 2024-08-01, NOT 2025-07-01 or Dec 2026!)
            RawExtractedRule(
                rule_id="int_infinia_footer",
                rule_type="interest_rate",
                product_scope="Infinia",
                summary="Infinia finance charges 1.99%/mo (23.88% APR) average daily balance",
                unit="percent_per_month",
                percent_value="1.99",
                annual_apr_percent="23.88",
                methodology="average_daily_balance",
                effective_from=None,
                raw_date_text=None,
                page_number=1,
                source_quote="Infinia, Infinia (Metal Edition) 1.99% 23.88%",
            ),
            # Explicit clause date
            RawExtractedRule(
                rule_id="fx_mmt_explicit",
                rule_type="foreign_transaction_fee",
                product_scope="MakeMyTrip ICICI Bank Credit Card",
                summary="0% forex markup w.e.f. Nov 10, 2026",
                unit="percent",
                percent_value="0",
                effective_from="2026-11-10",
                raw_date_text="w.e.f. Nov 10, 2026",
                page_number=2,
                source_quote="2. No Forex Mark-up will be levied on the MakeMyTrip ICICI Bank Credit Card (w.e.f. Nov 10, 2026)",
            ),
            # Undated base 3.50% clause — MUST NOT inherit 2024-11-15, 2026-11-10, or 2026-01-15!
            RawExtractedRule(
                rule_id="fx_base_undated",
                rule_type="foreign_transaction_fee",
                product_scope="MakeMyTrip ICICI Bank Credit Card",
                summary="Base 3.50% forex markup without effective date",
                unit="percent",
                percent_value="3.50",
                effective_from=None,
                raw_date_text=None,
                page_number=2,
                source_quote="Mark-up of 3.50%. A refund initiated by the customer will also attract a 3.5% Mark-up fee.",
            ),
        ],
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)
    by_id = {r.raw_rule_id: r for r in report.rules}

    # Table-footer inheritance verified (including curly-quote real HDFC P10 pattern)
    from backend.compiler.dsl import extract_verified_table_footer_date

    unicode_footer = extract_verified_table_footer_date(
        hdfc_p10_like.replace("'", "\u2019"),
        "Infinia, Infinia (Metal Edition) 1.99% 23.88%",
        rule_type=RuleType.INTEREST_RATE,
    )
    assert unicode_footer is not None
    assert unicode_footer[0] == date(2024, 8, 1)
    assert unicode_footer[2] == "table_footer"

    infinia_vr = by_id["int_infinia_footer"]
    assert infinia_vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
    assert infinia_vr.rule is not None
    assert infinia_vr.rule.effective_dates.effective_from == date(2024, 8, 1)
    assert infinia_vr.rule.effective_dates.effective_date_source == "table_footer"

    # Compute post-Aug-2024 exact finance charge, abstain pre-Aug-2024
    ok_int = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.INTEREST_RATE,
            as_of_date=date(2025, 11, 15),
            context={"revolved_balance_inr": "50000.00", "days": "20"},
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert ok_int.status == EvaluationStatus.COMPUTED
    assert ok_int.total_amount_inr == Decimal("772.02")

    pre_int = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.INTEREST_RATE,
            as_of_date=date(2024, 3, 15),
            context={"revolved_balance_inr": "50000.00", "days": "20"},
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert pre_int.status == EvaluationStatus.ABSTAIN

    # Explicit clause provenance verified
    mmt_vr = by_id["fx_mmt_explicit"]
    assert mmt_vr.rule is not None
    assert mmt_vr.rule.effective_dates.effective_from == date(2026, 11, 10)
    assert mmt_vr.rule.effective_dates.effective_date_source == "explicit_clause"

    # Undated base clause MUST remain effective_from=None, effective_date_source=None (ho_06 invariant!)
    base_vr = by_id["fx_base_undated"]
    assert base_vr.rule is not None
    assert base_vr.rule.effective_dates.effective_from is None
    assert base_vr.rule.effective_dates.effective_date_source is None
    assert base_vr.verification_status == VerificationStatus.UNVERIFIED

    # Querying MakeMyTrip on 2026-05-15 (pre-Nov-2026) MUST strictly abstain!
    ho06_check = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            as_of_date=date(2026, 5, 15),
            context={"foreign_tx_inr": "50000.00"},
            gst_rate_percent=Decimal("18"),
        ),
    )
    assert ho06_check.status == EvaluationStatus.ABSTAIN

    # 3. Document-header inheritance verified when registered document has explicit effective_from
    doc_hdr = doc.model_copy(update={"effective_from": date(2025, 4, 1)})
    reg.save_document(doc_hdr, pages)
    hdr_env = ExtractionEnvelope(
        effective_from="2025-04-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="fx_doc_header",
                rule_type="foreign_transaction_fee",
                product_scope="Provenance Test Card",
                summary="3.50% forex markup inherited from verified document header",
                unit="percent",
                percent_value="3.50",
                effective_from=None,
                page_number=2,
                source_quote="Mark-up of 3.50%. A refund initiated by the customer will also attract a 3.5% Mark-up fee.",
            )
        ],
    )
    hdr_report = compile_from_envelope(
        hdr_env, doc_hdr, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg
    )
    hdr_rule = hdr_report.rules[0].rule
    assert hdr_rule is not None
    assert hdr_rule.effective_dates.effective_from == date(2025, 4, 1)
    assert hdr_rule.effective_dates.effective_date_source == "document_header"


def test_fast_deterministic_audit_default_skips_carbon_and_documents_tradeoff(
    test_settings: Settings,
) -> None:
    """Prove include_carbon_synthesis defaults to False ('Fast Deterministic Audit'),
    completes deterministically without calling Carbon, and documents the ~12-14s trade-off.
    """
    from backend.compiler.charge_verifier import get_charge_type_schema
    from backend.tests.fixtures_helper import (
        TEST_PRODUCT_ID,
        seed_unit_test_v1_v2_contracts,
    )

    class _FailIfCarbonCalled:
        def synthesize(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError(
                "GeminiCarbonSynthesizer.synthesize() must NOT be called when include_carbon_synthesis=False!"
            )

    reg = ContractRegistry(test_settings.registry_db_path)
    seed_unit_test_v1_v2_contracts(reg, test_settings)

    req = ChargeVerificationRequest(
        product_id=TEST_PRODUCT_ID,
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        reported_amount_inr=Decimal("1003.00"),
        tax_included=True,
        outstanding_balance_inr=Decimal("8000.00"),
        payment_due_date=date(2025, 6, 5),
        fee_assessment_date=date(2025, 6, 15),
    )
    assert req.include_carbon_synthesis is False

    res = verify_charge(
        reg,
        req,
        settings=test_settings,
        carbon_synthesizer=_FailIfCarbonCalled(),  # type: ignore[arg-type]
    )
    assert res.finding_status == FindingStatus.CONSISTENT
    assert res.expected_total_charge_inr == Decimal("1003.00")
    assert res.carbon_synthesis is None
    assert res.carbon_synthesis_error is None

    schema = get_charge_type_schema(ChargeType.LATE_PAYMENT_FEE)
    assert "Fast Deterministic Audit" in schema.synthesis_mode_notice
    assert "Full Carbon Synthesis" in schema.synthesis_mode_notice
    assert "12-14s" in schema.synthesis_mode_notice
