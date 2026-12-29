"""Request-to-interpreter context mapping and regulatory assessment bridge.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.compiler.decimal_context import EvalContext
from backend.regulatory.engine import assess_regulatory_rules
from backend.schemas.charge_verification import (
    ChargeType,
    ChargeVerificationRequest,
    ContractVersionMatchResult,
    RegulatoryAssessmentRequest,
    RegulatoryFinding,
)
from backend.schemas.verification import CompilationReport


def resolve_assessment_date(req: ChargeVerificationRequest) -> date | None:
    """Resolve the governing charge/transaction date from available request dates."""
    return (
        req.fee_assessment_date
        or req.payment_credit_date
        or req.payment_due_date
        or req.statement_date
    )


def build_interpreter_context(
    req: ChargeVerificationRequest,
) -> tuple[EvalContext, list[str]]:
    """Map ChargeVerificationRequest fields into exact Decimal interpreter context."""
    ctx: EvalContext = {}
    missing: list[str] = []
    if req.variant:
        ctx["variant"] = req.variant

    if req.charge_type == ChargeType.JOINING_FEE:
        if req.credit_limit_inr is not None:
            ctx["credit_limit_inr"] = str(req.credit_limit_inr)
        if req.spend_within_window_inr is not None:
            ctx["spend_within_window_inr"] = str(req.spend_within_window_inr)
        if req.days_since_issuance is not None:
            ctx["days_since_issuance"] = req.days_since_issuance

    elif req.charge_type == ChargeType.RENEWAL_FEE:
        if req.annual_spend_inr is not None:
            ctx["annual_spend_inr"] = str(req.annual_spend_inr)
        if req.excluded_spend_inr is not None:
            ctx["excluded_spend_inr"] = str(req.excluded_spend_inr)
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category

    elif req.charge_type == ChargeType.ANNUAL_FEE_WAIVER:
        if req.annual_spend_inr is not None:
            ctx["annual_spend_inr"] = str(req.annual_spend_inr)
        else:
            missing.append("annual_spend_inr")
        if req.excluded_spend_inr is not None:
            ctx["excluded_spend_inr"] = str(req.excluded_spend_inr)
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category

    elif req.charge_type == ChargeType.LATE_PAYMENT_FEE:
        if req.outstanding_balance_inr is not None:
            ctx["statement_balance_inr"] = str(req.outstanding_balance_inr)
        else:
            missing.append("outstanding_balance_inr")
        if req.payment_amount_inr is not None:
            ctx["payment_amount_inr"] = str(req.payment_amount_inr)
        if req.minimum_amount_due_inr is not None:
            ctx["minimum_amount_due_inr"] = str(req.minimum_amount_due_inr)
        if req.missed_payment_cycles is not None:
            ctx["missed_payment_cycles"] = req.missed_payment_cycles
        if req.cycle_balances_inr is not None:
            ctx["cycle_balances_inr"] = ",".join(str(x) for x in req.cycle_balances_inr)
        if req.payment_due_date is not None:
            comp_date = req.payment_credit_date or req.fee_assessment_date
            if comp_date is not None:
                ctx["overdue_days"] = max(0, (comp_date - req.payment_due_date).days)

    elif req.charge_type == ChargeType.FOREX_DCC_FEE:
        if req.transaction_amount_inr is not None:
            ctx["foreign_tx_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")
        ctx["is_dcc_transaction"] = req.is_dcc_transaction

    elif req.charge_type == ChargeType.CASH_ADVANCE_FEE:
        if req.transaction_amount_inr is not None:
            ctx["cash_withdrawal_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")

    elif req.charge_type == ChargeType.CASHBACK_CAP_EXCLUSION:
        if req.transaction_amount_inr is not None:
            ctx["cashback_spend_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category
        if req.prior_period_cashback_inr is not None:
            ctx["prior_period_cashback_inr"] = str(req.prior_period_cashback_inr)

    elif req.charge_type == ChargeType.INTEREST_REVOLVING_CHARGE:
        if req.outstanding_balance_inr is not None:
            ctx["revolved_balance_inr"] = str(req.outstanding_balance_inr)
        else:
            missing.append("outstanding_balance_inr")
        if req.revolving_days is not None:
            ctx["days"] = req.revolving_days
        else:
            missing.append("revolving_days")
        if req.previous_cycle_paid_in_full is not None:
            ctx["previous_cycle_paid_in_full"] = req.previous_cycle_paid_in_full

    elif req.charge_type == ChargeType.DEBIT_AMC:
        if req.annual_spend_inr is not None:
            ctx["annual_spend_inr"] = str(req.annual_spend_inr)
        if req.monthly_average_balance_inr is not None:
            ctx["monthly_average_balance_inr"] = str(req.monthly_average_balance_inr)

    elif req.charge_type == ChargeType.ATM_WITHDRAWAL_FEE:
        if req.monthly_atm_tx_count is not None:
            ctx["monthly_atm_tx_count"] = req.monthly_atm_tx_count
        if req.transaction_amount_inr is not None:
            ctx["transaction_amount_inr"] = str(req.transaction_amount_inr)
        if req.atm_network_scope is not None:
            ctx["atm_network_scope"] = req.atm_network_scope
        if req.location_tier is not None:
            ctx["location_tier"] = req.location_tier

    elif req.charge_type == ChargeType.CARD_REPLACEMENT_FEE:
        pass

    return ctx, missing


def run_regulatory_assessment(
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    as_of: date | None,
    report_obj: CompilationReport | None,
    expected_compared_val: Decimal | None,
) -> list[RegulatoryFinding]:
    """Attach curated RBI Master Direction regulatory findings when requested."""
    if not req.include_regulatory_assessment:
        return []
    reg_req = RegulatoryAssessmentRequest(
        product_id=vm_result.product_id or req.product_id,
        document_id=vm_result.matched_version.document_id if vm_result.matched_version else None,
        report_id=report_obj.report_id if report_obj else None,
        charge_type=req.charge_type,
        assessment_date=as_of,
        statement_date=req.statement_date,
        payment_due_date=req.payment_due_date,
        payment_credit_date=req.payment_credit_date,
        fee_assessment_date=req.fee_assessment_date,
        outstanding_balance_inr=req.outstanding_balance_inr,
        payment_amount_inr=req.payment_amount_inr,
        minimum_amount_due_inr=req.minimum_amount_due_inr,
        reported_charge_inr=req.reported_amount_inr,
        expected_charge_inr=expected_compared_val,
        notice_days_given=req.notice_days_given,
        days_since_card_issuance=req.days_since_issuance,
        interest_charged_on_unpaid_taxes_or_penalties=req.interest_charged_on_unpaid_taxes_or_penalties,
    )
    return assess_regulatory_rules(
        reg_req, report=report_obj, only_relevant_to_charge_type=True
    ).findings
