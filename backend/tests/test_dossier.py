"""Comprehensive pytest suite for Forensic Dispute Dossier PDF generation & export API."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.api import dossier as dossier_api
from backend.compiler.charge_verifier import verify_charge
from backend.compiler.pipeline import compile_from_envelope
from backend.config import Settings, get_settings
from backend.demo_seed import get_charge_verifier_presets
from backend.main import create_app
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    CalculationStep,
    CarbonSynthesisOutput,
    ChargeType,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionSummary,
    CostHorizon,
    EvidenceQuality,
    EvidenceReference,
    FinancialImpact,
    FindingStatus,
    RegulatoryCertainty,
    RegulatoryFinding,
    RegulatoryFindingStatus,
    RegulatorySeverity,
    VersionMatchStatus,
)
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule
from backend.schemas.verification import ConflictingClauseFinding
from backend.services.dossier_pdf import (
    _humanize_rationale_text,
    generate_forensic_dossier_pdf,
)
from backend.tests.conftest import make_pdf_bytes


def _build_router_app(registry: ContractRegistry, settings: Settings) -> FastAPI:
    """Minimal FastAPI app mounting the dossier router with app.state wired."""
    app = FastAPI()
    app.state.registry = registry
    app.state.settings = settings
    app.state.recent_verifications = {}
    app.include_router(dossier_api.router)
    return app


def _ensure_dossier_router(app: FastAPI) -> FastAPI:
    """Attach dossier.router onto create_app() if backend/main.py has not wired it yet."""
    if not any(
        getattr(r, "path", None) == "/api/charge-verifier/export-dossier"
        for r in app.routes
    ):
        app.include_router(dossier_api.router)
    return app


def _extract_pages_and_text(
    pdf_bytes: bytes,
) -> tuple[int, int, dict[str, str], list[str], str]:
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        page_count = len(doc)
        image_count = sum(len(p.get_images()) for p in doc)
        meta = dict(doc.metadata or {})
        page_texts = [p.get_text() for p in doc]
    return page_count, image_count, meta, page_texts, "\n".join(page_texts)


def _extract_full_text(pdf_bytes: bytes) -> tuple[int, int, dict[str, str], str]:
    page_count, image_count, meta, _, text = _extract_pages_and_text(pdf_bytes)
    return page_count, image_count, meta, text


def test_export_dossier_real_hdfc_millennia_preset0() -> None:
    """Generate a real dossier PDF from registered HDFC Millennia preset 0 with real cropped pixels."""
    settings = get_settings()
    if not settings.registry_db_path.exists():
        pytest.skip("data/registry.db not present.")
    reg = ContractRegistry(settings.registry_db_path)
    presets = get_charge_verifier_presets(reg)
    if not presets:
        pytest.skip("No registered official presets in data/registry.db.")

    preset0 = presets[0]
    verification = verify_charge(reg, preset0.request, settings=settings)
    assert verification.financial_direction == "benefit"
    assert verification.reported_charge_inr == Decimal("750.00")
    assert verification.expected_total_charge_inr == Decimal("1000.00")
    assert verification.monetary_difference_inr == Decimal("-250.00")

    app = _build_router_app(reg, settings)
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/charge-verifier/export-dossier",
            json={
                "verification": verification.model_dump(mode="json"),
                "recipient_label": "Principal Nodal Officer — HDFC Bank Credit Cards",
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    expected_cd = (
        f'attachment; filename="crashlab-forensic-dossier-{verification.verification_id}.pdf"'
    )
    assert resp.headers["content-disposition"] == expected_cd

    pdf_bytes = resp.content
    assert pdf_bytes.startswith(b"%PDF-")

    page_count, image_count, meta, page_texts, full_text = _extract_pages_and_text(pdf_bytes)
    assert 1 <= page_count <= 2
    # Real PyMuPDF cropped PNG image XObject(s) embedded in PDF
    assert image_count >= 1
    # Executive Verdict plain-English headline appears on Page 1
    assert "Potential Cashback Shortfall" in page_texts[0]
    assert "INR 250.00 Below Contract" in page_texts[0]
    assert "rep_doc_" not in page_texts[0]

    # PDF metadata checks
    assert meta.get("author") == "CrashLab AI v3"
    assert verification.verification_id in (meta.get("subject") or "")
    assert verification.verification_id in (meta.get("title") or "")

    # Exact Decimal INR amounts preserved verbatim
    assert "750.00" in full_text
    assert "1000.00" in full_text
    assert "-250.00" in full_text

    # Header, recipient, SHA-256 prefix, and legal disclaimer
    assert "CrashLab AI" in full_text
    assert "Forensic Contract Verification Dossier" in full_text
    assert verification.verification_id in full_text
    assert "Principal Nodal Officer" in full_text
    assert "not legal advice" in full_text.lower()
    assert verification.applicable_contract_version is not None
    assert verification.applicable_contract_version.document_sha256[:12] in full_text

    # Benefit wording (must NOT mislabel cashback shortfall as a billed charge)
    assert "Cashback" in full_text
    assert "Benefit" in full_text
    assert "Credited Cashback / Benefit" in full_text
    assert "Expected Cashback / Benefit" in full_text
    assert "Billed / Reported Charge" not in full_text

    # Deterministic calculation trace & metadata conflict exhibit
    assert "benefit_comparison" in full_text
    assert "reported(750.00) - expected(1000.00)" in full_text
    if verification.conflicting_clauses:
        assert "document_metadata_warning" in full_text


def test_export_dossier_via_verification_request_on_full_app() -> None:
    """Exercise verification_request resolution through create_app() with full middleware stack."""
    settings = get_settings()
    if not settings.registry_db_path.exists():
        pytest.skip("data/registry.db not present.")
    reg = ContractRegistry(settings.registry_db_path)
    presets = get_charge_verifier_presets(reg)
    if not presets:
        pytest.skip("No registered official presets in data/registry.db.")

    preset0 = presets[0]
    app = _ensure_dossier_router(create_app(settings_override=settings))
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/charge-verifier/export-dossier",
            json={
                "verification_request": preset0.request.model_dump(mode="json"),
                "recipient_label": "Customer Support — HDFC Bank",
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["content-disposition"].startswith(
        'attachment; filename="crashlab-forensic-dossier-ver_'
    )
    assert resp.content.startswith(b"%PDF-")

    page_count, image_count, _, full_text = _extract_full_text(resp.content)
    assert page_count >= 1
    assert image_count >= 1
    assert "750.00" in full_text
    assert "1000.00" in full_text
    assert "-250.00" in full_text


def test_export_dossier_graceful_fallback_without_disk_pdf_and_rbi_carbon_redaction(
    test_settings: Settings,
) -> None:
    """When registered PDF/crop is absent on disk: valid %PDF-, 0 images, verbatim quote, RBI, Carbon & PII redaction."""
    reg = ContractRegistry(test_settings.registry_db_path)
    quote_text = "Late Payment Fee for statement balance Rs. 5001 to Rs. 10000 is Rs. 750 plus 18% GST."
    sha_hex = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"
    fake_api_key = "AIzaSyTestSecretKeyValue1234567890abcd"

    verification = ChargeVerificationResponse(
        verification_id="ver_offline_fallback_01",
        verified_at=datetime(2026, 7, 25, 14, 30, 0, tzinfo=timezone.utc),
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        financial_direction="charge",
        cost_horizon=CostHorizon.ONE_TIME,
        is_hypothetical_simulation=False,
        finding_status=FindingStatus.POTENTIAL_DISCREPANCY,
        financial_impact=FinancialImpact.LOW,
        confidence=AssessmentConfidence.HIGH,
        evidence_quality=EvidenceQuality.PARTIAL,
        applicable_contract_version=ContractVersionSummary(
            document_id="doc_missing_from_disk_99",
            report_id="rep_missing_99",
            product_id="sample-bank__classic-card",
            issuer="Sample Bank",
            product_name="Classic Credit Card",
            variant="Platinum",
            document_kind=DocumentKind.MITC,
            provenance=ProvenanceKind.USER_UPLOAD_PUBLIC,
            source_url="https://www.hdfc.bank.in/sample-mitc.pdf",
            document_sha256=sha_hex,
            effective_from=date(2025, 4, 1),
            effective_until=date(2026, 12, 31),
            is_verified_report=True,
            verified_rule_count=4,
            total_rule_count=4,
        ),
        version_match_status=VersionMatchStatus.MATCHED,
        applicable_rule_id="late_fee_slab_5001_10000",
        applicable_rule_summary="Rs. 750 + 18% GST for Rs. 5,001 to Rs. 10,000 slab",
        expected_base_charge_inr=Decimal("750.00"),
        expected_gst_inr=Decimal("135.00"),
        expected_total_charge_inr=Decimal("885.00"),
        expected_charge_compared_inr=Decimal("885.00"),
        reported_charge_inr=Decimal("1003.00"),
        tax_included_in_reported=True,
        monetary_difference_inr=Decimal("118.00"),
        calculation_steps=[
            CalculationStep(
                step="slab_lookup",
                description="Slab Lookup",
                formula="balance=8000.00 in [5001.00, 10000.00] -> base=750.00",
                value="750.00",
                rule_id="late_fee_slab_5001_10000",
                evidence_ids=["ev_missing_p1"],
            ),
            CalculationStep(
                step="gst_calculation",
                description="GST Calculation",
                formula="750.00 * 18.00% = 135.00; total = 885.00",
                value="885.00",
                rule_id="gst_18",
                evidence_ids=["ev_missing_p1"],
            ),
            CalculationStep(
                step="charge_comparison",
                description="Charge Comparison",
                formula="reported(1003.00) - expected(885.00)",
                value="118.00",
                rule_id="late_fee_slab_5001_10000",
                evidence_ids=["ev_missing_p1"],
            ),
        ],
        evidence_references=[
            EvidenceReference(
                evidence_id="ev_missing_p1",
                document_id="doc_missing_from_disk_99",
                document_sha256=sha_hex,
                page_number=2,
                source_quote=quote_text,
                source_url="https://www.hdfc.bank.in/sample-mitc.pdf",
                rule_id="late_fee_slab_5001_10000",
                quote_bbox=(50.0, 100.0, 450.0, 140.0),
                match_strategy="pymupdf_exact",
            )
        ],
        conflicting_clauses=[
            ConflictingClauseFinding(
                conflict_severity="blocking_rule_conflict",
                is_blocking=True,
                conflict_dimension="late_fee_amount",
                rule_type="late_fee_slab",
                rule_a_id="late_a",
                page_a=2,
                quote_a="Late Fee Rs. 750 for Rs. 5001-10000.",
                value_a="750.00",
                rule_b_id="late_b",
                page_b=4,
                quote_b="Late Fee Rs. 850 for Rs. 5001-10000.",
                value_b="850.00",
                summary="Contradictory late payment slab values on Page 2 vs Page 4.",
            )
        ],
        relevant_exceptions=["3-day RBI past-due cushion applies per Para 9(b)(v)."],
        abstention_or_status_reason=(
            "Reported charge (INR 1003.00) is higher than expected contractual charge "
            "(INR 885.00); difference is INR 118.00."
        ),
        regulatory_findings=[
            RegulatoryFinding(
                rbi_rule_id="RBI_CC_2022_PARA_9B_V",
                title="Three-Day Past-Due Cushion for Late Payment Charges",
                paragraph_reference="Para 9(b)(v)",
                circular_reference="RBI/2022-23/92 DoR.AUT.REC.No.27/24.01.041/2022-23",
                official_source_url="https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
                effective_date=date(2022, 7, 1),
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.HIGH,
                rationale="Payment credited within 3 days of payment due date; verify whether late fee applies.",
            )
        ],
        carbon_synthesis=CarbonSynthesisOutput(
            plain_language_assessment="The billed fee of INR 1003.00 exceeds expected INR 885.00 by INR 118.00.",
            consumer_clarification_request_text=(
                "Dear Sample Bank Support, kindly review the INR 1003.00 late fee versus INR 885.00 "
                f"in the published schedule. Ref token {fake_api_key} should be redacted."
            ),
            disclaimer="Automated evidence-grounded review, not legal advice.",
            model_id="gemini-4-carbon",
            api_version="v1",
            interaction_id="int_test_001",
        ),
        consumer_clarification_template="Fallback deterministic template should not be used when Carbon text exists.",
    )

    app = _build_router_app(reg, test_settings)
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/charge-verifier/export-dossier",
            json={
                "verification": verification.model_dump(mode="json"),
                "recipient_label": "Grievance Redressal Officer — Sample Bank",
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF-")

    page_count, image_count, _, full_text = _extract_full_text(resp.content)
    assert page_count >= 1
    # No registered PDF on disk -> 0 embedded image XObjects, clean fallback
    assert image_count == 0
    # Verbatim quote still rendered
    assert "Late Payment Fee for statement balance Rs. 5001 to Rs. 10000" in full_text
    # Charge wording (not benefit wording)
    assert "Billed / Reported Charge" in full_text
    assert "Expected Contractual Charge" in full_text
    assert "1003.00" in full_text
    assert "885.00" in full_text
    assert "118.00" in full_text
    # Blocking conflict exhibit & curated RBI clause rendered
    assert "blocking_rule_conflict" in full_text
    assert "RBI_CC_2022_PARA_9B_V" in full_text
    assert "Para 9(b)(v)" in full_text
    assert "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300" in full_text
    # Carbon clarification preferred over template, and API key strictly scrubbed!
    assert "Dear Sample Bank Support, kindly review the INR 1003.00" in full_text
    assert "Fallback deterministic template should not be used" not in full_text
    assert fake_api_key not in full_text
    assert "[REDACTED_API_KEY]" in full_text


def test_export_dossier_unknown_verification_id_returns_404(
    test_settings: Settings,
) -> None:
    app = _ensure_dossier_router(create_app(settings_override=test_settings))
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/charge-verifier/export-dossier",
            json={"verification_id": "ver_unknown_session_999"},
        )
    assert resp.status_code == 404
    assert "Verification ID not found in session cache" in resp.json()["detail"]


def test_export_dossier_cached_verification_id_and_filename_sanitization(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    app = _build_router_app(reg, test_settings)

    unsafe_id = "../ver_cache/99; evil.pdf"
    cached_resp = ChargeVerificationResponse(
        verification_id=unsafe_id,
        verified_at=datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc),
        charge_type=ChargeType.JOINING_FEE,
        financial_direction="charge",
        cost_horizon=CostHorizon.FIRST_YEAR,
        is_hypothetical_simulation=False,
        finding_status=FindingStatus.CONSISTENT,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.HIGH,
        evidence_quality=EvidenceQuality.MISSING,
        version_match_status=VersionMatchStatus.MATCHED,
        expected_base_charge_inr=Decimal("500.00"),
        expected_gst_inr=Decimal("90.00"),
        expected_total_charge_inr=Decimal("590.00"),
        expected_charge_compared_inr=Decimal("590.00"),
        reported_charge_inr=Decimal("590.00"),
        tax_included_in_reported=True,
        monetary_difference_inr=Decimal("0.00"),
        abstention_or_status_reason="Reported joining fee matches contractual total exactly.",
        consumer_clarification_template="Record of verification: consistent at INR 590.00.",
    )
    app.state.recent_verifications[unsafe_id] = cached_resp

    with TestClient(app) as tc:
        resp = tc.post(
            "/api/charge-verifier/export-dossier",
            json={"verification_id": unsafe_id},
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF-")
    cd = resp.headers["content-disposition"]
    assert cd == 'attachment; filename="crashlab-forensic-dossier-ver_cache99evilpdf.pdf"'
    assert ".." not in cd and "/" not in cd and ";" in cd


def test_dossier_embeds_conflict_clause_a_and_b_crops_from_synthetic_pdf(
    test_settings: Settings,
) -> None:
    """Verify Exhibit B embeds real Clause A and Clause B cropped PNGs from a 2-page PDF."""
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    p1 = (
        "SECTION A — SUMMARY\n"
        "Effective from: 2025-04-01\n"
        "Renewal Membership Fee: Rs. 500 per annum plus GST (effective 2025-04-01).\n"
        "Goods and Services Tax (GST): 18% applicable on all fees.\n"
    )
    p2 = (
        "SECTION B — DETAILED TERMS\n"
        "Revised Renewal Membership Fee: Rs. 999 per annum plus GST (effective 2025-06-01).\n"
    )
    pdf = make_pdf_bytes([p1, p2], title="Conflict Exhibit Dossier Fixture")
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="Dual Clause Bank",
        product_name="Conflict Card",
        variant="Classic",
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
                rule_id="ren_p1",
                rule_type="renewal_fee",
                product_scope="Classic",
                summary="Renewal fee Rs. 500 effective 2025-04-01",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                effective_from="2025-04-01",
                page_number=1,
                source_quote="Renewal Membership Fee: Rs. 500 per annum plus GST (effective 2025-04-01).",
            ),
            RawExtractedRule(
                rule_id="ren_p2",
                rule_type="renewal_fee",
                product_scope="Classic",
                summary="Renewal fee Rs. 999 effective 2025-06-01",
                unit="INR",
                amount_inr="999.00",
                gst_applicable=True,
                effective_from="2025-06-01",
                page_number=2,
                source_quote="Revised Renewal Membership Fee: Rs. 999 per annum plus GST (effective 2025-06-01).",
            ),
        ],
    )
    compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

    res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="dual-clause-bank__conflict-card__classic",
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("590.00"),
            fee_assessment_date=date(2025, 7, 1),
        ),
        settings=test_settings,
    )
    assert res.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert len(res.conflicting_clauses) >= 1

    pdf_bytes = generate_forensic_dossier_pdf(
        res,
        recipient_label="Nodal Officer — Dual Clause Bank",
        registry=reg,
        settings=test_settings,
    )
    assert pdf_bytes.startswith(b"%PDF-")
    page_count, image_count, _, full_text = _extract_full_text(pdf_bytes)
    assert page_count >= 1
    # Exhibit A + Exhibit B Clause A & Clause B real PNG crops embedded!
    assert image_count >= 2
    assert "blocking_rule_conflict" in full_text
    assert "Page 1" in full_text
    assert "Page 2" in full_text
    assert "not legal advice" in full_text.lower()


def _make_rbi_finding(
    rule_id: str,
    title: str,
    para: str,
    status: RegulatoryFindingStatus,
    rationale: str,
) -> RegulatoryFinding:
    return RegulatoryFinding(
        rbi_rule_id=rule_id,
        title=title,
        paragraph_reference=para,
        circular_reference="RBI/2022-23/92 DoR.AUT.REC.No.27/24.01.041/2022-23",
        official_source_url="https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
        effective_date=date(2022, 7, 1),
        status=status,
        severity=RegulatorySeverity.LOW,
        certainty=RegulatoryCertainty.HIGH
        if status in (RegulatoryFindingStatus.CONSISTENT, RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY)
        else RegulatoryCertainty.ABSTAIN,
        rationale=rationale,
    )


def test_executive_verdict_gemini_summary_on_page1_rbi_filtering_and_id_scrubbing() -> None:
    """Verify Step 1B upgrades:
    - Executive Verdict + Gemini Carbon plain-language summary + hierarchical inheritance note on Page 1
    - 6 non-applicable/insufficient_evidence RBI rules collapsed to 1-line footnote (only triggered cards rendered)
    - Raw rep_doc_ / doc_ internal IDs in abstention_or_status_reason replaced with human contract title on Page 1
    """
    sha_hex = "b8e7729995fc34eef3a1b2c3d4e5f60718293a4b5c6d7e8f9011223344556677"

    class _HierarchicalVerificationResponse(ChargeVerificationResponse):
        hierarchical_resolution_note: str | None = None

    triggered_rbi = [
        _make_rbi_finding(
            "RBI_CC_2022_PARA_9B_V",
            "Three-Day Past-Due Cushion for Late Payment Charges",
            "Para 9(b)(v)",
            RegulatoryFindingStatus.CONSISTENT,
            "Payment was credited 6 days after due date (outside 3-day cushion); late fee levy is consistent with Para 9(b)(v).",
        ),
        _make_rbi_finding(
            "RBI_CC_2022_PARA_10A",
            "Minimum Fourteen-Day Statement Payment Window",
            "Para 10(a)",
            RegulatoryFindingStatus.CONSISTENT,
            "Statement date 2026-07-20 to due date 2026-08-09 provides 20 calendar days (>= 14 days).",
        ),
    ]
    non_applicable_titles = [
        "Billing Cycle One-Time Modification Request",
        "Credit Information Company Prior Intimation",
        "Unsolicited Card Issuance Prohibition",
        "Card Closure Seven Working Days Turnaround",
        "Non-Capitalization of Unpaid Taxes on Revolving Interest",
        "Advance Thirty-Day Notice for Tariff Revision",
    ]
    skipped_rbi = [
        _make_rbi_finding(
            f"RBI_CC_2022_SKIP_{i}",
            title,
            f"Para 12({i})",
            RegulatoryFindingStatus.NOT_APPLICABLE
            if i % 2 == 0
            else RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
            "Not triggered for this late fee check.",
        )
        for i, title in enumerate(non_applicable_titles, start=1)
    ]

    carbon_summary = (
        "Your billed late payment fee of INR 1062.00 matches the HDFC Bank Master MITC schedule "
        "(INR 900.00 base fee for balances above INR 10000.00 plus 18% GST of INR 162.00)."
    )
    verification = _HierarchicalVerificationResponse(
        verification_id="ver_step1b_exec_01",
        verified_at=datetime(2026, 8, 16, 9, 15, 0, tzinfo=timezone.utc),
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        financial_direction="charge",
        cost_horizon=CostHorizon.ONE_TIME,
        is_hypothetical_simulation=False,
        finding_status=FindingStatus.CONSISTENT,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.HIGH,
        evidence_quality=EvidenceQuality.VERIFIED_PRIMARY,
        applicable_contract_version=ContractVersionSummary(
            document_id="doc_b8e7729995fc_34eef3",
            report_id="rep_doc_b8e7729995fc_34eef3_99aa11",
            product_id="hdfc-bank__hdfc-bank-personal-credit-cards-master-mitc",
            issuer="HDFC Bank",
            product_name="HDFC Bank Personal Credit Cards Master MITC",
            document_kind=DocumentKind.MITC,
            provenance=ProvenanceKind.LIVE_OFFICIAL_FETCH,
            source_url="https://www.hdfc.bank.in/master-mitc.pdf",
            document_sha256=sha_hex,
            effective_from=date(2025, 4, 1),
            is_verified_report=True,
            verified_rule_count=12,
            total_rule_count=12,
        ),
        version_match_status=VersionMatchStatus.MATCHED,
        applicable_rule_id="late_fee_slab_gt_10000_p13",
        applicable_rule_summary="Late Payment Charge of INR 900.00 + 18% GST for Total Amount Due above INR 10000.00.",
        expected_base_charge_inr=Decimal("900.00"),
        expected_gst_inr=Decimal("162.00"),
        expected_total_charge_inr=Decimal("1062.00"),
        expected_charge_compared_inr=Decimal("1062.00"),
        reported_charge_inr=Decimal("1062.00"),
        tax_included_in_reported=True,
        monetary_difference_inr=Decimal("0.00"),
        calculation_steps=[
            CalculationStep(
                step="slab_lookup",
                description="Late Fee Slab Lookup",
                formula="balance=10001.00 > 10000.00 -> base=900.00",
                value="900.00",
                rule_id="late_fee_slab_gt_10000_p13",
                evidence_ids=["ev_p13"],
            ),
            CalculationStep(
                step="gst_calculation",
                description="GST 18%",
                formula="900.00 * 18.00% = 162.00; total = 1062.00",
                value="1062.00",
                rule_id="tax_gst_18",
                evidence_ids=["ev_p13"],
            ),
            CalculationStep(
                step="charge_comparison",
                description="Charge Comparison",
                formula="reported(1062.00) - expected(1062.00)",
                value="0.00",
                rule_id="late_fee_slab_gt_10000_p13",
                evidence_ids=["ev_p13"],
            ),
        ],
        evidence_references=[
            EvidenceReference(
                evidence_id="ev_p13",
                document_id="doc_b8e7729995fc_34eef3",
                document_sha256=sha_hex,
                page_number=13,
                source_quote="Statement Balance Above Rs. 10,000: Late Payment Charge Rs. 900 + GST.",
                source_url="https://www.hdfc.bank.in/master-mitc.pdf",
                rule_id="late_fee_slab_gt_10000_p13",
                match_strategy="pymupdf_exact",
            )
        ],
        abstention_or_status_reason=(
            "Verified in rep_doc_hdfc_mitc_009911 (report_id=rep_doc_hdfc_mitc_009911): "
            "Reported charge (INR 1062.00) matches expected charge (INR 1062.00) from doc_b8e7729995fc_34eef3."
        ),
        regulatory_findings=[*triggered_rbi, *skipped_rbi],
        carbon_synthesis=CarbonSynthesisOutput(
            plain_language_assessment=carbon_summary,
            reasons=[
                "Statement balance of INR 10001.00 falls in the above-INR 10000.00 late fee tier (INR 900.00 base).",
                "Standard 18% GST adds INR 162.00, resulting in an exact expected total of INR 1062.00.",
            ],
            consumer_clarification_request_text=(
                "Record of verification: INR 1062.00 matches the applicable HDFC Bank Master MITC schedule."
            ),
            disclaimer="Automated evidence-grounded review, not legal advice.",
            model_id="gemini-4-carbon",
            api_version="v1",
            interaction_id="int_step1b_001",
        ),
        consumer_clarification_template="Fallback template.",
        hierarchical_resolution_note=(
            "Resolved via HDFC Bank Personal Credit Cards Master MITC (applies to HDFC Bank Millennia Credit Card)"
        ),
    )

    pdf_bytes = generate_forensic_dossier_pdf(
        verification,
        recipient_label="Customer Support — HDFC Bank",
        registry=None,
        settings=None,
    )
    assert pdf_bytes.startswith(b"%PDF-")

    page_count, image_count, _, page_texts, full_text = _extract_pages_and_text(pdf_bytes)
    assert 1 <= page_count <= 2
    assert image_count == 0

    page1_text = page_texts[0]
    # 1. Plain-English Executive Verdict + Gemini Carbon summary + Hierarchical note on PAGE 1!
    assert "Charge Matches Contract" in page1_text
    assert "INR 0.00 Difference" in page1_text
    assert "Your billed late payment fee of INR 1062.00 matches the HDFC Bank Master MITC schedule" in page1_text
    assert "Statement balance of INR 10001.00 falls in the above-INR 10000.00 late fee tier" in page1_text
    assert "Resolved via HDFC Bank Personal Credit Cards Master MITC (applies to HDFC Bank Millennia Credit Card)" in page1_text

    # 2. Raw rep_doc_ internal IDs scrubbed/replaced with human contract title on Page 1!
    assert "rep_doc_" not in page1_text
    assert "rep_doc_hdfc_mitc_009911" not in full_text
    assert "HDFC Bank — HDFC Bank Personal Credit Cards Master MITC" in page1_text

    # 3. Clean RBI Section 04: triggered checks rendered + single-line footnote; 6 non-applicable titles NOT dumped!
    assert "RBI_CC_2022_PARA_9B_V" in full_text
    assert "RBI_CC_2022_PARA_10A" in full_text
    assert "6 additional curated RBI" in full_text
    for skipped_title in non_applicable_titles:
        assert skipped_title not in full_text


def test_rbi_section_zero_triggered_six_skipped_renders_single_compact_note() -> None:
    """When all 6 RBI rules are insufficient_evidence/not_applicable, emit 1 compact note (zero empty cards)."""
    skipped_rbi = [
        _make_rbi_finding(
            f"RBI_CC_2022_NA_{i}",
            f"Non-Applicable Provision Title {i}",
            f"Para 14({i})",
            RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
            "Insufficient scenario inputs.",
        )
        for i in range(1, 7)
    ]
    verification = ChargeVerificationResponse(
        verification_id="ver_rbi_all_skipped_01",
        verified_at=datetime(2026, 8, 16, 10, 0, 0, tzinfo=timezone.utc),
        charge_type=ChargeType.JOINING_FEE,
        financial_direction="charge",
        cost_horizon=CostHorizon.FIRST_YEAR,
        is_hypothetical_simulation=False,
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.ABSTAIN,
        evidence_quality=EvidenceQuality.MISSING,
        version_match_status=VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL,
        reported_charge_inr=Decimal("590.00"),
        tax_included_in_reported=True,
        abstention_or_status_reason=(
            "No verified contract version active on 2022-01-15 in rep_doc_legacy_001 "
            "(report_id=rep_doc_legacy_001) for doc_legacy_999."
        ),
        regulatory_findings=skipped_rbi,
        consumer_clarification_template="Please share the governing schedule.",
    )

    # Direct helper check: preserves dates and INR numbers while scrubbing internal IDs
    humanized = _humanize_rationale_text(
        verification.abstention_or_status_reason, verification
    )
    assert "rep_doc_" not in humanized
    assert "doc_legacy_999" not in humanized
    assert "2022-01-15" in humanized

    pdf_bytes = generate_forensic_dossier_pdf(verification)
    assert pdf_bytes.startswith(b"%PDF-")
    page_count, _, _, page_texts, full_text = _extract_pages_and_text(pdf_bytes)
    assert page_count == 1
    assert "Cannot Verify" in page_texts[0]
    assert "rep_doc_" not in page_texts[0]
    assert "6 additional curated RBI" in full_text
    for i in range(1, 7):
        assert f"Non-Applicable Provision Title {i}" not in full_text
