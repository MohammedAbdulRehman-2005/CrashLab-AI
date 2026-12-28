"""Pure Decimal evaluator for late payment fee slabs, grace periods, and partial/multi-cycle payments.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal

from backend.compiler.decimal_context import (
    ZERO,
    abstain_result,
    ctx_decimal,
    ctx_str,
    parse_decimal_list,
    round_inr,
)
from backend.compiler.eval_mad import compute_mad_from_params
from backend.compiler.rule_selector import apply_gst, select_verified_rules
from backend.compiler.slab_matcher import match_late_fee_slab
from backend.schemas.rules import (
    FinancialRule,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RuleType,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationTraceStep,
)


def _waive_late_fee(
    rule: FinancialRule,
    p: LateFeeSlabParams,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
    *,
    step: str,
    formula: str,
    value: str,
    extra_ev: list[str] | None = None,
) -> EvaluationResult:
    trace.append(
        EvaluationTraceStep(
            step=step, formula=formula, value=value, rule_id=rule.rule_id, evidence_ids=ev_ids
        )
    )
    return apply_gst(
        rule, report, req, ZERO, p.gst_applicable, trace, waived=True, extra_evidence_ids=extra_ev
    )


def _evaluate_multi_cycle_late_fee(
    rule: FinancialRule,
    p: LateFeeSlabParams,
    report: CompilationReport,
    req: EvaluationRequest,
    missed_cycles: Decimal,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    cycle_bals = parse_decimal_list(ctx_str(req.context, "cycle_balances_inr"))
    if cycle_bals is None or len(cycle_bals) != int(missed_cycles):
        return abstain_result(
            req.rule_type,
            (
                f"Multi-cycle missed payment ({int(missed_cycles)} cycles) requires exact "
                "per-cycle balances in cycle_balances_inr; refusing to assume subsequent balances."
            ),
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["cycle_balances_inr"],
        )
    total_base = ZERO
    for idx, c_bal in enumerate(cycle_bals, start=1):
        if c_bal < 0:
            return abstain_result(
                req.rule_type,
                f"Cycle {idx} balance ({c_bal}) cannot be negative.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
        c_fee, c_formula, c_err = match_late_fee_slab(p, c_bal)
        if c_err is not None or c_fee is None:
            return abstain_result(
                req.rule_type,
                c_err or "Cycle slab evaluation failed.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
        total_base += c_fee
        trace.append(
            EvaluationTraceStep(
                step=f"cycle_{idx}_late_fee_slab",
                formula=f"balance={c_bal}: {c_formula}",
                value=str(c_fee),
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
    return apply_gst(rule, report, req, total_base, p.gst_applicable, trace, waived=(total_base == ZERO))


def _resolve_partial_payment(
    rule: FinancialRule,
    p: LateFeeSlabParams,
    report: CompilationReport,
    req: EvaluationRequest,
    bal: Decimal,
    payment_amt: Decimal,
    overdue_days: Decimal | None,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> tuple[Decimal | None, list[str], EvaluationResult | None]:
    if payment_amt < 0:
        return None, [], abstain_result(
            req.rule_type, "payment_amount_inr cannot be negative.", as_of_date=req.as_of_date, rule=rule
        )
    paid_in_grace = (
        overdue_days is None
        or overdue_days == 0
        or (p.grace_days is not None and overdue_days <= Decimal(p.grace_days))
    )
    if payment_amt >= bal and paid_in_grace:
        return None, [], _waive_late_fee(
            rule, p, report, req, trace, ev_ids,
            step="payment_check",
            formula=f"payment({payment_amt}) >= statement_balance({bal})",
            value="0.00 (paid in full)",
        )

    extra_ev: list[str] = []
    if ZERO < payment_amt < bal:
        mad_inr = ctx_decimal(req.context, "minimum_amount_due_inr")
        if mad_inr is not None and mad_inr < 0:
            return None, [], abstain_result(
                req.rule_type,
                "minimum_amount_due_inr cannot be negative.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
        if mad_inr is None:
            mad_rules, _ = select_verified_rules(report, RuleType.MINIMUM_AMOUNT_DUE, req.as_of_date)
            if len(mad_rules) == 1 and isinstance(mad_rules[0].parameters, MinimumAmountDueParams):
                mr = mad_rules[0]
                assert isinstance(mr.parameters, MinimumAmountDueParams)
                mad_inr, mad_formula = compute_mad_from_params(mr.parameters, bal, req.context)
                extra_ev = [c.evidence_id for c in mr.citations]
                trace.append(
                    EvaluationTraceStep(
                        step="mad_lookup",
                        formula=mad_formula,
                        value=str(mad_inr),
                        rule_id=mr.rule_id,
                        evidence_ids=extra_ev,
                    )
                )
        if mad_inr is None:
            return None, extra_ev, abstain_result(
                req.rule_type,
                (
                    "Partial payment supplied, but minimum_amount_due_inr is missing and "
                    "no verified minimum_amount_due rule exists in this contract."
                ),
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["minimum_amount_due_inr"],
                trace=trace,
            )
        if payment_amt >= mad_inr and paid_in_grace:
            return None, extra_ev, _waive_late_fee(
                rule, p, report, req, trace, ev_ids,
                step="partial_payment_mad_satisfied",
                formula=f"payment({payment_amt}) >= MAD({mad_inr})",
                value="0.00 (MAD met; revolving interest may still apply)",
                extra_ev=extra_ev,
            )
        effective_bal = round_inr(max(ZERO, bal - payment_amt))
        trace.append(
            EvaluationTraceStep(
                step="adjusted_outstanding_balance",
                formula=f"statement_balance({bal}) - partial_payment({payment_amt})",
                value=str(effective_bal),
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return effective_bal, extra_ev, None

    return bal, extra_ev, None


def evaluate_late_fee_slab(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate late payment fee across slab boundaries, grace periods, partial & multi-cycle payments."""
    p = rule.parameters
    assert isinstance(p, LateFeeSlabParams)

    bal = ctx_decimal(req.context, "statement_balance_inr")
    if bal is None:
        return abstain_result(
            req.rule_type,
            "Missing statement_balance_inr to select late fee slab.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["statement_balance_inr"],
        )
    if bal < 0:
        return abstain_result(
            req.rule_type, "statement_balance_inr cannot be negative.", as_of_date=req.as_of_date, rule=rule
        )

    overdue_days = ctx_decimal(req.context, "overdue_days")
    if overdue_days is not None:
        if overdue_days < 0:
            return abstain_result(
                req.rule_type, "overdue_days cannot be negative.", as_of_date=req.as_of_date, rule=rule
            )
        if overdue_days == 0:
            return _waive_late_fee(
                rule, p, report, req, trace, ev_ids,
                step="overdue_check",
                formula="overdue_days == 0 (paid on or before due date)",
                value="0.00",
            )
        if p.grace_days is not None and overdue_days <= Decimal(p.grace_days):
            return _waive_late_fee(
                rule, p, report, req, trace, ev_ids,
                step="grace_period_check",
                formula=f"overdue_days({overdue_days}) <= grace_days({p.grace_days})",
                value="0.00 (within grace period)",
            )

    missed_cycles = ctx_decimal(req.context, "missed_payment_cycles")
    if missed_cycles is not None:
        if missed_cycles < 0 or missed_cycles != int(missed_cycles):
            return abstain_result(
                req.rule_type,
                "missed_payment_cycles must be a non-negative integer.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
        if missed_cycles == 0:
            return _waive_late_fee(
                rule, p, report, req, trace, ev_ids,
                step="missed_cycles_check",
                formula="missed_payment_cycles == 0",
                value="0.00",
            )
        if missed_cycles > 1:
            return _evaluate_multi_cycle_late_fee(rule, p, report, req, missed_cycles, trace, ev_ids)

    effective_bal = bal
    extra_ev: list[str] = []
    payment_amt = ctx_decimal(req.context, "payment_amount_inr")
    if payment_amt is not None:
        resolved_bal, extra_ev, early_res = _resolve_partial_payment(
            rule, p, report, req, bal, payment_amt, overdue_days, trace, ev_ids
        )
        if early_res is not None:
            return early_res
        assert resolved_bal is not None
        effective_bal = resolved_bal

    base, formula, slab_err = match_late_fee_slab(p, effective_bal)
    if slab_err is not None or base is None or formula is None:
        return abstain_result(
            req.rule_type,
            slab_err or "Failed to match late fee slab.",
            as_of_date=req.as_of_date,
            rule=rule,
            trace=trace,
        )

    trace.append(
        EvaluationTraceStep(
            step="late_fee_slab_match",
            formula=formula,
            value=str(base),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(
        rule, report, req, base, p.gst_applicable, trace, waived=(base == ZERO), extra_evidence_ids=extra_ev
    )
