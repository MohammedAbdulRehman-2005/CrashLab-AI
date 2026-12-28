"""Exact Decimal primitives, context parsing, and closed condition AST evaluator.

PURE PYTHON — ZERO eval(), exec(), compile(), or binary float arithmetic.
All monetary and rate math uses exact Python Decimal (precision 28) rounded to
2 decimal places (INR paise) with ROUND_HALF_UP.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from backend.schemas.charge_verification import RoundingPolicy
from backend.schemas.rules import (
    AllOfCondition,
    AnyOfCondition,
    CompareOp,
    ConditionNode,
    FinancialRule,
    MetricComparison,
    NotCondition,
    RuleType,
)
from backend.schemas.verification import (
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)

PAISE = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
DAYS_IN_YEAR = Decimal("365")
MONTHS_IN_YEAR = Decimal("12")
ROUNDING_POLICY = RoundingPolicy()

EvalContext = dict[str, str | int | bool | None]


def round_inr(val: Decimal) -> Decimal:
    """Round an exact Decimal to 2 decimal places (INR paise) via ROUND_HALF_UP."""
    with localcontext() as ctx:
        ctx.prec = 28
        return val.quantize(PAISE, rounding=ROUND_HALF_UP)


_round_inr = round_inr


def ctx_decimal(context: EvalContext, key: str) -> Decimal | None:
    """Extract a finite Decimal from evaluation context, rejecting booleans."""
    raw = context.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        d = Decimal(str(raw).strip().replace(",", ""))
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def ctx_bool(context: EvalContext, key: str) -> bool | None:
    """Extract a boolean flag from evaluation context."""
    raw = context.get(key)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"true", "1", "yes"}:
            return True
        if low in {"false", "0", "no"}:
            return False
    return None


def ctx_str(context: EvalContext, key: str) -> str | None:
    """Extract a non-empty string value from evaluation context."""
    raw = context.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    return s if s else None


def parse_decimal_list(raw: str | None) -> list[Decimal] | None:
    """Parse a comma-separated sequence of finite Decimal numbers."""
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        return None
    out: list[Decimal] = []
    for part in parts:
        try:
            d = Decimal(part)
        except InvalidOperation:
            return None
        if not d.is_finite():
            return None
        out.append(d)
    return out


def matches_excluded_category(category: str | None, excluded: list[str]) -> str | None:
    """Return the first matching excluded category token, or None if eligible."""
    if not category or not excluded:
        return None
    norm_cat = category.strip().lower()
    for excl in excluded:
        norm_excl = excl.strip().lower()
        if not norm_excl:
            continue
        if norm_cat == norm_excl or norm_excl in norm_cat or norm_cat in norm_excl:
            return excl
    return None


def abstain_result(
    rule_type: RuleType,
    reason: str,
    *,
    as_of_date: date | None = None,
    rule: FinancialRule | None = None,
    missing_fields: list[str] | None = None,
    base_amount_inr: Decimal | None = None,
    trace: list[EvaluationTraceStep] | None = None,
) -> EvaluationResult:
    """Construct a strict ABSTAIN EvaluationResult with provenance and trace."""
    return EvaluationResult(
        status=EvaluationStatus.ABSTAIN,
        rule_type=rule_type,
        as_of_date=as_of_date,
        rule_id=rule.rule_id if rule else None,
        evidence_ids=[c.evidence_id for c in rule.citations] if rule else [],
        base_amount_inr=base_amount_inr,
        abstention_reason=reason,
        missing_fields=missing_fields or [],
        trace=trace or [],
    )


def evaluate_condition(
    node: ConditionNode,
    context: EvalContext,
) -> tuple[bool | None, list[str]]:
    """Evaluate a closed condition AST using exact Decimal comparisons only."""
    if isinstance(node, MetricComparison):
        val = ctx_decimal(context, node.metric.value)
        if val is None:
            return None, [node.metric.value]
        target = node.value
        if node.op == CompareOp.LT:
            return val < target, []
        if node.op == CompareOp.LTE:
            return val <= target, []
        if node.op == CompareOp.GT:
            return val > target, []
        if node.op == CompareOp.GTE:
            return val >= target, []
        if node.op == CompareOp.EQ:
            return val == target, []
        if node.op == CompareOp.NEQ:
            return val != target, []
        return None, [node.metric.value]

    if isinstance(node, NotCondition):
        sub, missing = evaluate_condition(node.clause, context)
        if sub is None:
            return None, missing
        return (not sub), []

    if isinstance(node, AllOfCondition):
        missing_all: list[str] = []
        any_unknown = False
        for clause in node.clauses:
            res, miss = evaluate_condition(clause, context)
            if res is False:
                return False, []
            if res is None:
                any_unknown = True
                missing_all.extend(miss)
        return (None, sorted(set(missing_all))) if any_unknown else (True, [])

    if isinstance(node, AnyOfCondition):
        missing_all = []
        any_unknown = False
        for clause in node.clauses:
            res, miss = evaluate_condition(clause, context)
            if res is True:
                return True, []
            if res is None:
                any_unknown = True
                missing_all.extend(miss)
        return (None, sorted(set(missing_all))) if any_unknown else (False, [])

    return None, []
