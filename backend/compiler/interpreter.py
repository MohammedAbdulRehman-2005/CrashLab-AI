"""Pure deterministic Python Decimal interpreter facade for verified financial rules.

ZERO eval(), exec(), compile(), subprocess, or dynamic expressions.
ZERO binary float arithmetic: all monetary and rate calculations use exact Python
Decimal (precision 28) rounded to 2 decimal places (INR paise) with ROUND_HALF_UP.

Dispatches each verified rule to its dedicated single-responsibility evaluator and
re-exports all public interpreter symbols for full backward compatibility.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import localcontext

from backend.compiler.decimal_context import (
    DAYS_IN_YEAR,
    HUNDRED,
    MONTHS_IN_YEAR,
    PAISE,
    ROUNDING_POLICY,
    ZERO,
    _round_inr,
    abstain_result,
    evaluate_condition,
    round_inr,
)
from backend.compiler.eval_cross_border_and_rewards import (
    evaluate_cash_advance,
    evaluate_cashback_limit,
    evaluate_foreign_transaction,
)
from backend.compiler.eval_debit_fees import (
    evaluate_atm_withdrawal_fee,
    evaluate_card_replacement_fee,
    evaluate_debit_amc,
)
from backend.compiler.eval_interest_and_tax import (
    evaluate_interest_rate,
    evaluate_tax_rule,
)
from backend.compiler.eval_late_fee import evaluate_late_fee_slab
from backend.compiler.eval_mad import evaluate_minimum_amount_due
from backend.compiler.eval_membership_fees import (
    evaluate_annual_fee_waiver,
    evaluate_joining_fee,
    evaluate_renewal_fee,
)
from backend.compiler.repayment_simulator import simulate_revolving_repayment
from backend.compiler.rule_selector import (
    disambiguate_candidate_rules,
    select_verified_rules,
)
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    AtmWithdrawalFeeParams,
    CardReplacementFeeParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    DebitAmcParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleParams,
    TaxRuleParams,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)

__all__ = [
    "DAYS_IN_YEAR",
    "HUNDRED",
    "MONTHS_IN_YEAR",
    "PAISE",
    "ROUNDING_POLICY",
    "ZERO",
    "_round_inr",
    "evaluate_condition",
    "evaluate_rule",
    "round_inr",
    "simulate_revolving_repayment",
]

RuleEvaluator = Callable[
    [
        FinancialRule,
        CompilationReport,
        EvaluationRequest,
        list[EvaluationTraceStep],
        list[str],
    ],
    EvaluationResult,
]

_EVALUATOR_DISPATCH: dict[type[RuleParams], RuleEvaluator] = {
    JoiningFeeParams: evaluate_joining_fee,
    RenewalFeeParams: evaluate_renewal_fee,
    AnnualFeeWaiverParams: evaluate_annual_fee_waiver,
    LateFeeSlabParams: evaluate_late_fee_slab,
    InterestRateParams: evaluate_interest_rate,
    CashAdvanceChargeParams: evaluate_cash_advance,
    ForeignTransactionFeeParams: evaluate_foreign_transaction,
    MinimumAmountDueParams: evaluate_minimum_amount_due,
    CashbackLimitParams: evaluate_cashback_limit,
    TaxRuleParams: evaluate_tax_rule,
    DebitAmcParams: evaluate_debit_amc,
    AtmWithdrawalFeeParams: evaluate_atm_withdrawal_fee,
    CardReplacementFeeParams: evaluate_card_replacement_fee,
}


def evaluate_rule(report: CompilationReport, req: EvaluationRequest) -> EvaluationResult:
    """Select the unique date-matched verified rule and execute deterministically."""
    candidates, err = select_verified_rules(report, req.rule_type, req.as_of_date)
    if err is not None:
        return abstain_result(req.rule_type, err, as_of_date=req.as_of_date)

    candidates, disambig_err, missing_fields = disambiguate_candidate_rules(candidates, req)
    if disambig_err is not None:
        return abstain_result(
            req.rule_type,
            disambig_err,
            as_of_date=req.as_of_date,
            missing_fields=missing_fields,
        )

    if len(candidates) > 1:
        return abstain_result(
            req.rule_type,
            f"Ambiguous rule match: {len(candidates)} verified {req.rule_type.value!r} rules match.",
            as_of_date=req.as_of_date,
        )

    rule = candidates[0]
    ev_ids = [c.evidence_id for c in rule.citations]
    trace: list[EvaluationTraceStep] = []

    if rule.condition is not None:
        cond_result, missing = evaluate_condition(rule.condition, req.context)
        if cond_result is None:
            return abstain_result(
                req.rule_type,
                "Missing context metric(s) required to evaluate rule condition.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=missing,
            )
        trace.append(
            EvaluationTraceStep(
                step="condition",
                formula=rule.condition.kind,
                value=str(cond_result),
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        if not cond_result:
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=ZERO,
                gst_amount_inr=ZERO,
                total_amount_inr=ZERO,
                waived=True,
                trace=trace,
            )

    evaluator = _EVALUATOR_DISPATCH.get(type(rule.parameters))
    if evaluator is None:
        return abstain_result(
            req.rule_type,
            f"Rule type {req.rule_type.value!r} is declarative and not directly executable as a charge.",
            as_of_date=req.as_of_date,
            rule=rule,
        )

    with localcontext() as ctx:
        ctx.prec = 28
        return evaluator(rule, report, req, trace, ev_ids)
