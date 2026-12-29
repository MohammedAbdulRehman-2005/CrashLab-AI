"""Comprehensive pytest suite for Safe 6-8 Digit BIN Lookup, Credit+Debit Support, and Hierarchical Contract Fallback.

Tests:
1. POST /api/cards/identify-bin strict HTTP 400 (never 422) validation, PAN rejection, zero-log leak check,
   longest-prefix matching, unknown BIN network inference, and credit/debit registry isolation.
2. Safe SQLite `card_type` column migration, POST /api/registry/upload with `card_type="debit"`,
   pure Decimal Debit Card evaluators (`debit_amc`, `atm_withdrawal_fee`, `card_replacement_fee`),
   and shared `forex_dcc_fee` (`card_types=["credit", "debit"]`).
3. 100% issuer-agnostic Hierarchical Contract Fallback (Variant T&C -> Issuer Master MITC + Tax inheritance),
   preserving strict guardrails (product mismatch, pre-effective historical date, credit/debit boundary,
   and blocking conflicts).
4. Live-DB integration verification against `data/registry.db` (HDFC Millennia ₹1,062 -> Master MITC Page 13).
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.charge_verifier import get_charge_type_schema, verify_charge
from backend.compiler.pipeline import compile_from_envelope
from backend.compiler.version_catalog import list_products, make_product_id
from backend.config import Settings
from backend.main import create_app
from backend.schemas.cards import BIN_VALIDATION_ERROR_MESSAGE
from backend.schemas.charge_verification import (
    ChargeType,
    ChargeVerificationRequest,
    FindingStatus,
    VersionMatchStatus,
)
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule, RawSlabPayload
from backend.services.bin_lookup import identify_bin, infer_network_from_iin
from backend.tests.conftest import make_pdf_bytes


# ---------------------------------------------------------------------------
# Helpers for isolated issuer-agnostic test contracts
# ---------------------------------------------------------------------------


def _seed_issuer_hierarchy(
    reg: ContractRegistry,
    settings: Settings,
    *,
    issuer: str = "Acme Bank",
) -> dict[str, str]:
    """Seed an issuer-agnostic Credit Variant T&C + Credit Master MITC + Debit Schedule."""
    acq = EvidenceAcquisitionService(settings, reg)

    # 1. Variant T&C (only cashback_limit + renewal_fee without TAX_RULE)
    variant_text = (
        "Acme Bank Aurora Credit Card Terms & Conditions (Effective from 1 January 2025)\n"
        "Cashback: 5% cashback on online retail up to Rs. 1,000 per billing cycle.\n"
        "Renewal Fee: Annual renewal fee of Rs. 1,000 plus applicable GST."
    )
    var_doc, var_pages = acq.ingest_pdf_bytes(
        make_pdf_bytes([variant_text]),
        issuer=issuer,
        product_name=f"{issuer} Aurora Credit Card",
        variant="Aurora",
        card_type="credit",
        document_kind=DocumentKind.TERMS_AND_CONDITIONS,
        acquisition_method=AcquisitionMethod.USER_UPLOAD,
        provenance=ProvenanceKind.USER_UPLOAD_PUBLIC,
        render_images=False,
    )
    var_env = ExtractionEnvelope(
        effective_from="2025-01-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="aurora_cb_1",
                rule_type="cashback_limit",
                product_scope="Aurora",
                page_number=1,
                source_quote="5% cashback on online retail up to Rs. 1,000 per billing cycle.",
                summary="5% online retail cashback capped at Rs. 1,000",
                percent_value="5",
                cap_inr="1000",
                category="online retail",
                unit="percent",
                effective_from="2025-01-01",
            ),
            RawExtractedRule(
                rule_id="aurora_ren_1",
                rule_type="renewal_fee",
                product_scope="Aurora",
                page_number=1,
                source_quote="Annual renewal fee of Rs. 1,000 plus applicable GST.",
                summary="Renewal fee Rs. 1,000 + GST",
                amount_inr="1000",
                unit="inr",
                gst_applicable=True,
                effective_from="2025-01-01",
            ),
        ],
    )
    compile_from_envelope(
        var_env,
        var_doc,
        var_pages,
        origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
        registry=reg,
    )

    # 2. Credit Master MITC (late_fee_slab + 18% GST effective 2024-08-01)
    mitc_text = (
        f"{issuer} Personal Credit Cards (Master MITC) w.e.f 1st August 2024\n"
        "Late Payment Charges (Excl. GST): "
        "Up to Rs. 100 Nil; Rs. 101 to Rs. 500 Rs. 100; Rs. 501 to Rs. 10,000 Rs. 600; "
        "Rs. 10,001 to Rs. 25,000 Rs. 900; Above Rs. 25,000 Rs. 1,300.\n"
        "Goods and Services Tax: GST @ 18% is applicable on all fees and charges."
    )
    mitc_doc, mitc_pages = acq.ingest_pdf_bytes(
        make_pdf_bytes([mitc_text]),
        issuer=issuer,
        product_name=f"{issuer} Personal Credit Cards (Master MITC)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.USER_UPLOAD,
        provenance=ProvenanceKind.USER_UPLOAD_PUBLIC,
        render_images=False,
    )
    mitc_env = ExtractionEnvelope(
        effective_from="2024-08-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="mitc_lpc_1",
                rule_type="late_fee_slab",
                product_scope="All Personal Credit Cards",
                page_number=1,
                source_quote=(
                    "Late Payment Charges (Excl. GST): "
                    "Up to Rs. 100 Nil; Rs. 101 to Rs. 500 Rs. 100; Rs. 501 to Rs. 10,000 Rs. 600; "
                    "Rs. 10,001 to Rs. 25,000 Rs. 900; Above Rs. 25,000 Rs. 1,300."
                ),
                summary="Master MITC Late Payment Charge slabs",
                unit="inr",
                gst_applicable=True,
                effective_from="2024-08-01",
                slabs=[
                    RawSlabPayload(min_amount_inr="0", max_amount_inr="100", fee_amount_inr="0"),
                    RawSlabPayload(min_amount_inr="101", max_amount_inr="500", fee_amount_inr="100"),
                    RawSlabPayload(min_amount_inr="501", max_amount_inr="10000", fee_amount_inr="600"),
                    RawSlabPayload(min_amount_inr="10001", max_amount_inr="25000", fee_amount_inr="900"),
                    RawSlabPayload(min_amount_inr="25001", max_amount_inr=None, fee_amount_inr="1300"),
                ],
            ),
            RawExtractedRule(
                rule_id="mitc_gst_1",
                rule_type="tax_rule",
                product_scope="All Personal Credit Cards",
                page_number=1,
                source_quote="GST @ 18% is applicable on all fees and charges.",
                summary="18% GST on fees and charges",
                percent_value="18",
                unit="percent",
                effective_from="2024-08-01",
            ),
        ],
    )
    compile_from_envelope(
        mitc_env,
        mitc_doc,
        mitc_pages,
        origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
        registry=reg,
    )

    # 3. Debit Card Schedule of Charges (same issuer, card_type="debit")
    debit_text = (
        f"{issuer} Debit Cards Schedule of Charges w.e.f 1st May 2025\n"
        "Annual Maintenance Charge: Rs. 500 + GST per year. Waived on annual spend >= Rs. 1,00,000 "
        "or Monthly Average Balance >= Rs. 50,000.\n"
        "ATM Cash Withdrawal Fee (Own Bank Metro): 5 free transactions per month; Rs. 23 + GST per additional transaction.\n"
        "ATM Cash Withdrawal Fee (Other Bank Metro): 3 free transactions per month; Rs. 23 + GST per additional transaction.\n"
        "Card Replacement Fee: Rs. 200 + GST per physical card re-issuance.\n"
        "International Forex Markup: 3.5% + GST on foreign currency POS transactions.\n"
        "GST @ 18% applies on all debit card fees."
    )
    deb_doc, deb_pages = acq.ingest_pdf_bytes(
        make_pdf_bytes([debit_text]),
        issuer=issuer,
        product_name=f"{issuer} Debit Cards (Schedule of Charges)",
        variant=None,
        card_type="debit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        acquisition_method=AcquisitionMethod.USER_UPLOAD,
        provenance=ProvenanceKind.USER_UPLOAD_PUBLIC,
        render_images=False,
    )
    deb_env = ExtractionEnvelope(
        effective_from="2025-05-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="deb_amc_1",
                rule_type="debit_amc",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote=(
                    "Annual Maintenance Charge: Rs. 500 + GST per year. Waived on annual spend >= Rs. 1,00,000 "
                    "or Monthly Average Balance >= Rs. 50,000."
                ),
                summary="Debit AMC Rs. 500 + GST with spend/MAB waiver",
                amount_inr="500",
                cap_inr="100000",
                waiver_mab_inr="50000",
                unit="inr",
                gst_applicable=True,
                effective_from="2025-05-01",
            ),
            RawExtractedRule(
                rule_id="deb_atm_own",
                rule_type="atm_withdrawal_fee",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote=(
                    "ATM Cash Withdrawal Fee (Own Bank Metro): 5 free transactions per month; "
                    "Rs. 23 + GST per additional transaction."
                ),
                summary="Own bank metro ATM fee Rs. 23 after 5 free tx",
                amount_inr="23",
                free_tx_limit=5,
                atm_network_scope="own_bank",
                location_tier="metro",
                unit="inr",
                gst_applicable=True,
                effective_from="2025-05-01",
            ),
            RawExtractedRule(
                rule_id="deb_atm_other",
                rule_type="atm_withdrawal_fee",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote=(
                    "ATM Cash Withdrawal Fee (Other Bank Metro): 3 free transactions per month; "
                    "Rs. 23 + GST per additional transaction."
                ),
                summary="Other bank metro ATM fee Rs. 23 after 3 free tx",
                amount_inr="23",
                free_tx_limit=3,
                atm_network_scope="other_bank",
                location_tier="metro",
                unit="inr",
                gst_applicable=True,
                effective_from="2025-05-01",
            ),
            RawExtractedRule(
                rule_id="deb_rep_1",
                rule_type="card_replacement_fee",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote="Card Replacement Fee: Rs. 200 + GST per physical card re-issuance.",
                summary="Debit replacement fee Rs. 200 + GST",
                amount_inr="200",
                unit="inr",
                gst_applicable=True,
                effective_from="2025-05-01",
            ),
            RawExtractedRule(
                rule_id="deb_fx_1",
                rule_type="foreign_transaction_fee",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote="International Forex Markup: 3.5% + GST on foreign currency POS transactions.",
                summary="Debit international forex markup 3.5% + GST",
                percent_value="3.5",
                unit="percent",
                gst_applicable=True,
                effective_from="2025-05-01",
            ),
            RawExtractedRule(
                rule_id="deb_gst_1",
                rule_type="tax_rule",
                product_scope="All Debit Cards",
                page_number=1,
                source_quote="GST @ 18% applies on all debit card fees.",
                summary="18% GST on debit card fees",
                percent_value="18",
                unit="percent",
                effective_from="2025-05-01",
            ),
        ],
    )
    compile_from_envelope(
        deb_env,
        deb_doc,
        deb_pages,
        origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
        registry=reg,
    )

    return {
        "variant_doc_id": var_doc.document_id,
        "variant_product_id": make_product_id(issuer, var_doc.product_name, var_doc.variant),
        "mitc_doc_id": mitc_doc.document_id,
        "mitc_product_id": make_product_id(issuer, mitc_doc.product_name, mitc_doc.variant),
        "debit_doc_id": deb_doc.document_id,
        "debit_product_id": make_product_id(issuer, deb_doc.product_name, deb_doc.variant),
    }


# ---------------------------------------------------------------------------
# 1. Safe 6-8 Digit BIN Lookup API & Service Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"bin": ""},
        {"bin": "43862"},  # 5 digits (<6)
        {"bin": "438628123"},  # 9 digits (>8)
        {"bin": "4111111111111111"},  # 16-digit PAN (Luhn valid)
        {"bin": "4386 2812 3456 7890"},  # Spaced 16-digit PAN
        {"bin": "4386-2812-3456-7890"},  # Hyphenated 16-digit PAN
        {"bin": "43862A"},  # Non-numeric
        {"bin": "438628!"},  # Special char
        {"bin": "abcdef"},  # Letters
        {"bin": 438628},  # Non-string
        {"bin": "438628", "extra": "forbid"},  # Extra key
        {},  # Missing bin key
    ],
)
def test_identify_bin_rejects_invalid_inputs_with_strict_http_400(
    test_settings: Settings,
    bad_payload: dict,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(test_settings)
    client = TestClient(app)

    with caplog.at_level(logging.DEBUG):
        resp = client.post("/api/cards/identify-bin", json=bad_payload)

    assert resp.status_code == 400, f"Expected strict HTTP 400 (never 422), got {resp.status_code}"
    assert resp.json()["detail"] == BIN_VALIDATION_ERROR_MESSAGE
    # Ensure full 16-digit PAN values are NEVER logged
    full_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "4111111111111111" not in full_logs
    assert "4386281234567890" not in full_logs
    assert "4386 2812 3456 7890" not in full_logs


def test_identify_bin_rejects_malformed_json_with_http_400(test_settings: Settings) -> None:
    app = create_app(test_settings)
    client = TestClient(app)
    resp = client.post(
        "/api/cards/identify-bin",
        content=b"{not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == BIN_VALIDATION_ERROR_MESSAGE


@pytest.mark.parametrize(
    ("bin_input", "expected_prefix", "expected_issuer", "expected_type", "expected_network"),
    [
        ("438628", "438628", "HDFC Bank", "credit", "Visa"),
        ("43862800", "43862800", "HDFC Bank", "credit", "Visa"),
        ("4386 28", "438628", "HDFC Bank", "credit", "Visa"),
        ("4386-28", "438628", "HDFC Bank", "credit", "Visa"),
        ("411111", "411111", "HDFC Bank", "credit", "Visa"),
        ("416021", "416021", "HDFC Bank", "debit", "Visa"),
        ("451457", "451457", "Axis Bank", "credit", "Visa"),
        ("434256", "434256", "Axis Bank", "debit", "Visa"),
        ("431581", "431581", "ICICI Bank", "credit", "Visa"),
        ("437748", "437748", "SBI Card", "credit", "Visa"),
        ("414767", "414767", "Kotak Mahindra Bank", "credit", "Visa"),
        ("437555", "437555", "IDFC FIRST Bank", "credit", "Visa"),
        ("454365", "454365", "Standard Chartered Bank India", "credit", "Visa"),
        ("437558", "437558", "AU Small Finance Bank", "credit", "Visa"),
        ("652150", "652150", "HDFC Bank", "debit", "RuPay"),
        ("817406", "817406", "State Bank of India", "debit", "RuPay"),
        ("817410", "817410", "State Bank of India", "debit", "RuPay"),
        ("817428", "817428", "State Bank of India", "debit", "RuPay"),
        ("652310", "652310", "State Bank of India", "debit", "RuPay"),
        ("607094", "607094", "State Bank of India", "debit", "RuPay"),
        ("607058", "607058", "Punjab National Bank (PNB)", "debit", "RuPay"),
        ("607065", "607065", "Canara Bank", "debit", "RuPay"),
        ("606985", "606985", "Bank of Baroda (BoB)", "debit", "RuPay"),
        ("607105", "607105", "Union Bank of India", "debit", "RuPay"),
        ("437560", "437560", "IndusInd Bank", "credit", "Visa"),
        ("607125", "607125", "Federal Bank", "debit", "RuPay"),
    ],
)
def test_identify_bin_valid_6_to_8_digits_catalog(
    test_settings: Settings,
    bin_input: str,
    expected_prefix: str,
    expected_issuer: str,
    expected_type: str,
    expected_network: str,
) -> None:
    app = create_app(test_settings)
    client = TestClient(app)
    resp = client.post("/api/cards/identify-bin", json={"bin": bin_input})
    assert resp.status_code == 200
    body = resp.json()
    assert body["bin_prefix"] == expected_prefix
    assert body["bin_known"] is True
    assert body["issuer"] == expected_issuer
    assert body["card_type"] == expected_type
    assert body["network"] == expected_network
    assert body["registry_match"] is False
    assert body["upload_prompt"]


def test_identify_bin_unknown_prefix_infers_network_and_prompts_upload(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    res_visa = identify_bin("499999", reg)
    assert res_visa.bin_known is False
    assert res_visa.network == "Visa"
    assert res_visa.registry_match is False
    assert res_visa.upload_prompt == (
        "Visa card detected \u2014 pick your bank below or upload your bank's fee schedule PDF."
    )
    assert res_visa.privacy_note == (
        "Checked using only the first 6\u20138 digits \u2014 never enter a full card number."
    )
    for jargon in ("offline Indian issuer catalog", "Contract Registry", "deterministically"):
        assert jargon.lower() not in (res_visa.upload_prompt or "").lower()
        assert jargon.lower() not in res_visa.privacy_note.lower()

    res_rupay = identify_bin("819999", reg)
    assert res_rupay.bin_known is False
    assert res_rupay.network == "RuPay"
    assert res_rupay.upload_prompt == (
        "RuPay card detected \u2014 pick your bank below or upload your bank's fee schedule PDF."
    )

    # Known SBI RuPay Debit BIN without pre-loaded SBI Debit schedule uses crisp human copy
    res_sbi = identify_bin("817406", reg)
    assert res_sbi.bin_known is True
    assert res_sbi.issuer == "State Bank of India"
    assert res_sbi.card_type == "debit"
    assert res_sbi.network == "RuPay"
    assert res_sbi.upload_prompt == (
        "State Bank of India \u00b7 RuPay Debit detected \u2014 pick your bank below or upload your bank's fee schedule PDF."
    )

    assert infer_network_from_iin("559999") == "Mastercard"
    assert infer_network_from_iin("652199") == "RuPay"
    assert infer_network_from_iin("817406") == "RuPay"
    assert infer_network_from_iin("820123") == "RuPay"
    assert infer_network_from_iin("606985") == "RuPay"
    assert infer_network_from_iin("508548") == "RuPay"
    assert infer_network_from_iin("353123") == "RuPay"
    assert infer_network_from_iin("356123") == "RuPay"
    assert infer_network_from_iin("601100") == "Discover"
    assert infer_network_from_iin("379999") == "Amex"
    assert infer_network_from_iin("369999") == "Diners"


def test_identify_bin_isolates_credit_and_debit_registry_matches(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(settings=test_settings, registry=reg)

    # Register ONLY HDFC Credit first
    acq.ingest_pdf_bytes(
        make_pdf_bytes(["HDFC Bank Millennia Credit Card MITC"]),
        issuer="HDFC Bank",
        product_name="HDFC Bank Millennia Credit Card",
        variant="Millennia",
        card_type="credit",
        document_kind=DocumentKind.TERMS_AND_CONDITIONS,
        render_images=False,
    )
    credit_hit = identify_bin("438628", reg)
    debit_miss = identify_bin("416021", reg)
    assert credit_hit.registry_match is True
    assert all(p.card_type == "credit" for p in credit_hit.matched_products)
    assert debit_miss.registry_match is False
    assert "HDFC Bank \u00b7 Visa Debit detected" in (debit_miss.upload_prompt or "")

    # Now register HDFC Debit
    acq.ingest_pdf_bytes(
        make_pdf_bytes(["HDFC Bank Debit Card Schedule of Fees and Charges"]),
        issuer="HDFC Bank",
        product_name="HDFC Bank Debit Cards (Schedule of Charges)",
        variant=None,
        card_type="debit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        render_images=False,
    )
    debit_hit = identify_bin("416021", reg)
    assert debit_hit.registry_match is True
    assert all(p.card_type == "debit" for p in debit_hit.matched_products)
    assert debit_hit.recommended_product_id is not None


# ---------------------------------------------------------------------------
# 2. Credit + Debit Schema Migration, Upload API & Pure Decimal Evaluators
# ---------------------------------------------------------------------------


def test_sqlite_card_type_migration_on_legacy_db(tmp_path: Path) -> None:
    """Opening ContractRegistry on a legacy DB lacking `card_type` safely adds it defaulting to 'credit'."""
    db_path = tmp_path / "legacy_registry.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE documents (
                document_id TEXT PRIMARY KEY,
                issuer TEXT NOT NULL,
                product_name TEXT NOT NULL,
                variant TEXT,
                document_kind TEXT NOT NULL,
                source_url TEXT,
                document_sha256 TEXT NOT NULL,
                file_path TEXT NOT NULL,
                retrieved_at TEXT NOT NULL,
                publication_date TEXT,
                effective_from TEXT,
                effective_until TEXT,
                supersedes_document_id TEXT,
                record_json TEXT NOT NULL
            )
            """
        )
        conn.commit()

    ContractRegistry(db_path)
    with sqlite3.connect(db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
    assert "card_type" in cols


def test_registry_upload_accepts_debit_card_type(test_settings: Settings) -> None:
    app = create_app(test_settings)
    client = TestClient(app)

    pdf_bytes = make_pdf_bytes(["Sample Bank Debit Card Schedule of Charges Rs. 500 AMC"])
    resp = client.post(
        "/api/registry/upload",
        data={
            "issuer": "Sample Bank",
            "product_name": "Sample Bank Debit Cards",
            "document_kind": "schedule_of_charges",
            "card_type": "debit",
        },
        files={"file": ("sample_debit.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["document"]["card_type"] == "debit"

    prods_resp = client.get("/api/time-machine/products")
    assert prods_resp.status_code == 200
    prods = prods_resp.json()
    assert any(p["issuer"] == "Sample Bank" and p["card_type"] == "debit" for p in prods)


def test_debit_amc_standard_and_waivers(test_settings: Settings) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings)

    # Standard AMC: 500 + 18% GST = 590.00
    std = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            annual_spend_inr=Decimal("20000.00"),
            monthly_average_balance_inr=Decimal("10000.00"),
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert std.finding_status == FindingStatus.CONSISTENT
    assert std.expected_base_charge_inr == Decimal("500.00")
    assert std.expected_gst_inr == Decimal("90.00")
    assert std.expected_total_charge_inr == Decimal("590.00")

    # Spend waiver met (>= 100000) -> expected 0.00, reported 590.00 => potential_discrepancy
    spend_waived = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            annual_spend_inr=Decimal("100000.00"),
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert spend_waived.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert spend_waived.waived_expected is True
    assert spend_waived.expected_total_charge_inr == Decimal("0.00")
    assert spend_waived.monetary_difference_inr == Decimal("590.00")

    # MAB waiver met (>= 50000) -> expected 0.00
    mab_waived = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("0.00"),
            tax_included=True,
            monthly_average_balance_inr=Decimal("50000.00"),
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert mab_waived.finding_status == FindingStatus.CONSISTENT
    assert mab_waived.waived_expected is True


def test_debit_atm_withdrawal_fee_limits_and_scope_disambiguation(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings)

    # Own bank metro: 5 free -> 5 tx => 0.00
    within = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("0.00"),
            tax_included=True,
            monthly_atm_tx_count=5,
            atm_network_scope="own_bank",
            location_tier="metro",
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert within.finding_status == FindingStatus.CONSISTENT
    assert within.expected_total_charge_inr == Decimal("0.00")
    assert within.waived_expected is True

    # Own bank metro: 8 tx -> (8 - 5) * 23 = 69.00 + 18% GST (12.42) = 81.42
    over_own = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("81.42"),
            tax_included=True,
            monthly_atm_tx_count=8,
            atm_network_scope="own_bank",
            location_tier="metro",
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert over_own.finding_status == FindingStatus.CONSISTENT
    assert over_own.expected_base_charge_inr == Decimal("69.00")
    assert over_own.expected_gst_inr == Decimal("12.42")
    assert over_own.expected_total_charge_inr == Decimal("81.42")

    # Other bank metro: 3 free -> 5 tx -> (5 - 3) * 23 = 46.00 + 8.28 = 54.28
    over_other = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("54.28"),
            tax_included=True,
            monthly_atm_tx_count=5,
            atm_network_scope="other_bank",
            location_tier="metro",
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert over_other.finding_status == FindingStatus.CONSISTENT
    assert over_other.expected_base_charge_inr == Decimal("46.00")
    assert over_other.expected_total_charge_inr == Decimal("54.28")

    # Missing monthly_atm_tx_count -> abstain
    missing_tx = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("27.14"),
            tax_included=True,
            atm_network_scope="own_bank",
            location_tier="metro",
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert missing_tx.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert "monthly_atm_tx_count" in missing_tx.missing_information


def test_debit_card_replacement_and_shared_forex_schema(test_settings: Settings) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings)

    # Card replacement: 200 + 18% GST = 236.00; reported 300.00 -> potential_discrepancy (+64.00)
    rep = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.CARD_REPLACEMENT_FEE,
            reported_amount_inr=Decimal("300.00"),
            tax_included=True,
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert rep.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert rep.expected_base_charge_inr == Decimal("200.00")
    assert rep.expected_total_charge_inr == Decimal("236.00")
    assert rep.monetary_difference_inr == Decimal("64.00")

    # Shared forex_dcc_fee schema supports both credit and debit
    fx_schema = get_charge_type_schema(ChargeType.FOREX_DCC_FEE)
    assert fx_schema.card_types == ["credit", "debit"]

    # Debit forex verification: 10000 * 3.5% = 350.00 + 18% GST (63.00) = 413.00
    fx = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["debit_product_id"],
            charge_type=ChargeType.FOREX_DCC_FEE,
            reported_amount_inr=Decimal("413.00"),
            tax_included=True,
            transaction_amount_inr=Decimal("10000.00"),
            fee_assessment_date=date(2025, 9, 1),
        ),
    )
    assert fx.finding_status == FindingStatus.CONSISTENT
    assert fx.expected_total_charge_inr == Decimal("413.00")


# ---------------------------------------------------------------------------
# 3. Issuer-Agnostic Hierarchical Contract Fallback Tests
# ---------------------------------------------------------------------------


def test_hierarchical_fallback_variant_tnc_to_master_mitc(test_settings: Settings) -> None:
    """Variant T&C lacking late_fee_slab inherits Master MITC rules + provenance metadata."""
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings, issuer="Acme Bank")

    res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["variant_product_id"],
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1062.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("10001.00"),
            statement_date=date(2026, 7, 20),
            payment_due_date=date(2026, 8, 9),
            fee_assessment_date=date(2026, 8, 15),
        ),
    )
    assert res.finding_status == FindingStatus.CONSISTENT
    assert res.expected_base_charge_inr == Decimal("900.00")
    assert res.expected_gst_inr == Decimal("162.00")
    assert res.expected_total_charge_inr == Decimal("1062.00")
    assert res.monetary_difference_inr == Decimal("0.00")
    assert res.primary_product_document is not None
    assert res.primary_product_document.document_id == ids["variant_doc_id"]
    assert res.inherited_master_mitc_document is not None
    assert res.inherited_master_mitc_document.document_id == ids["mitc_doc_id"]
    assert res.applicable_contract_version is not None
    assert res.applicable_contract_version.document_id == ids["mitc_doc_id"]
    assert (
        res.hierarchical_resolution_note
        == "Resolved via Acme Bank Personal Credit Cards (Master MITC) (applies to Acme Bank Aurora Credit Card)"
    )


def test_hierarchical_fallback_inherits_master_tax_rule_when_variant_omits_gst(
    test_settings: Settings,
) -> None:
    """Variant T&C has verified renewal_fee (gst_applicable=True) but no tax_rule -> inherits Master MITC 18% GST."""
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings, issuer="Acme Bank")

    res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["variant_product_id"],
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("1180.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 2, 1),
        ),
    )
    assert res.finding_status == FindingStatus.CONSISTENT
    assert res.expected_base_charge_inr == Decimal("1000.00")
    assert res.expected_gst_inr == Decimal("180.00")
    assert res.expected_total_charge_inr == Decimal("1180.00")
    assert res.primary_product_document is not None
    assert res.primary_product_document.document_id == ids["variant_doc_id"]
    assert res.inherited_master_mitc_document is not None
    assert res.inherited_master_mitc_document.document_id == ids["mitc_doc_id"]
    assert res.applicable_contract_version is not None
    assert res.applicable_contract_version.document_id == ids["variant_doc_id"]
    assert res.hierarchical_resolution_note is not None
    assert res.hierarchical_resolution_note.startswith("Resolved tax clause via")


def test_hierarchical_fallback_preserves_strict_abstention_guardrails(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    ids = _seed_issuer_hierarchy(reg, test_settings, issuer="Acme Bank")

    # Guardrail 1: Historical date BEFORE Master MITC effective_from (2024-08-01) -> strictly abstain!
    historical = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["variant_product_id"],
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1062.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("10001.00"),
            fee_assessment_date=date(2024, 7, 31),
        ),
    )
    assert historical.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert historical.inherited_master_mitc_document is None

    # Guardrail 2: Unknown/mismatched product_id (ABSTAIN_PRODUCT_MISMATCH) -> NEVER fall back!
    mismatch = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="acme-bank::nonexistent-variant",
            issuer="Acme Bank",
            variant="Nonexistent",
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1062.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("10001.00"),
            fee_assessment_date=date(2026, 8, 15),
        ),
    )
    assert mismatch.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert mismatch.version_match_status == VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH
    assert mismatch.inherited_master_mitc_document is None

    # Guardrail 3: Credit card variant NEVER inherits from same-issuer Debit card schedule!
    cross_type = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=ids["variant_product_id"],
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 8, 15),
        ),
    )
    assert cross_type.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert cross_type.inherited_master_mitc_document is None

    # Guardrail 4: Blocking conflict inside primary T&C for requested rule_type NEVER falls back!
    acq = EvidenceAcquisitionService(test_settings, reg)
    conflict_text = (
        "Acme Bank Conflict Card T&C Effective 1 Jan 2025\n"
        "Clause A: Late fee Rs. 500 for balances Rs. 501 to Rs. 25,000.\n"
        "Clause B: Late fee Rs. 900 for balances Rs. 501 to Rs. 25,000."
    )
    c_doc, c_pages = acq.ingest_pdf_bytes(
        make_pdf_bytes([conflict_text]),
        issuer="Acme Bank",
        product_name="Acme Bank Conflict Card",
        variant="Conflict",
        card_type="credit",
        document_kind=DocumentKind.TERMS_AND_CONDITIONS,
        render_images=False,
    )
    compile_from_envelope(
        ExtractionEnvelope(
            effective_from="2025-01-01",
            extracted_rules=[
                RawExtractedRule(
                    rule_id="c_lpc_a",
                    rule_type="late_fee_slab",
                    product_scope="Conflict",
                    page_number=1,
                    source_quote="Clause A: Late fee Rs. 500 for balances Rs. 501 to Rs. 25,000.",
                    summary="Late fee 500",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2025-01-01",
                    slabs=[RawSlabPayload(min_amount_inr="501", max_amount_inr="25000", fee_amount_inr="500")],
                ),
                RawExtractedRule(
                    rule_id="c_lpc_b",
                    rule_type="late_fee_slab",
                    product_scope="Conflict",
                    page_number=1,
                    source_quote="Clause B: Late fee Rs. 900 for balances Rs. 501 to Rs. 25,000.",
                    summary="Late fee 900",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2025-01-01",
                    slabs=[RawSlabPayload(min_amount_inr="501", max_amount_inr="25000", fee_amount_inr="900")],
                ),
            ],
        ),
        c_doc,
        c_pages,
        origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
        registry=reg,
    )
    c_pid = make_product_id("Acme Bank", c_doc.product_name, c_doc.variant)
    conflict_res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=c_pid,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1062.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("10001.00"),
            fee_assessment_date=date(2026, 8, 15),
        ),
    )
    assert conflict_res.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert conflict_res.inherited_master_mitc_document is None
    assert len(conflict_res.conflicting_clauses) >= 1


# ---------------------------------------------------------------------------
# 4. Live-DB Integration Test (data/registry.db — HDFC Millennia ₹1,062)
# ---------------------------------------------------------------------------


def test_live_registry_hdfc_millennia_1062_hierarchical_resolution() -> None:
    """Verify real data/registry.db resolves HDFC Millennia ₹1,062 via HDFC Master MITC Page 13."""
    repo_root = Path(__file__).resolve().parents[2]
    db_path = repo_root / "data" / "registry.db"
    if not db_path.is_file():
        pytest.skip("Production data/registry.db not present.")

    reg = ContractRegistry(db_path)
    millennia = next(
        (
            p
            for p in list_products(reg)
            if p.issuer == "HDFC Bank" and p.variant == "Millennia" and p.card_type == "credit"
        ),
        None,
    )
    if millennia is None:
        pytest.skip("HDFC Bank Millennia not registered in data/registry.db.")

    res = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=millennia.product_id,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1062.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("10001.00"),
            statement_date=date(2026, 7, 20),
            payment_due_date=date(2026, 8, 9),
            fee_assessment_date=date(2026, 8, 15),
        ),
    )
    assert res.finding_status == FindingStatus.CONSISTENT
    assert res.expected_base_charge_inr == Decimal("900.00")
    assert res.expected_gst_inr == Decimal("162.00")
    assert res.expected_total_charge_inr == Decimal("1062.00")
    assert res.monetary_difference_inr == Decimal("0.00")
    assert res.primary_product_document is not None
    assert res.inherited_master_mitc_document is not None
    assert res.hierarchical_resolution_note is not None
    assert "HDFC Bank Personal Credit Cards (Master MITC)" in res.hierarchical_resolution_note
    p13_ref = next((ref for ref in res.evidence_references if ref.page_number == 13), None)
    assert p13_ref is not None and p13_ref.quote_bbox is not None
    assert p13_ref.match_strategy == "pymupdf_slab_row"

    # Prove PyMuPDF clip of Page 13 quote_bbox isolates the exact ₹10,001–₹25,000 | ₹900/- slab row
    import pymupdf

    mitc_doc = reg.get_document("doc_b8e7729995fc_34eef3")
    assert mitc_doc is not None
    with pymupdf.open(repo_root / mitc_doc.file_path) as pdf:
        clipped_p13 = pdf[12].get_text("text", clip=pymupdf.Rect(p13_ref.quote_bbox))
    assert "10,001" in clipped_p13 and "25,000" in clipped_p13 and "900" in clipped_p13
    assert "50,000" not in clipped_p13 and "1300" not in clipped_p13

    # Confirm BIN lookup hits both HDFC Credit and HDFC Debit in real registry.db
    bin_credit = identify_bin("438628", reg)
    bin_debit = identify_bin("416021", reg)
    assert bin_credit.registry_match is True
    assert all(p.card_type == "credit" for p in bin_credit.matched_products)
    assert bin_debit.registry_match is True
    assert all(p.card_type == "debit" for p in bin_debit.matched_products)


def test_multivariant_schedule_variant_resolution_and_scoped_atm_conflicts(
    test_settings: Settings,
) -> None:
    """Issuer-agnostic unit test for multi-variant doc.variant=None schedules + scoped ATM conflicts."""
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    soc_text = (
        "Acme Bank Debit Cards Master Schedule of Charges\n"
        "Silver Debit Card AMC: Rs. 250 + GST (w.e.f. 1 Aug 2024).\n"
        "Gold Debit Card AMC: Rs. 500 + GST (w.e.f. 1 May 2026).\n"
        "Domestic Other Bank Metro ATM (Savings Account): 3 free transactions/month, Rs. 23 + GST beyond.\n"
        "International ATM Cash Withdrawal: Rs. 125 + GST per tx.\n"
        "International ATM Balance Enquiry: Rs. 25 + GST per tx.\n"
        "GST @ 18% applies on all debit card fees."
    )
    doc, pages = acq.ingest_pdf_bytes(
        make_pdf_bytes([soc_text]),
        issuer="Acme Bank",
        product_name="Acme Bank Debit Cards (Master Schedule)",
        variant=None,
        card_type="debit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        render_images=False,
    )
    compile_from_envelope(
        ExtractionEnvelope(
            extracted_rules=[
                RawExtractedRule(
                    rule_id="amc_silver",
                    rule_type="debit_amc",
                    product_scope="Silver Debit Card",
                    page_number=1,
                    source_quote="Silver Debit Card AMC: Rs. 250 + GST (w.e.f. 1 Aug 2024).",
                    summary="Silver Debit AMC Rs. 250",
                    amount_inr="250",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2024-08-01",
                ),
                RawExtractedRule(
                    rule_id="amc_gold",
                    rule_type="debit_amc",
                    product_scope="Gold Debit Card",
                    page_number=1,
                    source_quote="Gold Debit Card AMC: Rs. 500 + GST (w.e.f. 1 May 2026).",
                    summary="Gold Debit AMC Rs. 500",
                    amount_inr="500",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2026-05-01",
                ),
                RawExtractedRule(
                    rule_id="atm_dom_other_metro",
                    rule_type="atm_withdrawal_fee",
                    product_scope="Savings Account",
                    page_number=1,
                    source_quote="Domestic Other Bank Metro ATM (Savings Account): 3 free transactions/month, Rs. 23 + GST beyond.",
                    summary="Domestic other bank metro ATM fee Rs. 23 after 3 free",
                    amount_inr="23",
                    free_tx_limit=3,
                    atm_network_scope="other_bank",
                    location_tier="metro",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2025-05-01",
                ),
                RawExtractedRule(
                    rule_id="atm_intl_a",
                    rule_type="atm_withdrawal_fee",
                    product_scope="All Accounts",
                    page_number=1,
                    source_quote="International ATM Cash Withdrawal: Rs. 125 + GST per tx.",
                    summary="International ATM cash Rs. 125",
                    amount_inr="125",
                    atm_network_scope="international",
                    location_tier="any",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2025-05-01",
                ),
                RawExtractedRule(
                    rule_id="atm_intl_b",
                    rule_type="atm_withdrawal_fee",
                    product_scope="All Accounts",
                    page_number=1,
                    source_quote="International ATM Balance Enquiry: Rs. 25 + GST per tx.",
                    summary="International ATM balance Rs. 25",
                    amount_inr="25",
                    atm_network_scope="international",
                    location_tier="any",
                    unit="inr",
                    gst_applicable=True,
                    effective_from="2025-05-01",
                ),
                RawExtractedRule(
                    rule_id="tax_18",
                    rule_type="tax_rule",
                    product_scope="All Debit Cards",
                    page_number=1,
                    source_quote="GST @ 18% applies on all debit card fees.",
                    summary="18% GST",
                    percent_value="18",
                    unit="percent",
                    effective_from="2024-08-01",
                ),
            ]
        ),
        doc,
        pages,
        origin=RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
        registry=reg,
    )
    pid = make_product_id("Acme Bank", doc.product_name, None)

    # 1. Valid variant on doc.variant=None schedule resolves exact Gold Debit Card AMC
    gold = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=pid,
            document_id=doc.document_id,
            variant="Gold Debit Card",
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 6, 1),
        ),
    )
    assert gold.finding_status == FindingStatus.CONSISTENT
    assert gold.expected_base_charge_inr == Decimal("500.00")
    assert gold.expected_total_charge_inr == Decimal("590.00")

    # 2. Pre-effective date for Gold (before 2026-05-01) MUST abstain (never cross-apply Silver!)
    gold_early = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=pid,
            document_id=doc.document_id,
            variant="Gold Debit Card",
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2025, 1, 15),
        ),
    )
    assert gold_early.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert gold_early.version_match_status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL

    # 3. Nonexistent variant on doc.variant=None schedule MUST strictly ABSTAIN_PRODUCT_MISMATCH
    phantom = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=pid,
            document_id=doc.document_id,
            variant="Phantom Debit Card",
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            fee_assessment_date=date(2026, 6, 1),
        ),
    )
    assert phantom.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert phantom.version_match_status == VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH

    # 4. Domestic other_bank:metro ATM succeeds despite unrelated international ATM conflict
    dom_atm = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=pid,
            document_id=doc.document_id,
            variant="Savings Account",
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("81.42"),
            tax_included=True,
            monthly_atm_tx_count=6,
            atm_network_scope="other_bank",
            location_tier="metro",
            fee_assessment_date=date(2026, 6, 1),
        ),
    )
    assert dom_atm.finding_status == FindingStatus.CONSISTENT
    assert dom_atm.expected_base_charge_inr == Decimal("69.00")
    assert dom_atm.expected_total_charge_inr == Decimal("81.42")
    assert dom_atm.conflicting_clauses == []

    # 5. Querying the conflicting international ATM scope MUST STILL block with CONFLICTING_CLAUSES
    intl_atm = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=pid,
            document_id=doc.document_id,
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("147.50"),
            tax_included=True,
            monthly_atm_tx_count=1,
            atm_network_scope="international",
            fee_assessment_date=date(2026, 6, 1),
        ),
    )
    assert intl_atm.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert len(intl_atm.conflicting_clauses) >= 1


def test_live_registry_debit_soc_multivariant_and_domestic_atm() -> None:
    """Verify real ingested HDFC & Axis Debit SOCs resolve variant AMC and domestic ATM cleanly."""
    repo_root = Path(__file__).resolve().parents[2]
    db_path = repo_root / "data" / "registry.db"
    if not db_path.is_file():
        pytest.skip("Production data/registry.db not present.")

    reg = ContractRegistry(db_path)
    hdfc_deb = reg.get_document("doc_c0c53b3b4b73_6e1c75")
    if hdfc_deb is None:
        pytest.skip("HDFC Bank Debit SOC not registered in data/registry.db.")

    hdfc_pid = make_product_id(hdfc_deb.issuer, hdfc_deb.product_name, hdfc_deb.variant)
    amc = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=hdfc_pid,
            document_id=hdfc_deb.document_id,
            variant="Millennia Debit Card",
            charge_type=ChargeType.DEBIT_AMC,
            reported_amount_inr=Decimal("590.00"),
            tax_included=True,
            gst_rate_percent=Decimal("18"),
            fee_assessment_date=date(2026, 6, 15),
        ),
    )
    assert amc.finding_status == FindingStatus.CONSISTENT
    assert amc.expected_base_charge_inr == Decimal("500.00")
    assert amc.expected_total_charge_inr == Decimal("590.00")

    atm = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id=hdfc_pid,
            document_id=hdfc_deb.document_id,
            variant="Savings & Salary Account",
            charge_type=ChargeType.ATM_WITHDRAWAL_FEE,
            reported_amount_inr=Decimal("81.42"),
            tax_included=True,
            gst_rate_percent=Decimal("18"),
            monthly_atm_tx_count=6,
            atm_network_scope="other_bank",
            location_tier="metro",
            fee_assessment_date=date(2026, 6, 15),
        ),
    )
    assert atm.finding_status == FindingStatus.CONSISTENT
    assert atm.expected_base_charge_inr == Decimal("69.00")
    assert atm.expected_gst_inr == Decimal("12.42")
    assert atm.expected_total_charge_inr == Decimal("81.42")
    assert atm.conflicting_clauses == []
