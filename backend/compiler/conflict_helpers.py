"""Compiled rule schema metadata and conflict-comparison helper predicates.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    DocumentApplicabilityParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleType,
    TaxRuleParams,
)

_PRE_REVISION_TOKENS: tuple[str, ...] = (
    "current charges",
    "current rate",
    "current fee",
    "existing charges",
    "existing rate",
    "prior to",
    "pre-revision",
    "old charges",
    "previous charges",
    "_current",
    "current_",
)
_REVISION_TOKENS: tuple[str, ...] = (
    "w.e.f",
    "wef ",
    "with effect from",
    "revised",
    "new changes",
    "charges w.e.f",
    "effective from",
    "effective ",
)
CONFLICT_DIMENSIONS: dict[RuleType, str] = {
    RuleType.JOINING_FEE: "joining_fee_amount_or_terms",
    RuleType.RENEWAL_FEE: "renewal_fee_amount_or_terms",
    RuleType.ANNUAL_FEE_WAIVER: "waiver_threshold_or_exclusions",
    RuleType.LATE_FEE_SLAB: "late_fee_slab_parameters",
    RuleType.INTEREST_RATE: "interest_rate_or_methodology",
    RuleType.MINIMUM_AMOUNT_DUE: "minimum_amount_due_formula",
    RuleType.CASH_ADVANCE_CHARGE: "cash_advance_fee_parameters",
    RuleType.FOREIGN_TRANSACTION_FEE: "forex_or_dcc_markup_percent",
    RuleType.CASHBACK_LIMIT: "cashback_rate_or_cap",
    RuleType.TAX_RULE: "tax_rate_percent",
    RuleType.DOCUMENT_APPLICABILITY: "effective_or_publication_dates",
}


def build_compiled_rule_schema(rule: FinancialRule | None) -> dict[str, Any] | None:
    """Return strict compiled Pydantic rule dump plus typed parameter JSON Schema metadata."""
    if rule is None:
        return None
    params_cls = type(rule.parameters)
    return {
        "schema_model": "FinancialRule",
        "parameters_model": params_cls.__name__,
        "rule_type": rule.rule_type.value,
        "verification_status": rule.verification_status.value,
        "rule_dump": rule.model_dump(mode="json"),
        "parameters_json_schema": params_cls.model_json_schema(),
    }


def is_undated_pre_revision_partition(r1: FinancialRule, r2: FinancialRule) -> bool:
    """Return True when an undated pre-revision clause is cleanly superseded by a dated revision."""
    ef1 = r1.effective_dates.effective_from
    ef2 = r2.effective_dates.effective_from
    if (ef1 is None) == (ef2 is None):
        return False
    undated, dated = (r1, r2) if ef1 is None else (r2, r1)
    undated_raw = (undated.effective_dates.raw_date_text or "").lower()
    undated_blob = " ".join(
        [undated.rule_id, undated.summary, undated_raw, *(c.source_quote for c in undated.citations)]
    ).lower()
    dated_blob = " ".join(
        [
            dated.rule_id,
            dated.summary,
            dated.effective_dates.raw_date_text or "",
            *(c.source_quote for c in dated.citations),
        ]
    ).lower()
    has_pre_cue = any(tok in undated_blob for tok in _PRE_REVISION_TOKENS) or any(
        w in undated_raw for w in ("current", "existing", "prior", "old")
    )
    return has_pre_cue and any(tok in dated_blob for tok in _REVISION_TOKENS)


def dates_overlap(r1: FinancialRule, r2: FinancialRule) -> bool:
    """Return True when two rules' effective date windows overlap."""
    s1 = r1.effective_dates.effective_from or date.min
    e1 = r1.effective_dates.effective_until or date.max
    s2 = r2.effective_dates.effective_from or date.min
    e2 = r2.effective_dates.effective_until or date.max
    return s1 <= e2 and s2 <= e1


def fmt_effective_window(r: FinancialRule) -> str:
    """Format a rule's effective date window for conflict summaries."""
    ef = r.effective_dates.effective_from.isoformat() if r.effective_dates.effective_from else "unset"
    eu = r.effective_dates.effective_until.isoformat() if r.effective_dates.effective_until else "open"
    raw = r.effective_dates.raw_date_text
    base = f"{ef}..{eu}"
    return f"{base} ({raw})" if raw else base


def summarize_rule_value(r: FinancialRule) -> str:
    """Produce a concise canonical summary string for a rule's typed parameters."""
    p = r.parameters
    if isinstance(p, JoiningFeeParams):
        if p.amount_inr is not None:
            return f"INR {p.amount_inr} (GST={p.gst_applicable})"
        return f"{p.percent_of_limit}% of limit (GST={p.gst_applicable})"
    if isinstance(p, RenewalFeeParams):
        return f"INR {p.amount_inr} / {p.billing_cycle_months}m (GST={p.gst_applicable})"
    if isinstance(p, AnnualFeeWaiverParams):
        return f"threshold INR {p.spend_threshold_inr} ({p.period})"
    if isinstance(p, LateFeeSlabParams):
        slab_str = "; ".join(
            f"{s.min_amount_inr}-{s.max_amount_inr or 'inf'}: "
            f"{s.fee_amount_inr if s.fee_amount_inr is not None else f'{s.fee_percent}%'}"
            for s in sorted(p.slabs, key=lambda x: x.min_amount_inr)
        )
        return f"slabs[{slab_str}] grace={p.grace_days}"
    if isinstance(p, InterestRateParams):
        return (
            f"monthly={p.monthly_rate_percent}%, apr={p.annual_apr_percent}%, "
            f"method={p.methodology.value}, grace_max_days={p.interest_free_max_days}"
        )
    if isinstance(p, MinimumAmountDueParams):
        return f"{p.percent_of_retail_due}% floor INR {p.flat_floor_inr}"
    if isinstance(p, CashAdvanceChargeParams):
        return f"{p.fee_percent}% min INR {p.min_fee_inr} max INR {p.max_fee_inr}"
    if isinstance(p, ForeignTransactionFeeParams):
        return f"forex={p.markup_percent}%, dcc={p.dcc_markup_percent}%"
    if isinstance(p, CashbackLimitParams):
        return f"cat={p.category}, rate={p.rate_percent}%, cap=INR {p.cap_inr} ({p.period})"
    if isinstance(p, TaxRuleParams):
        return f"{p.tax_name} {p.rate_percent}%"
    if isinstance(p, DocumentApplicabilityParams):
        return p.publication_date_text or fmt_effective_window(r)
    return r.summary


def is_doc_date_statement(rule: FinancialRule) -> bool:
    """Return True if a DOCUMENT_APPLICABILITY rule declares a document publication/version date."""
    if rule.rule_type != RuleType.DOCUMENT_APPLICABILITY:
        return False
    p = rule.parameters
    if not isinstance(p, DocumentApplicabilityParams):
        return False
    text = f"{rule.summary} {p.notice_summary or ''} {p.publication_date_text or ''}".lower()
    return any(
        kw in text
        for kw in ("published", "publication date", "updated on", "version ", "effective date")
    )
