"""Deterministic structural, security, and financial-domain bounds validator.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Inspects lowered FinancialRule objects for prompt-injection payloads, executable code
fragments, overlapping fee slabs, implausible rates, and missing effective dates.
"""

from __future__ import annotations

import re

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
    RuleType,
    TaxRuleParams,
)
from backend.schemas.verification import IssueSeverity, VerificationIssue
from backend.security.prompt_guard import detect_prompt_injection_signals

_CODE_FRAGMENT_RE = re.compile(r"\b(?:def\s+\w+\(|lambda\s+|eval\(|exec\(|__import__)\b")


def _err(code: str, message: str, field_name: str | None = None) -> VerificationIssue:
    return VerificationIssue(
        code=code, severity=IssueSeverity.ERROR, message=message, field_name=field_name
    )


def _validate_late_fee_slabs(p: LateFeeSlabParams, issues: list[VerificationIssue]) -> None:
    sorted_slabs = sorted(p.slabs, key=lambda s: s.min_amount_inr)
    for i, curr in enumerate(sorted_slabs):
        if curr.fee_percent is not None and curr.fee_percent > 100:
            issues.append(
                _err("invalid_percentage", f"Late fee slab {i} percentage exceeds 100%.")
            )
        if i + 1 >= len(sorted_slabs):
            continue
        nxt = sorted_slabs[i + 1]
        if curr.max_amount_inr is None:
            issues.append(
                _err("overlapping_slab", f"Unbounded slab {i} precedes slab {i + 1}.", "slabs")
            )
        elif nxt.min_amount_inr < curr.max_amount_inr:
            issues.append(
                _err(
                    "overlapping_slab",
                    f"Slab {i} upper bound ({curr.max_amount_inr}) overlaps "
                    f"slab {i + 1} lower bound ({nxt.min_amount_inr}).",
                    "slabs",
                )
            )
        elif (
            nxt.min_amount_inr == curr.max_amount_inr
            and curr.max_inclusive
            and nxt.min_inclusive
        ):
            issues.append(
                _err(
                    "overlapping_slab_boundary",
                    f"Boundary {curr.max_amount_inr} is inclusively claimed by both "
                    f"slab {i} and slab {i + 1}.",
                    "slabs",
                )
            )


def _validate_param_bounds(rule: FinancialRule, issues: list[VerificationIssue]) -> None:
    p = rule.parameters
    if isinstance(p, JoiningFeeParams):
        if p.amount_inr is not None and p.amount_inr < 0:
            issues.append(_err("negative_fee", "Negative joining fee."))
        if p.percent_of_limit is not None and (p.percent_of_limit < 0 or p.percent_of_limit > 100):
            issues.append(_err("invalid_percentage", "Joining fee percent out of [0, 100]."))
    elif isinstance(p, RenewalFeeParams):
        if p.amount_inr < 0:
            issues.append(_err("negative_fee", "Negative renewal fee."))
    elif isinstance(p, AnnualFeeWaiverParams):
        if p.spend_threshold_inr <= 0:
            issues.append(_err("invalid_threshold", "Waiver spend threshold must be > 0."))
    elif isinstance(p, LateFeeSlabParams):
        _validate_late_fee_slabs(p, issues)
    elif isinstance(p, InterestRateParams):
        if p.monthly_rate_percent is not None and (
            p.monthly_rate_percent < 0 or p.monthly_rate_percent > 15
        ):
            issues.append(
                _err(
                    "implausible_interest_rate",
                    f"Monthly interest rate {p.monthly_rate_percent}% outside sane [0, 15]% bound.",
                    "monthly_rate_percent",
                )
            )
        if p.annual_apr_percent is not None and (
            p.annual_apr_percent < 0 or p.annual_apr_percent > 120
        ):
            issues.append(
                _err(
                    "implausible_interest_rate",
                    f"Annual APR {p.annual_apr_percent}% outside sane [0, 120]% bound.",
                    "annual_apr_percent",
                )
            )
    elif isinstance(p, MinimumAmountDueParams):
        if p.percent_of_retail_due is not None and (
            p.percent_of_retail_due < 0 or p.percent_of_retail_due > 100
        ):
            issues.append(_err("invalid_percentage", "MAD percentage outside [0, 100]."))
        if p.flat_floor_inr is not None and p.flat_floor_inr < 0:
            issues.append(_err("negative_fee", "Negative MAD flat floor."))
    elif isinstance(p, CashAdvanceChargeParams):
        if p.fee_percent is not None and (p.fee_percent < 0 or p.fee_percent > 25):
            issues.append(_err("invalid_percentage", "Cash advance % outside [0, 25]."))
        if (
            p.min_fee_inr is not None
            and p.max_fee_inr is not None
            and p.min_fee_inr > p.max_fee_inr
        ):
            issues.append(_err("inverted_bounds", "Cash advance min_fee_inr > max_fee_inr."))
    elif isinstance(p, ForeignTransactionFeeParams):
        if p.markup_percent < 0 or p.markup_percent > 20:
            issues.append(_err("invalid_percentage", "Forex markup % outside [0, 20]."))
    elif isinstance(p, CashbackLimitParams):
        if p.rate_percent is not None and (p.rate_percent < 0 or p.rate_percent > 50):
            issues.append(_err("invalid_percentage", "Cashback rate % outside [0, 50]."))
    elif isinstance(p, TaxRuleParams):
        if p.rate_percent < 0 or p.rate_percent > 28:
            issues.append(_err("invalid_tax_rate", "Tax/GST rate outside [0, 28]%."))
    elif isinstance(p, DebitAmcParams):
        if p.amount_inr < 0:
            issues.append(_err("negative_fee", "Negative debit AMC fee."))
        if p.waiver_spend_threshold_inr is not None and p.waiver_spend_threshold_inr <= 0:
            issues.append(_err("invalid_threshold", "Debit AMC spend waiver threshold must be > 0."))
        if p.waiver_mab_threshold_inr is not None and p.waiver_mab_threshold_inr <= 0:
            issues.append(_err("invalid_threshold", "Debit AMC MAB waiver threshold must be > 0."))
    elif isinstance(p, AtmWithdrawalFeeParams):
        if p.fee_per_transaction_inr is not None and p.fee_per_transaction_inr < 0:
            issues.append(_err("negative_fee", "Negative ATM withdrawal flat fee."))
        if p.fee_percent is not None and (p.fee_percent < 0 or p.fee_percent > 25):
            issues.append(_err("invalid_percentage", "ATM withdrawal % outside [0, 25]."))
        if p.min_fee_inr is not None and p.max_fee_inr is not None and p.min_fee_inr > p.max_fee_inr:
            issues.append(_err("inverted_bounds", "ATM withdrawal min_fee_inr > max_fee_inr."))
    elif isinstance(p, CardReplacementFeeParams):
        if p.amount_inr < 0:
            issues.append(_err("negative_fee", "Negative card replacement fee."))


def validate_rule_semantics_and_bounds(rule: FinancialRule) -> list[VerificationIssue]:
    """Run deterministic security, structural, and financial-domain sanity validation."""
    issues: list[VerificationIssue] = []

    joined_fields = " ".join(
        [rule.summary, *rule.exceptions, *rule.prerequisites, rule.citations[0].source_quote]
    )
    inj_hits = detect_prompt_injection_signals(joined_fields)
    if inj_hits:
        issues.append(
            _err(
                "prompt_injection_in_rule",
                f"Rule contains prompt-injection pattern(s): {', '.join(inj_hits)}.",
            )
        )
    if _CODE_FRAGMENT_RE.search(joined_fields):
        issues.append(
            _err(
                "suspicious_code_fragment",
                "Rule contains executable-code pattern; rejected by compiler safety policy.",
            )
        )

    _validate_param_bounds(rule, issues)

    if (
        rule.rule_type != RuleType.DOCUMENT_APPLICABILITY
        and rule.effective_dates.effective_from is None
    ):
        issues.append(
            VerificationIssue(
                code="missing_effective_date",
                severity=IssueSeverity.WARNING,
                message=(
                    "No explicit effective_from date established; date-aware interpreter "
                    "will abstain unless applicability date is verified."
                ),
                field_name="effective_dates",
            )
        )

    return issues
