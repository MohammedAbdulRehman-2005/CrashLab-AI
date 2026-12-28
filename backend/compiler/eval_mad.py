"""Pure Decimal evaluator for Minimum Amount Due (MAD) rules.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal, localcontext

from backend.compiler.decimal_context import (
    EvalContext,
    HUNDRED,
    ZERO,
    abstain_result,
    ctx_decimal,
    round_inr,
)
from backend.schemas.rules import FinancialRule, MinimumAmountDueParams
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)


def compute_mad_from_params(
    p: MinimumAmountDueParams,
    retail_balance: Decimal,
    context: EvalContext,
) -> tuple[Decimal, str]:
    """Compute exact Minimum Amount Due from verified formula parameters."""
    with localcontext() as ctx:
        ctx.prec = 28
        pct_part = (
            retail_balance * p.percent_of_retail_due / HUNDRED
            if p.percent_of_retail_due is not None
            else ZERO
        )
        floor_part = p.flat_floor_inr if p.flat_floor_inr is not None else ZERO
        base_mad = min(retail_balance, max(pct_part, floor_part))
        formula_parts = [
            f"min({retail_balance}, max({retail_balance} * {p.percent_of_retail_due or 0}%, {floor_part}))"
        ]
        additions = ZERO
        for flag, key, label in (
            (p.include_full_emi, "emi_amount_inr", "EMI"),
            (p.include_full_fees_and_charges, "fees_and_charges_inr", "fees"),
            (p.include_full_gst, "gst_due_inr", "GST"),
            (p.include_overlimit_amount, "overlimit_amount_inr", "overlimit"),
        ):
            if flag:
                val = ctx_decimal(context, key)
                if val is not None and val > 0:
                    additions += val
                    formula_parts.append(f"+ {label}({val})")
        return round_inr(base_mad + additions), " ".join(formula_parts)


def evaluate_minimum_amount_due(
    rule: FinancialRule,
    _report: CompilationReport,
    req: EvaluationRequest,
    trace: list[EvaluationTraceStep],
    ev_ids: list[str],
) -> EvaluationResult:
    """Evaluate contractual Minimum Amount Due (MAD)."""
    p = rule.parameters
    assert isinstance(p, MinimumAmountDueParams)

    retail = ctx_decimal(req.context, "statement_balance_inr")
    if retail is None:
        return abstain_result(
            req.rule_type,
            "Missing statement_balance_inr for Minimum Amount Due calculation.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["statement_balance_inr"],
        )
    if retail < 0:
        return abstain_result(
            req.rule_type,
            "statement_balance_inr cannot be negative.",
            as_of_date=req.as_of_date,
            rule=rule,
        )
    mad, mad_formula = compute_mad_from_params(p, retail, req.context)
    trace.append(
        EvaluationTraceStep(
            step="mad_base",
            formula=mad_formula,
            value=str(mad),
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
        base_amount_inr=mad,
        total_amount_inr=mad,
        trace=trace,
    )
