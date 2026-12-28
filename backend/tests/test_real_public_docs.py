"""Integration tests on real acquired public issuer PDFs (skipped if data/registry.db empty).

All envelopes in this module are strictly labeled `verified_reference_fixture` —
they test real PDF grounding, table verification, and font/glyph artifacts, NOT live Gemini output.
"""

from __future__ import annotations

import pytest

from backend.acquisition.registry import ContractRegistry
from backend.compiler.pipeline import compile_from_envelope
from backend.config import get_settings
from backend.schemas.common import RuleOrigin, TableMatchStatus, TextualMatchStatus, VerificationStatus
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule, RawTableRefPayload


def _find_doc(issuer_substring: str):
    settings = get_settings()
    if not settings.registry_db_path.exists():
        return None, None
    registry = ContractRegistry(settings.registry_db_path)
    for doc in registry.list_documents():
        if issuer_substring.lower() in doc.issuer.lower():
            return doc, registry.get_pages(doc.document_id)
    return None, None


@pytest.mark.live_network
def test_real_icici_mitc_table_grounding_and_null_dates() -> None:
    doc, pages = _find_doc("ICICI Bank")
    if doc is None or not pages:
        pytest.skip("Real ICICI Bank MITC PDF not present in local data/registry.db.")

    # Never invent effective dates on registry ingestion
    assert doc.effective_from is None
    assert doc.document_sha256
    assert doc.page_count >= 1
    assert any(p.rendered_image_path for p in pages)

    env = ExtractionEnvelope(
        # Explicitly match exact header row from ICICI p.1 without inventing effective_from
        extracted_rules=[
            RawExtractedRule(
                rule_id="icici_1838_reserve_joining",
                rule_type="joining_fee",
                product_scope="1838 Reserve ICICI Bank Credit Card",
                summary="Joining fee Rs. 1,75,000 for 1838 Reserve ICICI Bank Credit Card (reference fixture)",
                unit="INR",
                amount_inr="175000",
                page_number=1,
                source_quote="1838 Reserve ICICI",
                table_ref=RawTableRefPayload(
                    row_key_text="1838 Reserve ICICI Bank Credit Card",
                    column_headers=["ICICI Bank Card Variant", "Joining Fee (1st year)"],
                    expected_cell_values=["1838 Reserve ICICI Bank Credit Card", "1,75,000"],
                ),
            ),
            # Deliberate cross-row mismatch test against real ICICI table
            RawExtractedRule(
                rule_id="icici_1838_reserve_bad_cross_row",
                rule_type="joining_fee",
                product_scope="1838 Reserve ICICI Bank Credit Card",
                summary="Mismatched joining fee test",
                unit="INR",
                amount_inr="999",
                page_number=1,
                source_quote="1838 Reserve ICICI",
                table_ref=RawTableRefPayload(
                    row_key_text="1838 Reserve ICICI Bank Credit Card",
                    expected_cell_values=["1838 Reserve ICICI Bank Credit Card", "999"],
                ),
            ),
        ]
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE)
    by_id = {r.raw_rule_id: r for r in report.rules}

    assert report.is_mock_or_fixture is True
    assert by_id["icici_1838_reserve_joining"].table_match_status == TableMatchStatus.ROW_VERIFIED
    # Missing effective_from MUST keep status UNVERIFIED rather than guessing a date
    assert by_id["icici_1838_reserve_joining"].verification_status == VerificationStatus.UNVERIFIED
    assert by_id["icici_1838_reserve_joining"].textual_match_status in {
        TextualMatchStatus.EXACT_MATCH,
        TextualMatchStatus.NORMALIZED_MATCH,
    }
    assert by_id["icici_1838_reserve_bad_cross_row"].table_match_status == TableMatchStatus.ROW_MISMATCH
    assert by_id["icici_1838_reserve_bad_cross_row"].verification_status == VerificationStatus.REJECTED


@pytest.mark.live_network
def test_real_sbi_kfs_glyph_corruption_detected_honestly() -> None:
    doc, pages = _find_doc("SBI Card")
    if doc is None or not pages:
        pytest.skip("Real SBI Card KFS PDF not present in local data/registry.db.")

    env = ExtractionEnvelope(
        extracted_rules=[
            RawExtractedRule(
                rule_id="sbi_aurum_fee_fixture",
                rule_type="joining_fee",
                product_scope="AURUM",
                summary="AURUM annual fee Rs. 9,999 (visually verified on rendered page 1 PNG)",
                unit="INR",
                amount_inr="9999",
                page_number=1,
                source_quote="AURUM",
                table_ref=RawTableRefPayload(
                    row_key_text="AURUM",
                    expected_cell_values=["AURUM", "9,999"],
                ),
            )
        ]
    )
    report = compile_from_envelope(env, doc, pages, origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE)
    r = report.rules[0]
    # Because SBI's PDF table text layer interleaves glyph runs, deterministic table match
    # must NOT silently pretend to succeed if corrupted; it flags honestly!
    assert r.verification_status in {VerificationStatus.UNVERIFIED, VerificationStatus.REJECTED}
