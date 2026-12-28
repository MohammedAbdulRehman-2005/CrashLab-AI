"""Pure Decimal evaluators for revolving interest/finance charges and standalone tax rules.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal

from backend.compiler.decimal_context import (
    DAYS_IN_YEAR,
    HUNDRED,
    MONTHS_IN_YEAR,
    ZERO,
    abstain_result,
    ctx_bool,
    ctx_decimal,
    round_inr,
)
from backend.compiler.rule_selector import apply_gst
from backend.schemas.rules import (
    FinancialRule,
    InterestMethod,
    InterestRateParams,
    TaxRuleParams,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)


def evaluate_interest_rate(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate daily revolving finance charges with explicit methodology & grace checks."""
    p = rule.parameters
    assert isinstance(p, InterestRateParams)

    bal = ctx_decimal(req.context, "revolved_balance_inr")
    days = ctx_decimal(req.context, "days")
    if bal is None or days is None:
        missing = [k for k, v in (("revolved_balance_inr", bal), ("days", days)) if v is None]
        return abstain_result(
            req.rule_type,
            "Missing revolved_balance_inr or days for interest computation.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=missing,
        )
    if bal < 0 or days < 0:
        return abstain_result(
            req.rule_type,
            "revolved_balance_inr and days must be non-negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    if p.methodology == InterestMethod.UNSPECIFIED:
        return abstain_result(
            req.rule_type,
            (
                "Interest calculation methodology is unspecified in the verified contract; "
                "refusing to assume a billing methodology."
            ),
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["interest_methodology"],
        )
    if bal == 0 or days == 0:
        trace.append(
            EvaluationTraceStep(
                step="finance_charge",
                formula="zero balance or zero days -> 0.00",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(rule, report, req, ZERO, True, trace, waived=True)

    prev_paid_full = ctx_bool(req.context, "previous_cycle_paid_in_full")
    is_cash = ctx_bool(req.context, "is_cash_advance") or False
    if (
        prev_paid_full is True
        and not is_cash
        and p.interest_free_max_days is not None
        and days <= Decimal(p.interest_free_max_days)
    ):
        trace.append(
            EvaluationTraceStep(
                step="interest_free_grace_check",
                formula=(
                    f"previous_cycle_paid_in_full=True and days({days}) <= "
                    f"max_grace({p.interest_free_max_days})"
                ),
                value="0.00 (within interest-free period)",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return apply_gst(rule, report, req, ZERO, True, trace, waived=True)

    if p.annual_apr_percent is not None:
        daily_rate = p.annual_apr_percent / HUNDRED / DAYS_IN_YEAR
        formula = f"{bal} * ({p.annual_apr_percent}% / 365) * {days} [{p.methodology.value}]"
        rate_out = p.annual_apr_percent
    elif p.monthly_rate_percent is not None:
        annualized = p.monthly_rate_percent * MONTHS_IN_YEAR
        daily_rate = annualized / HUNDRED / DAYS_IN_YEAR
        formula = f"{bal} * ({p.monthly_rate_percent}% * 12 / 365) * {days} [{p.methodology.value}]"
        rate_out = p.monthly_rate_percent
    else:
        return abstain_result(
            req.rule_type,
            "No interest rate defined in verified contract.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    interest = round_inr(bal * daily_rate * days)
    trace.append(
        EvaluationTraceStep(
            step="finance_charge",
            formula=formula,
            value=str(interest),
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
        )
    )
    return apply_gst(rule, report, req, interest, True, trace, rate_percent=rate_out, waived=False)


def evaluate_tax_rule(
    rule: FinancialRule,
    _report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate a standalone verified tax / GST rule."""
    p = rule.parameters
    assert isinstance(p, TaxRuleParams)

    amt = ctx_decimal(req.context, "taxable_amount_inr")
    if amt is None:
        return abstain_result(
            req.rule_type,
            "Missing taxable_amount_inr.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["taxable_amount_inr"],
        )
    if amt < 0:
        return abstain_result(
            req.rule_type,
            "taxable_amount_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    tax = round_inr(amt * p.rate_percent / HUNDRED)
    trace.append(
        EvaluationTraceStep(
            step="tax",
            formula=f"{amt} * {p.rate_percent}% / 100",
            value=str(tax),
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
        base_amount_inr=round_inr(amt),
        gst_amount_inr=tax,
        total_amount_inr=round_inr(amt + tax),
        rate_percent=p.rate_percent,
        trace=trace,
    )
