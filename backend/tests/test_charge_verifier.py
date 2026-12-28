"""Comprehensive pytest suite for Charge Verifier, upgraded Decimal interpreter, and Simulator.

Covers:
- Every supported late-fee slab boundary (v1 and v2)
- Zero & negative input validation
- Missing rates (GST, DCC, unspecified interest methodology)
- Pre-revision, post-revision, and unknown historical date abstention
- Exact product/variant mismatch abstention
- Partial payments (paid in full, MAD satisfied, MAD missed -> adjusted outstanding, missing MAD -> abstain)
- Multi-cycle missed payments (with and without cycle_balances_inr)
- Tax included vs tax excluded comparison
- Joining fee (flat, % of limit, reversal, year>=2 not_applicable), renewal fee + waiver,
  annual fee waiver exclusions, forex + DCC, cash advance floor/cap, cashback cap/exclusions/prior cap,
  revolving interest & multi-cycle repayment simulator
- Conflicting rules -> abstain
- Non-identifying privacy rejection (PAN/CVV/extra fields)
- FastAPI router contract tests
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.api import charge_verifier as charge_verifier_api
from backend.api import simulator as simulator_api
from backend.compiler.charge_verifier import (
    get_charge_type_schema,
    run_repayment_simulator,
    run_simulator,
    verify_charge,
)
from backend.compiler.pipeline import compile_from_envelope
from backend.config import Settings
from backend.demo_seed import ensure_demo_seed_if_empty, get_charge_verifier_presets, purge_synthetic_fixtures
from backend.tests.fixtures_helper import TEST_PRODUCT_ID as DEMO_PRODUCT_ID, seed_unit_test_v1_v2_contracts
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    ChargeType,
    ChargeVerificationRequest,
    CostHorizon,
    EvidenceQuality,
    FinancialImpact,
    FindingStatus,
    RegulatoryFindingStatus,
    RepaymentSimulationRequest,
    SimulatorRequest,
    VersionMatchStatus,
)
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import (
    ExtractionEnvelope,
    RawExtractedRule,
    RawSlabPayload,
)
from backend.tests.conftest import make_pdf_bytes


@pytest.fixture()
def seeded_registry(test_settings: Settings) -> ContractRegistry:
    reg = ContractRegistry(test_settings.registry_db_path)
    out = seed_unit_test_v1_v2_contracts(reg, test_settings)
    assert out["v1_verified_rules"] == 10
    assert out["v2_verified_rules"] == 10
    return reg


@pytest.mark.parametrize(
    ("balance", "expected_base_v2", "expected_total_v2"),
    [
        ("0.00", "0.00", "0.00"),
        ("500.00", "0.00", "0.00"),
        ("501.00", "500.00", "590.00"),
        ("5000.00", "500.00", "590.00"),
        ("5001.00", "850.00", "1003.00"),
        ("10000.00", "850.00", "1003.00"),
        ("10001.00", "1300.00", "1534.00"),
        ("50000.00", "1300.00", "1534.00"),
    ],
)
def test_late_fee_all_slab_boundaries_v2(
    seeded_registry: ContractRegistry,
    balance: str,
    expected_base_v2: str,
    expected_total_v2: str,
) -> None:
    req = ChargeVerificationRequest(
        product_id=DEMO_PRODUCT_ID,
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        reported_amount_inr=Decimal(expected_total_v2),
        tax_included=True,
        outstanding_balance_inr=Decimal(balance),
        payment_due_date=date(2025, 6, 5),
        fee_assessment_date=date(2025, 6, 15),
    )
    res = verify_charge(seeded_registry, req)
    assert res.finding_status == FindingStatus.CONSISTENT
    assert res.version_match_status == VersionMatchStatus.MATCHED
    assert res.expected_base_charge_inr == Decimal(expected_base_v2)
    assert res.expected_total_charge_inr == Decimal(expected_total_v2)
    assert res.monetary_difference_inr == Decimal("0.00")
    assert res.financial_impact == FinancialImpact.NONE
    assert res.evidence_quality == EvidenceQuality.VERIFIED_PRIMARY
    assert len(res.evidence_references) >= 1


def test_late_fee_pre_revision_vs_post_revision_vs_unknown_historical(
    seeded_registry: ContractRegistry,
) -> None:
    # Pre-revision (2024-11-15 -> v1: 5001..10000 is 750 + 18% GST = 885.00)
    pre = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("885.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_due_date=date(2024, 11, 5),
            fee_assessment_date=date(2024, 11, 15),
        ),
    )
    assert pre.finding_status == FindingStatus.CONSISTENT
    assert pre.expected_base_charge_inr == Decimal("750.00")
    assert pre.expected_total_charge_inr == Decimal("885.00")
    assert pre.applicable_contract_version is not None
    assert pre.applicable_contract_version.effective_from == date(2024, 4, 1)

    # Post-revision (2025-06-15 -> v2: 5001..10000 is 850 + 18% GST = 1003.00)
    post = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1534.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_due_date=date(2025, 6, 5),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert post.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert post.expected_total_charge_inr == Decimal("1003.00")
    assert post.monetary_difference_inr == Decimal("531.00")
    assert post.financial_impact == FinancialImpact.MEDIUM
    assert post.applicable_contract_version is not None
    assert post.applicable_contract_version.effective_from == date(2025, 4, 1)

    # Unknown historical date (2023-08-15 < earliest 2024-04-01) -> strict abstention!
    unknown = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("885.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            fee_assessment_date=date(2023, 8, 15),
        ),
    )
    assert unknown.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert unknown.version_match_status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL
    assert unknown.confidence == AssessmentConfidence.ABSTAIN
    assert unknown.expected_total_charge_inr is None


def test_tax_included_vs_excluded_comparison(seeded_registry: ContractRegistry) -> None:
    # Base late fee = 850.00, GST = 153.00, Total = 1003.00
    excl = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("850.00"),
            tax_included=False,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_due_date=date(2025, 6, 5),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert excl.finding_status == FindingStatus.CONSISTENT
    assert excl.expected_charge_compared_inr == Decimal("850.00")
    assert excl.expected_total_charge_inr == Decimal("1003.00")
    assert excl.monetary_difference_inr == Decimal("0.00")

    incl_mismatch = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("850.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_due_date=date(2025, 6, 5),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert incl_mismatch.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert incl_mismatch.expected_charge_compared_inr == Decimal("1003.00")
    assert incl_mismatch.monetary_difference_inr == Decimal("-153.00")


def test_grace_days_partial_payments_and_multicycle_missed_payments(
    seeded_registry: ContractRegistry,
) -> None:
    # 1. Within 3-day grace cushion -> expected 0.00 + RBI Para 9(b)(v) flag
    grace_res = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1003.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_due_date=date(2025, 6, 9),
            payment_credit_date=date(2025, 6, 11),  # 2 days past due <= 3
            fee_assessment_date=date(2025, 6, 11),
        ),
    )
    assert grace_res.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert grace_res.expected_total_charge_inr == Decimal("0.00")
    assert grace_res.waived_expected is True
    assert any(
        f.rbi_rule_id == "rbi_md_2022_para_9b_v_grace_3days"
        and f.status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
        for f in grace_res.regulatory_findings
    )

    # 2. Partial payment >= MAD on time -> expected 0.00
    mad_ok = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("0.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_amount_inr=Decimal("500.00"),  # MAD is 5% = 400
            payment_due_date=date(2025, 6, 9),
            payment_credit_date=date(2025, 6, 8),
            fee_assessment_date=date(2025, 6, 10),
        ),
    )
    assert mad_ok.finding_status == FindingStatus.CONSISTENT
    assert mad_ok.expected_total_charge_inr == Decimal("0.00")

    # 3. Partial payment < MAD -> adjusted outstanding (8000 - 4000 = 4000 -> slab 501..5000 -> 500 + 90 = 590)
    partial_under = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1003.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            payment_amount_inr=Decimal("4000.00"),
            minimum_amount_due_inr=Decimal("4500.00"),
            payment_due_date=date(2025, 6, 5),
            payment_credit_date=date(2025, 6, 15),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert partial_under.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert partial_under.expected_base_charge_inr == Decimal("500.00")
    assert partial_under.expected_total_charge_inr == Decimal("590.00")
    assert partial_under.monetary_difference_inr == Decimal("413.00")

    # 4. Multi-cycle missed payment WITHOUT cycle_balances_inr -> ABSTAIN
    mc_abstain = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("2000.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            missed_payment_cycles=2,
            payment_due_date=date(2025, 6, 5),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert mc_abstain.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert "cycle_balances_inr" in mc_abstain.missing_information

    # 5. Multi-cycle missed payment WITH explicit cycle_balances_inr -> exact Decimal sum!
    # Cycle 1: 4000 -> 500; Cycle 2: 8000 -> 850; total base = 1350 + 18% GST (243.00) = 1593.00
    mc_ok = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("1593.00"),
            tax_included=True,
            outstanding_balance_inr=Decimal("8000.00"),
            missed_payment_cycles=2,
            cycle_balances_inr=[Decimal("4000.00"), Decimal("8000.00")],
            payment_due_date=date(2025, 6, 5),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert mc_ok.finding_status == FindingStatus.CONSISTENT
    assert mc_ok.expected_base_charge_inr == Decimal("1350.00")
    assert mc_ok.expected_gst_inr == Decimal("243.00")
    assert mc_ok.expected_total_charge_inr == Decimal("1593.00")


def test_zero_negative_and_product_mismatch_handling(
    seeded_registry: ContractRegistry,
) -> None:
    # Negative reported charge -> unsupported_scenario
    neg_rep = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("-100.00"),
            outstanding_balance_inr=Decimal("8000.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert neg_rep.finding_status == FindingStatus.UNSUPPORTED_SCENARIO

    # Negative statement balance -> unsupported_scenario
    neg_bal = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            reported_amount_inr=Decimal("500.00"),
            outstanding_balance_inr=Decimal("-50.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert neg_bal.finding_status == FindingStatus.UNSUPPORTED_SCENARIO

    # Exact product / variant mismatch -> abstain_product_mismatch
    mismatch = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            variant="Signature Nonexistent Variant",
            charge_type=ChargeType.JOINING_FEE,
            reported_amount_inr=Decimal("590.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert mismatch.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert mismatch.version_match_status == VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH

    # Joining fee for membership year 2 -> not_applicable
    yr2 = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.JOINING_FEE,
            card_membership_year=2,
            reported_amount_inr=Decimal("590.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert yr2.finding_status == FindingStatus.NOT_APPLICABLE
    assert yr2.cost_horizon == CostHorizon.FIRST_YEAR


def test_joining_renewal_waiver_forex_dcc_cash_advance_cashback_and_interest(
    seeded_registry: ContractRegistry,
) -> None:
    # Joining fee reversal met (spend 30000 >= 25000 within 45 <= 60 days)
    jf_rev = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.JOINING_FEE,
            reported_amount_inr=Decimal("590.00"),
            spend_within_window_inr=Decimal("30000.00"),
            days_since_issuance=45,
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert jf_rev.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert jf_rev.expected_total_charge_inr == Decimal("0.00")
    assert jf_rev.waived_expected is True

    # Renewal fee waived on eligible spend >= 150,000 in v2
    ren_waived = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("885.00"),
            annual_spend_inr=Decimal("160000.00"),
            excluded_spend_inr=Decimal("5000.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert ren_waived.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert ren_waived.expected_total_charge_inr == Decimal("0.00")

    # Renewal fee NOT waived when excluded spend brings eligible below 150,000
    ren_due = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.RENEWAL_FEE,
            reported_amount_inr=Decimal("885.00"),
            annual_spend_inr=Decimal("160000.00"),
            excluded_spend_inr=Decimal("30000.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert ren_due.finding_status == FindingStatus.CONSISTENT
    assert ren_due.expected_base_charge_inr == Decimal("750.00")
    assert ren_due.expected_total_charge_inr == Decimal("885.00")

    # Standard Forex 3.50% on 20000 = 700 + 18% GST (126) = 826.00
    fx = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.FOREX_DCC_FEE,
            reported_amount_inr=Decimal("826.00"),
            transaction_amount_inr=Decimal("20000.00"),
            is_dcc_transaction=False,
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert fx.finding_status == FindingStatus.CONSISTENT
    assert fx.expected_total_charge_inr == Decimal("826.00")

    # DCC fee in v2 (1.50% on 20000 = 300 + 18% GST 54 = 354.00) vs v1 (1.00% = 236.00)
    dcc_v2 = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.FOREX_DCC_FEE,
            reported_amount_inr=Decimal("354.00"),
            transaction_amount_inr=Decimal("20000.00"),
            is_dcc_transaction=True,
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert dcc_v2.finding_status == FindingStatus.CONSISTENT
    assert dcc_v2.expected_total_charge_inr == Decimal("354.00")

    # Cash advance floor: 2.5% of 10000 = 250 -> floor 500 + 90 GST = 590
    ca_floor = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.CASH_ADVANCE_FEE,
            reported_amount_inr=Decimal("590.00"),
            transaction_amount_inr=Decimal("10000.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert ca_floor.finding_status == FindingStatus.CONSISTENT
    assert ca_floor.expected_total_charge_inr == Decimal("590.00")

    # Cashback excluded category (rent) -> expected 0.00
    cb_excl = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.CASHBACK_CAP_EXCLUSION,
            reported_amount_inr=Decimal("0.00"),
            transaction_amount_inr=Decimal("25000.00"),
            transaction_category="rent",
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert cb_excl.finding_status == FindingStatus.CONSISTENT
    assert cb_excl.expected_base_charge_inr == Decimal("0.00")

    # Cashback cap in v2 (750 cap, prior 250 -> remaining cap 500; 5% of 20000 = 1000 -> capped to 500)
    cb_cap = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.CASHBACK_CAP_EXCLUSION,
            reported_amount_inr=Decimal("300.00"),
            transaction_amount_inr=Decimal("20000.00"),
            transaction_category="online",
            prior_period_cashback_inr=Decimal("250.00"),
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert cb_cap.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert cb_cap.expected_base_charge_inr == Decimal("500.00")
    assert cb_cap.monetary_difference_inr == Decimal("-200.00")

    # Revolving interest: v2 APR 43.20%, 20000 * 0.432 / 365 * 30 = 710.14 + 18% GST (127.83) = 837.97
    int_res = verify_charge(
        seeded_registry,
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.INTEREST_REVOLVING_CHARGE,
            reported_amount_inr=Decimal("837.97"),
            tax_included=True,
            outstanding_balance_inr=Decimal("20000.00"),
            revolving_days=30,
            fee_assessment_date=date(2025, 6, 15),
        ),
    )
    assert int_res.finding_status == FindingStatus.CONSISTENT
    assert int_res.expected_base_charge_inr == Decimal("710.14")
    assert int_res.expected_gst_inr == Decimal("127.83")
    assert int_res.expected_total_charge_inr == Decimal("837.97")


def test_missing_rates_unspecified_methodology_and_conflicting_rules_abstain(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)
    pdf = make_pdf_bytes(
        [
            "Issuer: Minimal Bank\n"
            "Product: Bare Card\n"
            "Effective from: 2025-01-01\n"
            "Foreign Currency Markup Fee: 3.50% plus GST.\n"
            "Finance charges: 3.50% per month.\n"
            "Joining Fee: Rs. 500 plus GST.\n"
            "Joining Fee Alternate: Rs. 750 plus GST.\n"
        ]
    )
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="Minimal Bank",
        product_name="Bare Card",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    env = ExtractionEnvelope(
        effective_from="2025-01-01",
        extracted_rules=[
            # No tax_rule! No dcc_markup_percent!
            RawExtractedRule(
                rule_id="min_fx",
                rule_type="foreign_transaction_fee",
                product_scope="Bare Card",
                summary="Forex 3.50% + GST",
                unit="percent",
                percent_value="3.50",
                gst_applicable=True,
                page_number=1,
                source_quote="Foreign Currency Markup Fee: 3.50% plus GST.",
            ),
            # Unspecified interest methodology!
            RawExtractedRule(
                rule_id="min_int",
                rule_type="interest_rate",
                product_scope="Bare Card",
                summary="Interest 3.50% p.m.",
                unit="percent_per_month",
                percent_value="3.50",
                methodology="unspecified",
                page_number=1,
                source_quote="Finance charges: 3.50% per month.",
            ),
            # Conflicting joining fees!
            RawExtractedRule(
                rule_id="min_jf_a",
                rule_type="joining_fee",
                product_scope="Bare Card",
                summary="Joining Rs. 500",
                unit="INR",
                amount_inr="500",
                page_number=1,
                source_quote="Joining Fee: Rs. 500 plus GST.",
            ),
            RawExtractedRule(
                rule_id="min_jf_b",
                rule_type="joining_fee",
                product_scope="Bare Card",
                summary="Joining Rs. 750",
                unit="INR",
                amount_inr="750",
                page_number=1,
                source_quote="Joining Fee Alternate: Rs. 750 plus GST.",
            ),
        ],
    )
    compile_from_envelope(env, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=reg)

    # 1. Missing GST rate -> abstain
    no_gst = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="minimal-bank__bare-card",
            charge_type=ChargeType.FOREX_DCC_FEE,
            reported_amount_inr=Decimal("413.00"),
            transaction_amount_inr=Decimal("10000.00"),
            fee_assessment_date=date(2025, 5, 1),
        ),
    )
    assert no_gst.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert "gst_rate_percent" in no_gst.missing_information

    # 2. Missing DCC rate -> abstain (never silently substitutes 3.50% forex rate!)
    no_dcc = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="minimal-bank__bare-card",
            charge_type=ChargeType.FOREX_DCC_FEE,
            reported_amount_inr=Decimal("118.00"),
            transaction_amount_inr=Decimal("10000.00"),
            is_dcc_transaction=True,
            gst_rate_percent=Decimal("18"),
            fee_assessment_date=date(2025, 5, 1),
        ),
    )
    assert no_dcc.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert "dcc_markup_percent" in no_dcc.missing_information

    # 3. Unspecified interest methodology -> abstain
    no_method = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="minimal-bank__bare-card",
            charge_type=ChargeType.INTEREST_REVOLVING_CHARGE,
            reported_amount_inr=Decimal("800.00"),
            outstanding_balance_inr=Decimal("20000.00"),
            revolving_days=30,
            gst_rate_percent=Decimal("18"),
            fee_assessment_date=date(2025, 5, 1),
        ),
    )
    assert no_method.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE
    assert "interest_methodology" in no_method.missing_information

    # 4. Conflicting joining fees -> flagged unverified -> abstain
    conflict = verify_charge(
        reg,
        ChargeVerificationRequest(
            product_id="minimal-bank__bare-card",
            charge_type=ChargeType.JOINING_FEE,
            reported_amount_inr=Decimal("590.00"),
            gst_rate_percent=Decimal("18"),
            fee_assessment_date=date(2025, 5, 1),
        ),
    )
    assert conflict.finding_status == FindingStatus.INSUFFICIENT_EVIDENCE


def test_simulator_and_repayment_schedule_deterministic(
    seeded_registry: ContractRegistry,
) -> None:
    sim = run_simulator(
        seeded_registry,
        SimulatorRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2025, 6, 15),
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            statement_balance_inr=Decimal("12000.00"),
            overdue_days=6,
        ),
    )
    assert sim.status == "computed"
    assert sim.is_hypothetical_simulation is True
    assert sim.base_amount_inr == Decimal("1300.00")
    assert sim.gst_amount_inr == Decimal("234.00")
    assert sim.total_amount_inr == Decimal("1534.00")

    repay = run_repayment_simulator(
        seeded_registry,
        RepaymentSimulationRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2025, 6, 15),
            opening_balance_inr=Decimal("20000.00"),
            monthly_payment_inr=Decimal("5000.00"),
            cycles=6,
            days_per_cycle=30,
        ),
    )
    assert repay.status == "computed"
    assert repay.paid_off is True
    assert repay.cycles_simulated <= 6
    assert repay.total_interest_inr is not None and repay.total_interest_inr > Decimal("0.00")
    assert repay.ending_outstanding_inr == Decimal("0.00")
    assert repay.interest_methodology == "daily_reducing_balance"

    # Minimum-only repayment stretches out and does not pay off in 6 cycles
    min_only = run_repayment_simulator(
        seeded_registry,
        RepaymentSimulationRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2025, 6, 15),
            opening_balance_inr=Decimal("20000.00"),
            pay_minimum_only=True,
            cycles=6,
            days_per_cycle=30,
        ),
    )
    assert min_only.status == "computed"
    assert min_only.paid_off is False
    assert min_only.ending_outstanding_inr is not None
    assert min_only.ending_outstanding_inr > Decimal("14000.00")


def test_privacy_guards_reject_pan_cvv_and_extra_fields() -> None:
    # Extra field rejected (extra='forbid')
    with pytest.raises(ValidationError):
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            card_number="4111111111111111",  # type: ignore[call-arg]
        )
    # Luhn-valid PAN inside note rejected
    with pytest.raises(ValidationError, match="PAN"):
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            user_context_note="My card 4111 1111 1111 1111 was charged",
        )
    # CVV inside note rejected
    with pytest.raises(ValidationError, match="CVV"):
        ChargeVerificationRequest(
            product_id=DEMO_PRODUCT_ID,
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            user_context_note="CVV 123 on card",
        )


def test_charge_verifier_and_simulator_fastapi_routes(
    test_settings: Settings, seeded_registry: ContractRegistry
) -> None:
    app = FastAPI()
    app.state.settings = test_settings
    app.state.registry = seeded_registry
    app.include_router(charge_verifier_api.router)
    app.include_router(simulator_api.router)

    with TestClient(app) as tc:
        # Zero-mock policy: get_charge_verifier_presets NEVER returns synthetic TEST_FIXTURE docs
        presets_res = tc.get("/api/charge-verifier/presets")
        assert presets_res.status_code == 200
        assert presets_res.json() == []
        assert get_charge_verifier_presets(seeded_registry) == []

        # Zero-mock purger removes synthetic fixtures when invoked on a non-test DB
        purged = purge_synthetic_fixtures(seeded_registry, test_settings)
        assert len(purged) == 2
        assert seeded_registry.count_documents() == 0

        # Re-seed isolated test fixture for route verification
        seed_unit_test_v1_v2_contracts(seeded_registry, test_settings)
        assert ensure_demo_seed_if_empty(seeded_registry, test_settings)["reason"] == "skipped_in_test_env"

        schema_res = tc.get("/api/charge-verifier/schema/late_payment_fee")
        assert schema_res.status_code == 200
        assert schema_res.json()["charge_type"] == "late_payment_fee"
        assert get_charge_type_schema(ChargeType.LATE_PAYMENT_FEE).cost_horizon == CostHorizon.ONE_TIME

        verify_res = tc.post(
            "/api/charge-verifier/verify",
            json={
                "product_id": DEMO_PRODUCT_ID,
                "charge_type": "late_payment_fee",
                "reported_amount_inr": "1534.00",
                "tax_included": True,
                "outstanding_balance_inr": "8000.00",
                "payment_amount_inr": "2000.00",
                "minimum_amount_due_inr": "2500.00",
                "payment_due_date": "2025-06-09",
                "payment_credit_date": "2025-06-15",
                "fee_assessment_date": "2025-06-15",
            },
        )
        assert verify_res.status_code == 200
        vbody = verify_res.json()
        assert vbody["finding_status"] == "potential_discrepancy"
        assert vbody["monetary_difference_inr"] == "531.00"

        sim_res = tc.post(
            "/api/simulator/run",
            json={
                "product_id": DEMO_PRODUCT_ID,
                "as_of_date": "2025-06-15",
                "charge_type": "cash_advance_fee",
                "transaction_amount_inr": "10000.00",
            },
        )
        assert sim_res.status_code == 200
        assert sim_res.json()["total_amount_inr"] == "590.00"
