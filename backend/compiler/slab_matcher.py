"""Exact Decimal fee-slab boundary matcher shared by late-fee evaluation and repayment simulation.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

import re
from decimal import Decimal, localcontext
from typing import Any

from backend.compiler.decimal_context import HUNDRED, ZERO, round_inr
from backend.schemas.rules import AtmWithdrawalFeeParams, FinancialRule, LateFeeSlabParams
from backend.schemas.verification import EvaluationResult

_SLAB_FORMULA_RE = re.compile(r"slab\s*[\[\(]\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*([^\]\)]+?)\s*[\]\)]")


def match_late_fee_slab(
    p: LateFeeSlabParams, balance_inr: Decimal
) -> tuple[Decimal | None, str | None, str | None]:
    """Match a non-negative balance against verified slabs, returning (fee, formula, error)."""
    matched_slab = None
    for slab in p.slabs:
        lo_ok = (
            balance_inr >= slab.min_amount_inr
            if slab.min_inclusive
            else balance_inr > slab.min_amount_inr
        )
        hi_ok = (
            True
            if slab.max_amount_inr is None
            else (
                balance_inr <= slab.max_amount_inr
                if slab.max_inclusive
                else balance_inr < slab.max_amount_inr
            )
        )
        if lo_ok and hi_ok:
            matched_slab = slab
            break

    if matched_slab is None:
        if balance_inr == ZERO:
            return ZERO, "zero balance -> no late payment fee", None
        return None, None, f"Balance {balance_inr} INR does not fall into any verified late fee slab."

    with localcontext() as ctx:
        ctx.prec = 28
        if matched_slab.fee_amount_inr is not None:
            lo_b = "[" if matched_slab.min_inclusive else "("
            hi_b = "]" if matched_slab.max_inclusive else ")"
            hi_txt = (
                str(matched_slab.max_amount_inr) if matched_slab.max_amount_inr is not None else "∞"
            )
            return (
                round_inr(matched_slab.fee_amount_inr),
                f"slab {lo_b}{matched_slab.min_amount_inr}, {hi_txt}{hi_b} flat fee",
                None,
            )
        if matched_slab.fee_percent is not None:
            raw_fee = balance_inr * matched_slab.fee_percent / HUNDRED
            if matched_slab.min_fee_inr is not None and raw_fee < matched_slab.min_fee_inr:
                raw_fee = matched_slab.min_fee_inr
            if matched_slab.max_fee_inr is not None and raw_fee > matched_slab.max_fee_inr:
                raw_fee = matched_slab.max_fee_inr
            return (
                round_inr(raw_fee),
                f"{balance_inr} * {matched_slab.fee_percent}% / 100 (bounded)",
                None,
            )
    return None, None, "Matched slab lacks fee amount or percentage."


def extract_matched_slab_hint(
    rule: FinancialRule, eval_res: EvaluationResult | None
) -> dict[str, Any] | None:
    """Extract matched slab/tier target parameters from an EvaluationResult for exact row cropping."""
    if eval_res is None:
        return None
    p = rule.parameters
    if isinstance(p, LateFeeSlabParams):
        matched = None
        for step in reversed(eval_res.trace):
            if step.rule_id != rule.rule_id:
                continue
            m = _SLAB_FORMULA_RE.search(step.formula)
            if not m:
                continue
            lo_str = m.group(1).strip()
            hi_raw = m.group(2).strip()
            hi_str = None if hi_raw in {"∞", "inf", "None", ""} else hi_raw
            for s in p.slabs:
                if str(s.min_amount_inr) == lo_str and (
                    (hi_str is None and s.max_amount_inr is None)
                    or (hi_str is not None and s.max_amount_inr is not None and str(s.max_amount_inr) == hi_str)
                ):
                    matched = s
                    break
            if matched is not None:
                break
        if matched is None and eval_res.base_amount_inr is not None:
            by_fee = [
                s for s in p.slabs
                if s.fee_amount_inr is not None and round_inr(s.fee_amount_inr) == eval_res.base_amount_inr
            ]
            if len(by_fee) == 1:
                matched = by_fee[0]
        if matched is None:
            return None
        return {
            "slab_min": str(matched.min_amount_inr),
            "slab_max": str(matched.max_amount_inr) if matched.max_amount_inr is not None else None,
            "fee_amount": (
                str(matched.fee_amount_inr)
                if matched.fee_amount_inr is not None
                else (str(eval_res.base_amount_inr) if eval_res.base_amount_inr is not None else None)
            ),
            "fee_percent": str(matched.fee_percent) if matched.fee_percent is not None else None,
        }

    if isinstance(p, AtmWithdrawalFeeParams):
        if p.free_transactions_per_month is None and p.fee_per_transaction_inr is None and p.fee_percent is None:
            return None
        return {
            "free_tx_limit": p.free_transactions_per_month,
            "fee_amount": str(p.fee_per_transaction_inr) if p.fee_per_transaction_inr is not None else None,
            "fee_percent": str(p.fee_percent) if p.fee_percent is not None else None,
        }

    return None
