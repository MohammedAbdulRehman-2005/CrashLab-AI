"""Exact Decimal fee-slab boundary matcher shared by late-fee evaluation and repayment simulation.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal, localcontext

from backend.compiler.decimal_context import HUNDRED, ZERO, round_inr
from backend.schemas.rules import LateFeeSlabParams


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
