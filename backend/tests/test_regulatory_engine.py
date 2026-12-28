"""Tests for Curated RBI Master Direction Regulatory Registry and Evidence-Based Engine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.acquisition.registry import ContractRegistry
from backend.api import regulatory as regulatory_api
from backend.config import Settings
from backend.tests.fixtures_helper import seed_unit_test_v1_v2_contracts
from backend.regulatory.engine import assess_regulatory_rules
from backend.regulatory.rbi_registry import RBI_REGULATORY_RULES, REGISTRY_VERSION
from backend.schemas.charge_verification import (
    ChargeType,
    RegulatoryAssessmentRequest,
    RegulatoryCertainty,
    RegulatoryFindingStatus,
    RegulatorySeverity,
)


def test_rbi_registry_curated_urls_and_metadata() -> None:
    assert len(RBI_REGULATORY_RULES) >= 8
    assert REGISTRY_VERSION
    for rule in RBI_REGULATORY_RULES:
        assert rule.official_source_url.startswith(
            ("https://www.rbi.org.in/", "https://rbi.org.in/")
        )
        assert rule.paragraph_reference.startswith("Para ")
        assert rule.effective_date >= date(2022, 7, 1)
        assert len(rule.applicable_issuer_categories) >= 1
        assert len(rule.required_evidence_fields) >= 1


def test_missing_evidence_never_yields_automatic_violation() -> None:
    res = assess_regulatory_rules(
        RegulatoryAssessmentRequest(assessment_date=date(2025, 6, 15))
    )
    assert res.summary_counts["potential_inconsistency"] == 0
    assert res.summary_counts["insufficient_evidence"] == len(RBI_REGULATORY_RULES)
    for f in res.findings:
        assert f.status == RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE
        assert f.certainty == RegulatoryCertainty.ABSTAIN
        assert f.severity == RegulatorySeverity.INFORMATIONAL
        assert len(f.missing_evidence) >= 1


def test_non_applicable_issuer_product_and_predate_scenarios() -> None:
    # Payments Bank (excluded from credit card Master Direction)
    pb = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            issuer_category="payments_bank",
            assessment_date=date(2025, 6, 15),
        )
    )
    assert pb.summary_counts["not_applicable"] == len(RBI_REGULATORY_RULES)

    # Debit card product category
    dc = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            product_category="debit_card",
            assessment_date=date(2025, 6, 15),
        )
    )
    assert dc.summary_counts["not_applicable"] == len(RBI_REGULATORY_RULES)

    # Date predating July 1, 2022 effective date
    old = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            assessment_date=date(2021, 5, 1),
            payment_due_date=date(2021, 4, 28),
            payment_credit_date=date(2021, 4, 30),
            reported_charge_inr=Decimal("1000.00"),
        )
    )
    assert old.summary_counts["not_applicable"] == len(RBI_REGULATORY_RULES)


def test_applicable_consistent_and_potential_inconsistency_findings(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    out = seed_unit_test_v1_v2_contracts(reg, test_settings)
    rep_v2 = reg.get_report(out["report_ids"][1])  # type: ignore[index]

    # Scenario triggering multiple potential inconsistencies with verified evidence
    inc_res = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            assessment_date=date(2025, 6, 15),
            statement_date=date(2025, 6, 1),
            payment_due_date=date(2025, 6, 10),  # 9 days < 14 -> Para 10(a)
            payment_credit_date=date(2025, 6, 12),  # 2 days <= 3 -> Para 9(b)(v)
            outstanding_balance_inr=Decimal("8000.00"),
            payment_amount_inr=Decimal("2000.00"),
            reported_charge_inr=Decimal("1534.00"),
            expected_charge_inr=Decimal("1003.00"),  # Para 9(b)(vi)
            notice_days_given=15,  # < 30 -> Para 9(d)
            prior_kfs_or_mitc_disclosed=False,  # Para 6(a)(vi)
            card_activated_by_customer=False,
            days_since_card_issuance=45,
            interest_charged_on_unpaid_taxes_or_penalties=True,  # Para 9(b)(ii)
            past_due_days_reported_to_cic=2,  # Para 12(b)
            prior_cic_intimation_sent=False,
            billing_cycle_modification_requested=True,
            billing_cycle_modification_honored=False,  # Para 10(d)
            closure_request_days_elapsed=12,  # > 7 with dues cleared -> Para 8(a)
            dues_cleared_for_closure=True,
        ),
        report=rep_v2,
    )
    by_id = {f.rbi_rule_id: f for f in inc_res.findings}
    assert by_id["rbi_md_2022_para_6a_kfs_mitc"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_8a_closure"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_9b_ii_no_capitalization"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_9b_iii_mad_warning"].status == RegulatoryFindingStatus.CONSISTENT
    assert by_id["rbi_md_2022_para_9b_v_grace_3days"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_9b_vi_adjusted_outstanding"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_9d_change_notice"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_10a_fortnight_notice"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_10d_billing_cycle"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
    assert by_id["rbi_md_2022_para_12b_cic_intimation"].status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY

    # Closure with unpaid dues -> exception makes Para 8(a) NOT_APPLICABLE
    uncleared = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            assessment_date=date(2025, 6, 15),
            closure_request_days_elapsed=15,
            dues_cleared_for_closure=False,
        )
    )
    u_by_id = {f.rbi_rule_id: f for f in uncleared.findings}
    assert u_by_id["rbi_md_2022_para_8a_closure"].status == RegulatoryFindingStatus.NOT_APPLICABLE

    # Fully compliant scenario -> CONSISTENT
    ok_res = assess_regulatory_rules(
        RegulatoryAssessmentRequest(
            assessment_date=date(2025, 6, 15),
            statement_date=date(2025, 5, 20),
            payment_due_date=date(2025, 6, 9),  # 20 days >= 14
            payment_credit_date=date(2025, 6, 15),  # 6 days > 3
            outstanding_balance_inr=Decimal("8000.00"),
            payment_amount_inr=Decimal("2000.00"),
            reported_charge_inr=Decimal("1003.00"),
            expected_charge_inr=Decimal("1003.00"),
            notice_days_given=40,
            prior_kfs_or_mitc_disclosed=True,
            card_activated_by_customer=True,
            interest_charged_on_unpaid_taxes_or_penalties=False,
            past_due_days_reported_to_cic=10,
            prior_cic_intimation_sent=True,
            billing_cycle_modification_requested=True,
            billing_cycle_modification_honored=True,
            closure_request_days_elapsed=5,
            dues_cleared_for_closure=True,
        ),
        report=rep_v2,
    )
    assert ok_res.summary_counts["potential_inconsistency"] == 0
    assert ok_res.summary_counts["consistent"] == len(RBI_REGULATORY_RULES)


def test_regulatory_fastapi_routes(test_settings: Settings) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    app = FastAPI()
    app.state.settings = test_settings
    app.state.registry = reg
    app.include_router(regulatory_api.router)

    with TestClient(app) as tc:
        rules_res = tc.get("/api/regulatory/rules?charge_type=late_payment_fee")
        assert rules_res.status_code == 200
        body = rules_res.json()
        assert body["registry_version"] == REGISTRY_VERSION
        assert body["count"] >= 4

        assess_res = tc.post(
            "/api/regulatory/assess",
            json={
                "charge_type": ChargeType.LATE_PAYMENT_FEE.value,
                "assessment_date": "2025-06-15",
                "payment_due_date": "2025-06-09",
                "payment_credit_date": "2025-06-11",
                "reported_charge_inr": "1003.00",
            },
        )
        assert assess_res.status_code == 200
        ab = assess_res.json()
        assert ab["summary_counts"]["potential_inconsistency"] == 1
