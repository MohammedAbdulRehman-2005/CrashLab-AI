"""Tests for Evidence Verifier: grounding, tables, conflicts, dates, units, injection."""

from __future__ import annotations

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.pipeline import compile_from_envelope
from backend.config import Settings
from backend.schemas.common import (
    AcquisitionMethod,
    ProvenanceKind,
    RuleOrigin,
    SemanticVerificationStatus,
    TableMatchStatus,
    TextualMatchStatus,
    VerificationStatus,
)
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import (
    ExtractionEnvelope,
    RawExtractedRule,
    RawSlabPayload,
    RawTableRefPayload,
)
from backend.tests.conftest import make_pdf_bytes


def test_verifier_catches_hallucinations_cross_row_mixup_bad_units_conflicts_and_missing_dates(
    test_settings: Settings, sample_contract_pdf: bytes
) -> None:
    registry = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, registry)
    doc, pages = acq.ingest_pdf_bytes(
        sample_contract_pdf,
        issuer="Sample Test Bank",
        product_name="Sample Test Card",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
    )

    envelope = ExtractionEnvelope(
        # Intentionally leave effective_from unset to test missing-date handling
        effective_from=None,
        extracted_rules=[
            # 1. Valid quote, missing date -> UNVERIFIED (and semantic != textual)
            RawExtractedRule(
                rule_id="r_valid_undated",
                rule_type="joining_fee",
                product_scope="Sample Test Card",
                summary="Joining fee Rs. 500",
                unit="INR",
                amount_inr="500",
                page_number=1,
                source_quote="Joining Fee: Rs. 500 plus applicable GST.",
            ),
            # 2. Fabricated quote -> REJECTED
            RawExtractedRule(
                rule_id="r_fake_quote",
                rule_type="renewal_fee",
                product_scope="Sample Test Card",
                summary="Renewal fee Rs. 9999",
                unit="INR",
                amount_inr="9999",
                page_number=1,
                source_quote="Renewal Fee is Rs. 9999 forever guaranteed.",
            ),
            # 3. Wrong page reference -> REJECTED (DOCUMENT_MISMATCH)
            RawExtractedRule(
                rule_id="r_wrong_page",
                rule_type="minimum_amount_due",
                product_scope="Sample Test Card",
                summary="MAD 5% or Rs. 200",
                unit="percent",
                percent_value="5",
                min_fee_inr="200",
                page_number=1,  # Actually on page 2!
                source_quote="Minimum Amount Due (MAD): 5% of total retail balance or Rs. 200 whichever is higher.",
            ),
            # 4. Cross-row table mixup (Rs. 501 to Rs. 5000 paired with 1300 instead of 500!) -> REJECTED
            RawExtractedRule(
                rule_id="r_table_mixup",
                rule_type="late_fee_slab",
                product_scope="Sample Test Card",
                summary="Corrupted slab fee",
                unit="INR",
                slabs=[RawSlabPayload(min_amount_inr="501", max_amount_inr="5000", fee_amount_inr="1300")],
                page_number=1,
                source_quote="Rs. 501 to Rs. 5000",
                table_ref=RawTableRefPayload(
                    row_key_text="Rs. 501 to Rs. 5000",
                    expected_cell_values=["Rs. 501 to Rs. 5000", "1300"],
                ),
            ),
            # 5. Incompatible unit (days for forex markup) -> REJECTED
            RawExtractedRule(
                rule_id="r_bad_unit",
                rule_type="foreign_transaction_fee",
                product_scope="Sample Test Card",
                summary="Forex 3.50 days",
                unit="days",
                percent_value="3.50",
                page_number=1,
                source_quote="Foreign Currency Markup Fee: 3.50% of transaction value plus GST.",
            ),
            # 6. Overlapping slabs -> REJECTED
            RawExtractedRule(
                rule_id="r_overlap_slabs",
                rule_type="late_fee_slab",
                product_scope="Sample Test Card",
                summary="Overlapping boundaries",
                unit="INR",
                slabs=[
                    RawSlabPayload(min_amount_inr="0", max_amount_inr="500", fee_amount_inr="100"),
                    RawSlabPayload(min_amount_inr="500", max_amount_inr="1000", fee_amount_inr="200"),
                ],
                page_number=1,
                source_quote="Rs. 0 to Rs. 500",
            ),
            # 7. Conflicting renewal fee clauses with same undated window -> FLAGGED_CONFLICT
            RawExtractedRule(
                rule_id="r_conflict_a",
                rule_type="cash_advance_charge",
                product_scope="Sample Test Card",
                summary="Cash advance 2.5%",
                unit="percent",
                percent_value="2.5",
                page_number=1,
                source_quote="Cash Advance Fee: 2.50% of amount withdrawn or Rs. 500 whichever is higher.",
                effective_from="2025-04-01",
            ),
            RawExtractedRule(
                rule_id="r_conflict_b",
                rule_type="cash_advance_charge",
                product_scope="Sample Test Card",
                summary="Cash advance 3.0% conflicting",
                unit="percent",
                percent_value="3.0",
                page_number=1,
                source_quote="Cash Advance Fee: 2.50% of amount withdrawn or Rs. 500 whichever is higher.",
                effective_from="2025-04-01",
            ),
        ],
    )

    report = compile_from_envelope(envelope, doc, pages, origin=RuleOrigin.TEST_FIXTURE)
    by_id = {r.raw_rule_id: r for r in report.rules}

    assert by_id["r_valid_undated"].verification_status == VerificationStatus.UNVERIFIED
    assert by_id["r_valid_undated"].textual_match_status == TextualMatchStatus.EXACT_MATCH
    assert by_id["r_valid_undated"].semantic_status == SemanticVerificationStatus.NOT_PERFORMED
    assert any(i.code == "missing_effective_date" for i in by_id["r_valid_undated"].issues)

    assert by_id["r_fake_quote"].verification_status == VerificationStatus.REJECTED
    assert by_id["r_fake_quote"].textual_match_status == TextualMatchStatus.NOT_FOUND

    assert by_id["r_wrong_page"].verification_status == VerificationStatus.REJECTED
    assert by_id["r_wrong_page"].textual_match_status == TextualMatchStatus.DOCUMENT_MISMATCH
    assert by_id["r_wrong_page"].matched_page_number == 2

    assert by_id["r_table_mixup"].verification_status == VerificationStatus.REJECTED
    assert by_id["r_table_mixup"].table_match_status == TableMatchStatus.ROW_MISMATCH

    assert by_id["r_bad_unit"].verification_status == VerificationStatus.REJECTED
    assert any(i.code == "incompatible_unit" for i in by_id["r_bad_unit"].issues)

    assert by_id["r_overlap_slabs"].verification_status == VerificationStatus.REJECTED
    assert any("overlapping" in i.code for i in by_id["r_overlap_slabs"].issues)

    assert by_id["r_conflict_a"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT
    assert by_id["r_conflict_b"].semantic_status == SemanticVerificationStatus.FLAGGED_CONFLICT


def test_scanned_pdf_marks_text_layer_unavailable_unverified(test_settings: Settings) -> None:
    blank = make_pdf_bytes([""])
    registry = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, registry)
    doc, pages = acq.ingest_pdf_bytes(
        blank,
        issuer="Sample Bank",
        product_name="Scanned Card",
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
    )
    env = ExtractionEnvelope(
        effective_from="2025-04-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="r_scan",
                rule_type="joining_fee",
                product_scope="Scanned Card",
                summary="Joining fee Rs. 500",
                unit="INR",
                amount_inr="500",
                page_number=1,
                source_quote="Joining Fee Rs. 500",
            )
        ],
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE)
    assert report.rules[0].textual_match_status == TextualMatchStatus.TEXT_LAYER_UNAVAILABLE
    assert report.rules[0].verification_status == VerificationStatus.UNVERIFIED
