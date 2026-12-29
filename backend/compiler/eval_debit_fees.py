"""Pure Decimal evaluators for Debit Card AMC, ATM withdrawal, and card replacement fees.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
100% issuer-agnostic: executes strictly from verified contractual parameters.
"""

from __future__ import annotations

from decimal import Decimal

from backend.compiler.decimal_context import (
    HUNDRED,
    ZERO,
    abstain_result,
    ctx_decimal,
    round_inr,
)
from backend.compiler.rule_selector import apply_gst
from backend.schemas.rules import (
    AtmWithdrawalFeeParams,
    CardReplacementFeeParams,
    DebitAmcParams,
    FinancialRule,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationTraceStep,
)


def evaluate_debit_amc(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate debit card Annual Maintenance / Issuance Fee with optional spend/MAB waivers."""
    p = rule.parameters
    assert isinstance(p, DebitAmcParams)

    annual_spend = ctx_decimal(req.context, "annual_spend_inr")
    if annual_spend is not None and annual_spend < ZERO:
        return abstain_result(
            req.rule_type,
            "annual_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    mab = ctx_decimal(req.context, "monthly_average_balance_inr")
    if mab is not None and mab < ZERO:
        return abstain_result(
            req.rule_type,
            "monthly_average_balance_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    if (
        p.waiver_spend_threshold_inr is not None
        and annual_spend is not None
        and annual_spend >= p.waiver_spend_threshold_inr
    ):
        trace.append(
            EvaluationTraceStep(
                step="debit_amc_spend_waiver",
                formula=f"annual_spend({annual_spend}) >= threshold({p.waiver_spend_threshold_inr})",
                value="0.00 (waived)",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

    if (
        p.waiver_mab_threshold_inr is not None
        and mab is not None
        and mab >= p.waiver_mab_threshold_inr
    ):
        trace.append(
            EvaluationTraceStep(
                step="debit_amc_mab_waiver",
                formula=f"monthly_average_balance({mab}) >= threshold({p.waiver_mab_threshold_inr})",
                value="0.00 (waived)",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

    base = round_inr(p.amount_inr)
    trace.append(
        EvaluationTraceStep(
            step="debit_amc_base",
            formula=f"debit annual maintenance fee ({p.billing_cycle_months}m cycle)",
            value=str(base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(rule, report, req, base, p.gst_applicable, trace, waived=(base == ZERO))


def evaluate_atm_withdrawal_fee(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate ATM withdrawal fee respecting free monthly count, flat fee, and/or percent fee."""
    p = rule.parameters
    assert isinstance(p, AtmWithdrawalFeeParams)

    tx_count_dec = ctx_decimal(req.context, "monthly_atm_tx_count")
    tx_amt = ctx_decimal(req.context, "transaction_amount_inr")

    if tx_count_dec is not None:
        if tx_count_dec < ZERO or tx_count_dec != int(tx_count_dec):
            return abstain_result(
                req.rule_type,
                "monthly_atm_tx_count must be a non-negative integer.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
    if tx_amt is not None and tx_amt < ZERO:
        return abstain_result(
            req.rule_type,
            "transaction_amount_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    if p.free_transactions_per_month is not None:
        if tx_count_dec is None:
            return abstain_result(
                req.rule_type,
                "Missing monthly_atm_tx_count to evaluate ATM free-transaction allowance.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["monthly_atm_tx_count"],
            )
        tx_count = int(tx_count_dec)
        if tx_count <= p.free_transactions_per_month:
            trace.append(
                EvaluationTraceStep(
                    step="atm_free_limit_check",
                    formula=f"monthly_atm_tx_count({tx_count}) <= free_limit({p.free_transactions_per_month})",
                    value="0.00 (within free monthly allowance)",
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)
        billable_tx = tx_count - p.free_transactions_per_month
        trace.append(
            EvaluationTraceStep(
                step="atm_billable_tx_count",
                formula=f"monthly_atm_tx_count({tx_count}) - free_limit({p.free_transactions_per_month})",
                value=str(billable_tx),
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
    else:
        if tx_count_dec is not None:
            billable_tx = int(tx_count_dec)
            if billable_tx == 0:
                trace.append(
                    EvaluationTraceStep(
                        step="atm_zero_tx",
                        formula="monthly_atm_tx_count == 0",
                        value="0.00",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)
        elif tx_amt is not None:
            billable_tx = 1
        else:
            return abstain_result(
                req.rule_type,
                "Missing monthly_atm_tx_count or transaction_amount_inr to evaluate ATM withdrawal fee.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["monthly_atm_tx_count"],
            )

    if p.fee_per_transaction_inr is not None and p.fee_percent is None:
        base = round_inr(Decimal(billable_tx) * p.fee_per_transaction_inr)
        formula = (
            f"{billable_tx} * {p.fee_per_transaction_inr} "
            f"[scope={p.atm_network_scope}, tier={p.location_tier}]"
        )
    elif p.fee_percent is not None:
        if tx_amt is None:
            return abstain_result(
                req.rule_type,
                "ATM fee clause includes a percentage component and requires transaction_amount_inr.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["transaction_amount_inr"],
            )
        flat_part = (
            Decimal(billable_tx) * p.fee_per_transaction_inr
            if p.fee_per_transaction_inr is not None
            else ZERO
        )
        pct_part = tx_amt * p.fee_percent / HUNDRED
        raw_base = flat_part + pct_part
        if p.min_fee_inr is not None and raw_base < p.min_fee_inr:
            raw_base = p.min_fee_inr
        if p.max_fee_inr is not None and raw_base > p.max_fee_inr:
            raw_base = p.max_fee_inr
        base = round_inr(raw_base)
        formula = f"flat({flat_part}) + ({tx_amt} * {p.fee_percent}% / 100) [bounded]"
    else:
        return abstain_result(
            req.rule_type,
            "Verified ATM withdrawal rule lacks fee_per_transaction_inr and fee_percent.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    trace.append(
        EvaluationTraceStep(
            step="atm_withdrawal_fee_base",
            formula=formula,
            value=str(base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(
        rule,
        report,
        req,
        base,
        p.gst_applicable,
        trace,
        rate_percent=p.fee_percent,
        waived=(base == ZERO),
    )


def evaluate_card_replacement_fee(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate physical card replacement / re-issuance fee plus applicable GST."""
    p = rule.parameters
    assert isinstance(p, CardReplacementFeeParams)

    base = round_inr(p.amount_inr)
    trace.append(
        EvaluationTraceStep(
            step="card_replacement_fee_base",
            formula="flat physical card replacement / re-issuance fee",
            value=str(base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(rule, report, req, base, p.gst_applicable, trace, waived=(base == ZERO))
