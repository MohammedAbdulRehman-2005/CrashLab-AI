"""Tests for typed Financial Contract Compiler DSL & pure Decimal interpreter."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.compiler.interpreter import evaluate_condition, evaluate_rule
from backend.compiler.pipeline import compile_from_envelope
from backend.config import Settings
from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin, UnitKind
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule, RawSlabPayload, RawTableRefPayload
from backend.schemas.rules import (
    AllOfCondition,
    CompareOp,
    JoiningFeeParams,
    MetricComparison,
    MetricName,
    NotCondition,
    RuleType,
)
from backend.schemas.verification import EvaluationRequest, EvaluationStatus


def test_strict_decimal_forbids_binary_float() -> None:
    with pytest.raises(ValidationError, match="Binary float is forbidden"):
        JoiningFeeParams(amount_inr=499.99)  # type: ignore[arg-type]


def test_closed_condition_ast_and_missing_input_abstention() -> None:
    cond = AllOfCondition(
        clauses=[
            MetricComparison(
                metric=MetricName.STATEMENT_BALANCE_INR,
                op=CompareOp.GT,
                value=Decimal("500"),
                unit=UnitKind.INR,
            ),
            NotCondition(
                clause=MetricComparison(
                    metric=MetricName.OVERDUE_DAYS,
                    op=CompareOp.EQ,
                    value=Decimal("0"),
                    unit=UnitKind.DAYS,
                )
            ),
        ]
    )
    ok, missing = evaluate_condition(cond, {"statement_balance_inr": "1200", "overdue_days": 5})
    assert ok is True and missing == []

    abst, missing2 = evaluate_condition(cond, {"statement_balance_inr": "1200"})
    assert abst is None and missing2 == ["overdue_days"]


def test_decimal_interpreter_all_charge_types_and_abstentions(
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
        effective_from="2025-04-01",
        extracted_rules=[
            RawExtractedRule(
                rule_id="r_joining",
                rule_type="joining_fee",
                product_scope="Sample Test Card",
                summary="Joining fee Rs. 500 + GST",
                unit="INR",
                amount_inr="500.00",
                gst_applicable=True,
                page_number=1,
                source_quote="Joining Fee: Rs. 500 plus applicable GST.",
            ),
            RawExtractedRule(
                rule_id="r_waiver",
                rule_type="annual_fee_waiver",
                product_scope="Sample Test Card",
                summary="Annual fee waiver at Rs. 100000",
                unit="INR",
                amount_inr="100000",
                period="annual",
                page_number=1,
                source_quote="Annual fee waiver applies on annual retail spend of Rs. 100000 or more.",
            ),
            RawExtractedRule(
                rule_id="r_late",
                rule_type="late_fee_slab",
                product_scope="Sample Test Card",
                summary="Late fee slabs",
                unit="INR",
                gst_applicable=True,
                slabs=[
                    RawSlabPayload(min_amount_inr="0", max_amount_inr="500", fee_amount_inr="0"),
                    RawSlabPayload(min_amount_inr="501", max_amount_inr="5000", fee_amount_inr="500"),
                    RawSlabPayload(min_amount_inr="5001", max_amount_inr="10000", fee_amount_inr="750"),
                    RawSlabPayload(min_amount_inr="10001", max_amount_inr=None, fee_amount_inr="1300"),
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
                rule_id="r_interest",
                rule_type="interest_rate",
                product_scope="Sample Test Card",
                summary="Finance charge 3.50% per month",
                unit="percent_per_month",
                percent_value="3.50",
                annual_apr_percent="42.00",
                methodology="daily_reducing_balance",
                page_number=1,
                source_quote="Finance charges: 3.50% per month (42.00% per annum) on daily reducing balance.",
            ),
            RawExtractedRule(
                rule_id="r_forex",
                rule_type="foreign_transaction_fee",
                product_scope="Sample Test Card",
                summary="Forex markup 3.50%",
                unit="percent",
                percent_value="3.50",
                gst_applicable=True,
                page_number=1,
                source_quote="Foreign Currency Markup Fee: 3.50% of transaction value plus GST.",
            ),
            RawExtractedRule(
                rule_id="r_cash",
                rule_type="cash_advance_charge",
                product_scope="Sample Test Card",
                summary="Cash advance 2.5% min Rs. 500",
                unit="percent",
                percent_value="2.50",
                min_fee_inr="500",
                gst_applicable=True,
                page_number=1,
                source_quote="Cash Advance Fee: 2.50% of amount withdrawn or Rs. 500 whichever is higher.",
            ),
            RawExtractedRule(
                rule_id="r_gst",
                rule_type="tax_rule",
                product_scope="Sample Test Card",
                summary="GST 18%",
                unit="percent",
                percent_value="18",
                tax_name="GST",
                page_number=1,
                source_quote="Goods and Services Tax (GST): 18% applicable on all fees and charges.",
            ),
        ],
    )

    report = compile_from_envelope(
        envelope, doc, pages, origin=RuleOrigin.TEST_FIXTURE, registry=registry
    )
    assert report.is_mock_or_fixture is True
    assert report.summary_counts["verified_textual_structural"] == 7
    assert report.summary_counts["rejected"] == 0

    # Late fee exact Decimal computation: 750 + 18% GST (135) = 885.00
    late = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.LATE_FEE_SLAB,
            as_of_date=date(2025, 6, 1),
            context={"statement_balance_inr": "8000"},
        ),
    )
    assert late.status == EvaluationStatus.COMPUTED
    assert late.base_amount_inr == Decimal("750.00")
    assert late.gst_amount_inr == Decimal("135.00")
    assert late.total_amount_inr == Decimal("885.00")

    # Date before effective_from -> ABSTAIN
    before_eff = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.LATE_FEE_SLAB,
            as_of_date=date(2025, 1, 15),
            context={"statement_balance_inr": "8000"},
        ),
    )
    assert before_eff.status == EvaluationStatus.ABSTAIN

    # Cash advance floor check: 2.5% of 10000 = 250 -> floor 500 + 90 GST = 590.00
    cash = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.CASH_ADVANCE_CHARGE,
            as_of_date=date(2025, 6, 1),
            context={"cash_withdrawal_inr": "10000"},
        ),
    )
    assert cash.base_amount_inr == Decimal("500.00")
    assert cash.total_amount_inr == Decimal("590.00")

    # Annual waiver threshold check
    waiver = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.ANNUAL_FEE_WAIVER,
            as_of_date=date(2025, 6, 1),
            context={"annual_spend_inr": "125000"},
        ),
    )
    assert waiver.status == EvaluationStatus.COMPUTED
    assert waiver.waived is True

    # Missing required context -> ABSTAIN
    missing_ctx = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            as_of_date=date(2025, 6, 1),
            context={},
        ),
    )
    assert missing_ctx.status == EvaluationStatus.ABSTAIN
    assert "foreign_tx_inr" in missing_ctx.missing_fields
