"""Pure Decimal evaluators for membership fee rules (joining, renewal, spend waivers).

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal

from backend.compiler.decimal_context import (
    HUNDRED,
    ZERO,
    abstain_result,
    ctx_decimal,
    ctx_str,
    matches_excluded_category,
    round_inr,
)
from backend.compiler.rule_selector import apply_gst, select_verified_rules
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    FinancialRule,
    JoiningFeeParams,
    RenewalFeeParams,
    RuleType,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)


def evaluate_joining_fee(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate first-year joining fee (flat or % of limit) with optional spend reversal."""
    p = rule.parameters
    assert isinstance(p, JoiningFeeParams)

    if p.reversal_spend_threshold_inr is not None:
        win_spend = ctx_decimal(req.context, "spend_within_window_inr")
        days_since = ctx_decimal(req.context, "days_since_issuance")
        if win_spend is not None:
            if win_spend < 0:
                return abstain_result(
                    req.rule_type,
                    "spend_within_window_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            within_window = True
            if p.reversal_window_days is not None and days_since is not None:
                if days_since < 0:
                    return abstain_result(
                        req.rule_type,
                        "days_since_issuance cannot be negative.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                    )
                within_window = days_since <= Decimal(p.reversal_window_days)
            if within_window and win_spend >= p.reversal_spend_threshold_inr:
                trace.append(
                    EvaluationTraceStep(
                        step="joining_fee_reversal",
                        formula=f"{win_spend} >= {p.reversal_spend_threshold_inr} within window",
                        value="0.00 (reversed/waived)",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

    if p.amount_inr is not None:
        base = p.amount_inr
        formula = "flat first-year joining fee"
    elif p.percent_of_limit is not None:
        limit_inr = ctx_decimal(req.context, "credit_limit_inr")
        if limit_inr is None:
            return abstain_result(
                req.rule_type,
                "Joining fee is percentage-based and requires credit_limit_inr.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=["credit_limit_inr"],
            )
        if limit_inr < 0:
            return abstain_result(
                req.rule_type,
                "credit_limit_inr cannot be negative.",
                as_of_date=req.as_of_date,
                rule=rule,
            )
        base = round_inr(limit_inr * p.percent_of_limit / HUNDRED)
        formula = f"{limit_inr} * {p.percent_of_limit}% / 100"
    else:
        return abstain_result(
            req.rule_type,
            "Joining fee rule lacks amount_inr and percent_of_limit.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    trace.append(
        EvaluationTraceStep(
            step="joining_fee_base",
            formula=formula,
            value=str(round_inr(base)),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(rule, report, req, base, p.gst_applicable, trace, waived=False)


def evaluate_renewal_fee(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate subsequent-year renewal fee, automatically checking any verified spend waiver."""
    p = rule.parameters
    assert isinstance(p, RenewalFeeParams)

    annual_spend = ctx_decimal(req.context, "annual_spend_inr")
    excluded_spend = ctx_decimal(req.context, "excluded_spend_inr") or ZERO
    if annual_spend is not None and annual_spend < 0:
        return abstain_result(
            req.rule_type,
            "annual_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    if excluded_spend < 0:
        return abstain_result(
            req.rule_type,
            "excluded_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    extra_ev: list[str] = []
    if annual_spend is not None:
        waiver_rules, _ = select_verified_rules(report, RuleType.ANNUAL_FEE_WAIVER, req.as_of_date)
        if len(waiver_rules) == 1 and isinstance(
            waiver_rules[0].parameters, AnnualFeeWaiverParams
        ):
            wr = waiver_rules[0]
            wp = wr.parameters
            assert isinstance(wp, AnnualFeeWaiverParams)
            extra_ev = [c.evidence_id for c in wr.citations]
            tx_cat = ctx_str(req.context, "transaction_category")
            excl_hit = matches_excluded_category(tx_cat, wp.excluded_categories)
            eligible = ZERO if excl_hit else max(ZERO, annual_spend - excluded_spend)
            waived = eligible >= wp.spend_threshold_inr
            trace.append(
                EvaluationTraceStep(
                    step="renewal_waiver_check",
                    formula=(
                        f"category {tx_cat!r} excluded ({excl_hit}) -> eligible 0.00"
                        if excl_hit
                        else f"eligible({annual_spend} - {excluded_spend} = {eligible}) >= {wp.spend_threshold_inr}"
                    ),
                    value=str(waived),
                    rule_id=wr.rule_id,
                    evidence_ids=extra_ev,
                )
            )
            if waived:
                return apply_gst(
                    rule,
                    report,
                    req,
                    ZERO,
                    p.gst_applicable,
                    trace,
                    waived=True,
                    extra_evidence_ids=extra_ev,
                )

    trace.append(
        EvaluationTraceStep(
            step="renewal_fee_base",
            formula="flat subsequent-year renewal fee",
            value=str(round_inr(p.amount_inr)),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(
        rule,
        report,
        req,
        p.amount_inr,
        p.gst_applicable,
        trace,
        waived=False,
        extra_evidence_ids=extra_ev,
    )


def evaluate_annual_fee_waiver(
    rule: FinancialRule,
    _report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate spend-threshold eligibility for an annual fee waiver."""
    p = rule.parameters
    assert isinstance(p, AnnualFeeWaiverParams)

    spend = ctx_decimal(req.context, "annual_spend_inr")
    if spend is None:
        return abstain_result(
            req.rule_type,
            "Missing annual_spend_inr to evaluate annual fee waiver.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["annual_spend_inr"],
        )
    if spend < 0:
        return abstain_result(
            req.rule_type,
            "annual_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    excluded_spend = ctx_decimal(req.context, "excluded_spend_inr") or ZERO
    if excluded_spend < 0:
        return abstain_result(
            req.rule_type,
            "excluded_spend_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    tx_cat = ctx_str(req.context, "transaction_category")
    excl_hit = matches_excluded_category(tx_cat, p.excluded_categories)
    if excl_hit is not None:
        eligible = ZERO
        formula = (
            f"category {tx_cat!r} excluded by {excl_hit!r} -> "
            f"eligible_spend=0.00 < {p.spend_threshold_inr}"
        )
    else:
        eligible = max(ZERO, spend - excluded_spend)
        formula = (
            f"({spend} - {excluded_spend}) = {eligible} >= {p.spend_threshold_inr}"
            if excluded_spend > 0
            else f"{spend} >= {p.spend_threshold_inr}"
        )

    waived = eligible >= p.spend_threshold_inr
    trace.append(
        EvaluationTraceStep(
            step="waiver_check",
            formula=formula,
            value=str(waived),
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
        base_amount_inr=ZERO if waived else None,
        gst_amount_inr=ZERO if waived else None,
        total_amount_inr=ZERO if waived else None,
        waived=waived,
        trace=trace,
    )
