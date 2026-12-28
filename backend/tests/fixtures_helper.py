"""Pytest-only isolated unit-test fixture builder (tmp_path only, never touches data/registry.db)."""

from __future__ import annotations

from datetime import date

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.pipeline import compile_from_envelope
from backend.compiler.version_matcher import make_product_id
from backend.config import Settings
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import (
    ExtractionEnvelope,
    RawExtractedRule,
    RawSlabPayload,
    RawTableRefPayload,
)
from backend.tests.conftest import make_pdf_bytes

TEST_ISSUER = "Unit Test Bank"
TEST_PRODUCT = "Unit Test Credit Card"
TEST_VARIANT = "Standard"
TEST_PRODUCT_ID = make_product_id(TEST_ISSUER, TEST_PRODUCT, TEST_VARIANT)


def seed_unit_test_v1_v2_contracts(
    registry: ContractRegistry, settings: Settings
) -> dict[str, object]:
    """Create isolated v1 (2024-04-01..2025-03-31) and v2 (2025-04-01+) PDFs in pytest tmp_path."""
    acq = EvidenceAcquisitionService(settings, registry)

    v1_p1 = (
        "UNIT TEST FIXTURE v1\n"
        "Effective Period: 2024-04-01 to 2025-03-31\n"
        "1. Joining Fee: Rs. 500 plus GST. Reversed on Rs. 25000 spend within 60 days.\n"
        "2. Renewal Fee: Rs. 500 per annum plus GST.\n"
        "3. Annual Fee Waiver: Rs. 100000 eligible retail spend (excludes rent, wallet, fuel).\n"
        "4. Finance Charges: 3.40% per month (40.80% per annum) daily reducing balance, 50 days grace.\n"
        "5. Minimum Amount Due: 5% of retail balance or Rs. 200 floor + 100% EMI/fees/GST.\n"
        "6. Cash Advance Fee: 2.50% or Rs. 500 minimum plus GST; day-one interest.\n"
        "7. Forex Markup: 3.50% plus GST. DCC Markup: 1.00% plus GST.\n"
        "8. GST: 18% on all credit card fees and charges.\n"
    )
    v1_p2 = (
        "9. Cashback (Online): 5% capped at Rs. 1000 per month (excludes rent, wallet, fuel, government, EMI).\n"
    )
    v1_table = [
        ["Statement Balance Slab", "Late Fee (INR)", "Remarks"],
        ["Rs. 0 to Rs. 500", "0", "Nil"],
        ["Rs. 501 to Rs. 5000", "500", "Plus GST"],
        ["Rs. 5001 to Rs. 10000", "750", "Plus GST"],
        ["Above Rs. 10000", "1100", "Plus GST"],
    ]
    v1_pdf = make_pdf_bytes([v1_p1, v1_p2], table_rows=v1_table, title="Unit Test MITC v1")

    doc_v1, pages_v1 = acq.ingest_pdf_bytes(
        v1_pdf,
        issuer=TEST_ISSUER,
        product_name=TEST_PRODUCT,
        variant=TEST_VARIANT,
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    doc_v1 = doc_v1.model_copy(
        update={
            "publication_date": date(2024, 3, 1),
            "effective_from": date(2024, 4, 1),
            "effective_until": date(2025, 3, 31),
        }
    )
    registry.save_document(doc_v1, pages_v1)

    v1_env = ExtractionEnvelope(
        publication_date="2024-03-01",
        effective_from="2024-04-01",
        effective_until="2025-03-31",
        extracted_rules=[
            RawExtractedRule(
                rule_id="ut_v1_joining",
                rule_type="joining_fee",
                product_scope=TEST_VARIANT,
                summary="Joining Rs. 500 + GST; reversed at Rs. 25,000 in 60d",
                unit="INR",
                amount_inr="500.00",
                cap_inr="25000.00",
                reversal_window_days=60,
                gst_applicable=True,
                page_number=1,
                source_quote="1. Joining Fee: Rs. 500 plus GST. Reversed on Rs. 25000 spend within 60 days.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_renewal",
                rule_type="renewal_fee",
                product_scope=TEST_VARIANT,
                summary="Renewal Rs. 500 + GST",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                page_number=1,
                source_quote="2. Renewal Fee: Rs. 500 per annum plus GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_waiver",
                rule_type="annual_fee_waiver",
                product_scope=TEST_VARIANT,
                summary="Waiver at Rs. 1,00,000",
                unit="INR",
                amount_inr="100000.00",
                period="annual",
                excluded_categories=["rent", "wallet", "fuel"],
                page_number=1,
                source_quote="3. Annual Fee Waiver: Rs. 100000 eligible retail spend (excludes rent, wallet, fuel).",
            ),
            RawExtractedRule(
                rule_id="ut_v1_late",
                rule_type="late_fee_slab",
                product_scope=TEST_VARIANT,
                summary="Late fee slabs v1",
                unit="INR",
                gst_applicable=True,
                grace_days=3,
                slabs=[
                    RawSlabPayload(min_amount_inr="0", max_amount_inr="500", fee_amount_inr="0"),
                    RawSlabPayload(min_amount_inr="501", max_amount_inr="5000", fee_amount_inr="500"),
                    RawSlabPayload(min_amount_inr="5001", max_amount_inr="10000", fee_amount_inr="750"),
                    RawSlabPayload(min_amount_inr="10001", max_amount_inr=None, fee_amount_inr="1100"),
                ],
                page_number=1,
                source_quote="Rs. 5001 to Rs. 10000",
                table_ref=RawTableRefPayload(
                    row_key_text="Rs. 5001 to Rs. 10000",
                    column_headers=["Statement Balance Slab", "Late Fee (INR)", "Remarks"],
                    expected_cell_values=["Rs. 5001 to Rs. 10000", "750"],
                ),
            ),
            RawExtractedRule(
                rule_id="ut_v1_interest",
                rule_type="interest_rate",
                product_scope=TEST_VARIANT,
                summary="Interest 3.40% p.m. / 40.80% p.a.",
                unit="percent_per_month",
                percent_value="3.40",
                annual_apr_percent="40.80",
                methodology="daily_reducing_balance",
                interest_free_max_days=50,
                interest_from_day_one=True,
                page_number=1,
                source_quote="4. Finance Charges: 3.40% per month (40.80% per annum) daily reducing balance, 50 days grace.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_mad",
                rule_type="minimum_amount_due",
                product_scope=TEST_VARIANT,
                summary="MAD 5% or Rs. 200",
                unit="percent",
                percent_value="5.00",
                min_fee_inr="200.00",
                include_full_emi=True,
                include_full_fees_and_charges=True,
                include_full_gst=True,
                page_number=1,
                source_quote="5. Minimum Amount Due: 5% of retail balance or Rs. 200 floor + 100% EMI/fees/GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_cash",
                rule_type="cash_advance_charge",
                product_scope=TEST_VARIANT,
                summary="Cash advance 2.5% min Rs. 500",
                unit="percent",
                percent_value="2.50",
                min_fee_inr="500.00",
                gst_applicable=True,
                interest_from_day_one=True,
                page_number=1,
                source_quote="6. Cash Advance Fee: 2.50% or Rs. 500 minimum plus GST; day-one interest.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_forex",
                rule_type="foreign_transaction_fee",
                product_scope=TEST_VARIANT,
                summary="Forex 3.50%, DCC 1.00%",
                unit="percent",
                percent_value="3.50",
                dcc_markup_percent="1.00",
                gst_applicable=True,
                page_number=1,
                source_quote="7. Forex Markup: 3.50% plus GST. DCC Markup: 1.00% plus GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v1_cashback",
                rule_type="cashback_limit",
                product_scope=TEST_VARIANT,
                summary="Online cashback 5% cap Rs. 1,000",
                unit="percent",
                category="online",
                percent_value="5.00",
                cap_inr="1000.00",
                period="monthly",
                excluded_categories=["rent", "wallet", "fuel", "government", "emi"],
                page_number=2,
                source_quote="9. Cashback (Online): 5% capped at Rs. 1000 per month (excludes rent, wallet, fuel, government, EMI).",
            ),
            RawExtractedRule(
                rule_id="ut_v1_gst",
                rule_type="tax_rule",
                product_scope=TEST_VARIANT,
                summary="GST 18%",
                unit="percent",
                percent_value="18.00",
                tax_name="GST",
                page_number=1,
                source_quote="8. GST: 18% on all credit card fees and charges.",
            ),
        ],
    )
    rep_v1 = compile_from_envelope(
        v1_env, doc_v1, pages_v1, origin=RuleOrigin.TEST_FIXTURE, registry=registry
    )

    v2_p1 = (
        "UNIT TEST FIXTURE v2 (REVISION)\n"
        "Effective From: 2025-04-01\n"
        "1. Joining Fee: Rs. 500 plus GST. Reversed on Rs. 25000 spend within 60 days.\n"
        "2. Revised Renewal Fee: Rs. 750 per annum plus GST.\n"
        "3. Revised Annual Fee Waiver: Rs. 150000 eligible retail spend (excludes rent, wallet, fuel, education).\n"
        "4. Revised Finance Charges: 3.60% per month (43.20% per annum) daily reducing balance, 50 days grace.\n"
        "5. Minimum Amount Due: 5% of retail balance or Rs. 200 floor + 100% EMI/fees/GST.\n"
        "6. Cash Advance Fee: 2.50% or Rs. 500 minimum plus GST; day-one interest.\n"
        "7. Forex Markup: 3.50% plus GST. Revised DCC Markup: 1.50% plus GST.\n"
        "8. GST: 18% on all credit card fees and charges.\n"
    )
    v2_p2 = (
        "9. Revised Cashback (Online): 5% capped at Rs. 750 per month (excludes rent, wallet, fuel, government, EMI).\n"
    )
    v2_table = [
        ["Statement Balance Slab", "Late Fee (INR)", "Remarks"],
        ["Rs. 0 to Rs. 500", "0", "Nil"],
        ["Rs. 501 to Rs. 5000", "500", "Plus GST"],
        ["Rs. 5001 to Rs. 10000", "850", "Plus GST"],
        ["Above Rs. 10000", "1300", "Plus GST"],
    ]
    v2_pdf = make_pdf_bytes([v2_p1, v2_p2], table_rows=v2_table, title="Unit Test Revision v2")

    doc_v2, pages_v2 = acq.ingest_pdf_bytes(
        v2_pdf,
        issuer=TEST_ISSUER,
        product_name=TEST_PRODUCT,
        variant=TEST_VARIANT,
        document_kind=DocumentKind.REVISION_NOTICE,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        supersedes_document_id=doc_v1.document_id,
        render_images=False,
    )
    doc_v2 = doc_v2.model_copy(
        update={
            "publication_date": date(2025, 2, 20),
            "effective_from": date(2025, 4, 1),
            "effective_until": None,
        }
    )
    registry.save_document(doc_v2, pages_v2)
    registry.link_supersedes(doc_v2.document_id, doc_v1.document_id, note="v2 supersedes v1")

    v2_env = ExtractionEnvelope(
        publication_date="2025-02-20",
        effective_from="2025-04-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="ut_v2_joining",
                rule_type="joining_fee",
                product_scope=TEST_VARIANT,
                summary="Joining Rs. 500 + GST; reversed at Rs. 25,000 in 60d",
                unit="INR",
                amount_inr="500.00",
                cap_inr="25000.00",
                reversal_window_days=60,
                gst_applicable=True,
                page_number=1,
                source_quote="1. Joining Fee: Rs. 500 plus GST. Reversed on Rs. 25000 spend within 60 days.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_renewal",
                rule_type="renewal_fee",
                product_scope=TEST_VARIANT,
                summary="Revised Renewal Rs. 750 + GST",
                unit="INR",
                amount_inr="750.00",
                gst_applicable=True,
                page_number=1,
                source_quote="2. Revised Renewal Fee: Rs. 750 per annum plus GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_waiver",
                rule_type="annual_fee_waiver",
                product_scope=TEST_VARIANT,
                summary="Revised Waiver at Rs. 1,50,000",
                unit="INR",
                amount_inr="150000.00",
                period="annual",
                excluded_categories=["rent", "wallet", "fuel", "education"],
                page_number=1,
                source_quote="3. Revised Annual Fee Waiver: Rs. 150000 eligible retail spend (excludes rent, wallet, fuel, education).",
            ),
            RawExtractedRule(
                rule_id="ut_v2_late",
                rule_type="late_fee_slab",
                product_scope=TEST_VARIANT,
                summary="Revised late fee slabs v2",
                unit="INR",
                gst_applicable=True,
                grace_days=3,
                slabs=[
                    RawSlabPayload(min_amount_inr="0", max_amount_inr="500", fee_amount_inr="0"),
                    RawSlabPayload(min_amount_inr="501", max_amount_inr="5000", fee_amount_inr="500"),
                    RawSlabPayload(min_amount_inr="5001", max_amount_inr="10000", fee_amount_inr="850"),
                    RawSlabPayload(min_amount_inr="10001", max_amount_inr=None, fee_amount_inr="1300"),
                ],
                page_number=1,
                source_quote="Rs. 5001 to Rs. 10000",
                table_ref=RawTableRefPayload(
                    row_key_text="Rs. 5001 to Rs. 10000",
                    column_headers=["Statement Balance Slab", "Late Fee (INR)", "Remarks"],
                    expected_cell_values=["Rs. 5001 to Rs. 10000", "850"],
                ),
            ),
            RawExtractedRule(
                rule_id="ut_v2_interest",
                rule_type="interest_rate",
                product_scope=TEST_VARIANT,
                summary="Revised interest 3.60% p.m. / 43.20% p.a.",
                unit="percent_per_month",
                percent_value="3.60",
                annual_apr_percent="43.20",
                methodology="daily_reducing_balance",
                interest_free_max_days=50,
                interest_from_day_one=True,
                page_number=1,
                source_quote="4. Revised Finance Charges: 3.60% per month (43.20% per annum) daily reducing balance, 50 days grace.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_mad",
                rule_type="minimum_amount_due",
                product_scope=TEST_VARIANT,
                summary="MAD 5% or Rs. 200",
                unit="percent",
                percent_value="5.00",
                min_fee_inr="200.00",
                include_full_emi=True,
                include_full_fees_and_charges=True,
                include_full_gst=True,
                page_number=1,
                source_quote="5. Minimum Amount Due: 5% of retail balance or Rs. 200 floor + 100% EMI/fees/GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_cash",
                rule_type="cash_advance_charge",
                product_scope=TEST_VARIANT,
                summary="Cash advance 2.5% min Rs. 500",
                unit="percent",
                percent_value="2.50",
                min_fee_inr="500.00",
                gst_applicable=True,
                interest_from_day_one=True,
                page_number=1,
                source_quote="6. Cash Advance Fee: 2.50% or Rs. 500 minimum plus GST; day-one interest.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_forex",
                rule_type="foreign_transaction_fee",
                product_scope=TEST_VARIANT,
                summary="Forex 3.50%, revised DCC 1.50%",
                unit="percent",
                percent_value="3.50",
                dcc_markup_percent="1.50",
                gst_applicable=True,
                page_number=1,
                source_quote="7. Forex Markup: 3.50% plus GST. Revised DCC Markup: 1.50% plus GST.",
            ),
            RawExtractedRule(
                rule_id="ut_v2_cashback",
                rule_type="cashback_limit",
                product_scope=TEST_VARIANT,
                summary="Revised online cashback 5% cap Rs. 750",
                unit="percent",
                category="online",
                percent_value="5.00",
                cap_inr="750.00",
                period="monthly",
                excluded_categories=["rent", "wallet", "fuel", "government", "emi"],
                page_number=2,
                source_quote="9. Revised Cashback (Online): 5% capped at Rs. 750 per month (excludes rent, wallet, fuel, government, EMI).",
            ),
            RawExtractedRule(
                rule_id="ut_v2_gst",
                rule_type="tax_rule",
                product_scope=TEST_VARIANT,
                summary="GST 18%",
                unit="percent",
                percent_value="18.00",
                tax_name="GST",
                page_number=1,
                source_quote="8. GST: 18% on all credit card fees and charges.",
            ),
        ],
    )
    rep_v2 = compile_from_envelope(
        v2_env, doc_v2, pages_v2, origin=RuleOrigin.TEST_FIXTURE, registry=registry
    )

    return {
        "product_id": TEST_PRODUCT_ID,
        "document_ids": [doc_v1.document_id, doc_v2.document_id],
        "report_ids": [rep_v1.report_id, rep_v2.report_id],
        "v1_verified_rules": rep_v1.summary_counts["verified_textual_structural"],
        "v2_verified_rules": rep_v2.summary_counts["verified_textual_structural"],
    }
