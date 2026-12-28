"""Pure Decimal evaluators for cash advance, foreign currency/DCC, and cashback rules.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from backend.compiler.decimal_context import (
    HUNDRED,
    ZERO,
    abstain_result,
    ctx_bool,
    ctx_decimal,
    ctx_str,
    matches_excluded_category,
    round_inr,
)
from backend.compiler.normalization import resolve_rule_subtype
from backend.compiler.rule_selector import apply_gst
from backend.schemas.rules import (
    CashAdvanceChargeParams,
    CashbackLimitParams,
    FinancialRule,
    ForeignTransactionFeeParams,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)


def evaluate_cash_advance(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate ATM cash withdrawal fee with min floor and optional max cap."""
    p = rule.parameters
    assert isinstance(p, CashAdvanceChargeParams)

    amt = ctx_decimal(req.context, "cash_withdrawal_inr")
    if amt is None:
        return abstain_result(
            req.rule_type,
            "Missing cash_withdrawal_inr.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["cash_withdrawal_inr"],
        )
    if amt < 0:
        return abstain_result(
            req.rule_type,
            "cash_withdrawal_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    if amt == 0:
        trace.append(
            EvaluationTraceStep(
                step="cash_advance_base",
                formula="zero withdrawal -> 0.00",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

    pct_fee = (amt * p.fee_percent / HUNDRED) if p.fee_percent is not None else ZERO
    base = max(pct_fee, p.min_fee_inr) if p.min_fee_inr is not None else pct_fee
    if p.max_fee_inr is not None and base > p.max_fee_inr:
        base = p.max_fee_inr
    rounded_base = round_inr(base)
    note = " (interest accrues from day 1)" if p.interest_from_day_one else ""
    trace.append(
        EvaluationTraceStep(
            step="cash_advance_base",
            formula=(
                f"max({p.min_fee_inr or 0}, {amt} * {p.fee_percent or 0}% / 100)"
                + (f" capped at {p.max_fee_inr}" if p.max_fee_inr is not None else "")
                + note
            ),
            value=str(rounded_base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(
        rule, report, req, rounded_base, p.gst_applicable, trace, rate_percent=p.fee_percent, waived=False
    )


def evaluate_foreign_transaction(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate foreign currency markup or Dynamic Currency Conversion (DCC) fee."""
    p = rule.parameters
    assert isinstance(p, ForeignTransactionFeeParams)

    amt = ctx_decimal(req.context, "foreign_tx_inr")
    if amt is None:
        return abstain_result(
            req.rule_type,
            "Missing foreign_tx_inr.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["foreign_tx_inr"],
        )
    if amt < 0:
        return abstain_result(
            req.rule_type,
            "foreign_tx_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    is_dcc = bool(ctx_bool(req.context, "is_dcc_transaction") or ctx_bool(req.context, "is_dcc"))
    if is_dcc:
        if p.dcc_markup_percent is not None:
            applied_rate = p.dcc_markup_percent
        elif resolve_rule_subtype(rule) == "dcc_markup":
            applied_rate = p.markup_percent
        else:
            return abstain_result(
                req.rule_type,
                (
                    "Dynamic Currency Conversion (DCC) fee requested, but no verified "
                    "dcc_markup_percent exists in this contract; refusing to assume DCC rate."
                ),
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["dcc_markup_percent"],
            )
        step_name = "dcc_markup_base"
    else:
        applied_rate = p.markup_percent
        step_name = "forex_markup_base"

    if amt == 0:
        trace.append(
            EvaluationTraceStep(
                step=step_name,
                formula="zero transaction amount -> 0.00",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(
            rule, report, req, ZERO, p.gst_applicable, trace, rate_percent=applied_rate, waived=True
        )

    base = round_inr(amt * applied_rate / HUNDRED)
    trace.append(
        EvaluationTraceStep(
            step=step_name,
            formula=f"{amt} * {applied_rate}% / 100",
            value=str(base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(
        rule, report, req, base, p.gst_applicable, trace, rate_percent=applied_rate, waived=False
    )


def evaluate_cashback_limit(
    rule: FinancialRule,
    _report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate cashback credit respecting excluded categories, rate, and period cap."""
    p = rule.parameters
    assert isinstance(p, CashbackLimitParams)

    spend = ctx_decimal(req.context, "cashback_spend_inr")
    if spend is None or p.rate_percent is None:
        return abstain_result(
            req.rule_type,
            "Missing cashback_spend_inr or rule rate_percent.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["cashback_spend_inr"] if spend is None else ["rate_percent"],
        )
    if spend < 0:
        return abstain_result(
            req.rule_type,
            "cashback_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    prior_cb = ctx_decimal(req.context, "prior_period_cashback_inr") or ZERO
    if prior_cb < 0:
        return abstain_result(
            req.rule_type,
            "prior_period_cashback_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    tx_cat = ctx_str(req.context, "transaction_category")
    excl_hit = matches_excluded_category(tx_cat, p.excluded_categories)
    if excl_hit is not None:
        trace.append(
            EvaluationTraceStep(
                step="cashback_category_exclusion",
                formula=f"category {tx_cat!r} excluded by verified clause ({excl_hit!r})",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return EvaluationResult(
            status=EvaluationStatus.COMPUTED,
            rule_type=req.rule_type,
            as_of_date=req.as_of_date,
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
            base_amount_inr=ZERO,
            gst_amount_inr=ZERO,
            total_amount_inr=ZERO,
            rate_percent=ZERO,
            waived=True,
            trace=trace,
        )

    raw_earned = round_inr(spend * p.rate_percent / HUNDRED)
    earned = raw_earned
    cap_note = "uncapped"
    if p.cap_inr is not None:
        remaining_cap = max(ZERO, p.cap_inr - prior_cb)
        earned = min(raw_earned, remaining_cap)
        cap_note = f"remaining_cap=max(0, {p.cap_inr} - {prior_cb})={remaining_cap}"

    trace.append(
        EvaluationTraceStep(
            step="cashback",
            formula=f"min({spend} * {p.rate_percent}% / 100 = {raw_earned}, {cap_note})",
            value=str(round_inr(earned)),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return EvaluationResult(
        status=EvaluationStatus.COMPUTED,
        rule_type=req.rule_type,
        as_of_date=req.as_of_date,
        rule_id=rule.rule_id,
        evidence_ids=ev_ids,
        base_amount_inr=round_inr(earned),
        gst_amount_inr=ZERO,
        total_amount_inr=round_inr(earned),
        rate_percent=p.rate_percent,
        waived=False,
        trace=trace,
    )
