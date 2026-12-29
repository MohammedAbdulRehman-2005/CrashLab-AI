"""Rule-type parameter lowering and strict Decimal parsing helpers.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from backend.schemas.common import UnitKind
from backend.schemas.extraction import RawExtractedRule
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    AtmWithdrawalFeeParams,
    CardReplacementFeeParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    DebitAmcParams,
    DocumentApplicabilityParams,
    FeeSlab,
    ForeignTransactionFeeParams,
    InterestMethod,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleParams,
    RuleType,
    TaxRuleParams,
)
from backend.schemas.verification import IssueSeverity, VerificationIssue


@dataclass(frozen=True)
class ParsedScalars:
    """Exact Decimal scalar fields extracted from a RawExtractedRule."""

    amt: Decimal | None
    pct: Decimal | None
    apr: Decimal | None
    min_fee: Decimal | None
    max_fee: Decimal | None
    cap_inr: Decimal | None
    dcc_pct: Decimal | None
    waiver_mab_inr: Decimal | None
    unit: UnitKind | None


def parse_decimal_opt(
    raw: str | None, field_name: str, issues: list[VerificationIssue]
) -> Decimal | None:
    """Parse an optional numeric string into an exact finite Decimal, recording errors."""
    if raw is None:
        return None
    cleaned = raw.strip().replace(",", "").replace("₹", "").replace("%", "").strip()
    if not cleaned:
        return None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        issues.append(
            VerificationIssue(
                code="invalid_decimal",
                severity=IssueSeverity.ERROR,
                message=f"Could not parse {field_name}={raw!r} as an exact decimal.",
                field_name=field_name,
            )
        )
        return None
    if not val.is_finite():
        issues.append(
            VerificationIssue(
                code="non_finite_decimal",
                severity=IssueSeverity.ERROR,
                message=f"Field {field_name} must be finite.",
                field_name=field_name,
            )
        )
        return None
    return val


def normalize_period(raw_period: str | None) -> str:
    """Normalize recurring fee/benefit period strings into canonical tokens."""
    if not raw_period:
        return "unspecified"
    p = raw_period.strip().lower()
    return p if p in {"annual", "quarterly", "monthly", "per_transaction"} else "unspecified"


def normalize_methodology(raw: str | None) -> InterestMethod:
    """Normalize interest calculation methodology strings into InterestMethod enum."""
    if not raw:
        return InterestMethod.UNSPECIFIED
    m = raw.strip().lower()
    for member in InterestMethod:
        if m == member.value:
            return member
    return InterestMethod.UNSPECIFIED


def _warn_incomplete(issues: list[VerificationIssue], message: str) -> None:
    issues.append(
        VerificationIssue(code="incomplete_rule", severity=IssueSeverity.WARNING, message=message)
    )


def _lower_late_fee_slabs(
    raw: RawExtractedRule, gst_flag: bool, issues: list[VerificationIssue]
) -> LateFeeSlabParams | None:
    if not raw.slabs:
        _warn_incomplete(issues, "late_fee_slab has no slabs.")
        return None
    slabs: list[FeeSlab] = []
    for idx, slab in enumerate(raw.slabs):
        lo = parse_decimal_opt(slab.min_amount_inr, f"slabs[{idx}].min_amount_inr", issues)
        hi = parse_decimal_opt(slab.max_amount_inr, f"slabs[{idx}].max_amount_inr", issues)
        fa = parse_decimal_opt(slab.fee_amount_inr, f"slabs[{idx}].fee_amount_inr", issues)
        fp = parse_decimal_opt(slab.fee_percent, f"slabs[{idx}].fee_percent", issues)
        if lo is None:
            return None
        slabs.append(
            FeeSlab(
                min_amount_inr=lo,
                max_amount_inr=hi,
                min_inclusive=slab.min_inclusive,
                max_inclusive=slab.max_inclusive,
                fee_amount_inr=fa,
                fee_percent=fp,
            )
        )
    return LateFeeSlabParams(slabs=slabs, gst_applicable=gst_flag, grace_days=raw.grace_days)


def lower_rule_params(
    rule_type: RuleType,
    raw: RawExtractedRule,
    s: ParsedScalars,
    issues: list[VerificationIssue],
) -> RuleParams | None:
    """Lower parsed Decimal scalars into the strict typed parameter model for `rule_type`."""
    gst_flag = raw.gst_applicable if raw.gst_applicable is not None else True

    if rule_type == RuleType.JOINING_FEE:
        if s.amt is None and s.pct is None:
            _warn_incomplete(issues, "joining_fee is missing amount_inr and percent_value.")
            return None
        return JoiningFeeParams(
            amount_inr=s.amt,
            percent_of_limit=s.pct,
            unit=s.unit or (UnitKind.INR if s.amt is not None else UnitKind.PERCENT),
            gst_applicable=gst_flag,
            reversal_spend_threshold_inr=s.cap_inr,
            reversal_window_days=raw.reversal_window_days,
        )

    if rule_type == RuleType.RENEWAL_FEE:
        if s.amt is None:
            _warn_incomplete(issues, "renewal_fee is missing amount_inr.")
            return None
        return RenewalFeeParams(
            amount_inr=s.amt, unit=s.unit or UnitKind.INR, gst_applicable=gst_flag
        )

    if rule_type == RuleType.ANNUAL_FEE_WAIVER:
        if s.amt is None:
            _warn_incomplete(issues, "annual_fee_waiver is missing spend threshold amount_inr.")
            return None
        p_val = normalize_period(raw.period)
        waiver_period = p_val if p_val in {"annual", "quarterly", "monthly"} else "annual"
        return AnnualFeeWaiverParams(
            spend_threshold_inr=s.amt,
            period=waiver_period,  # type: ignore[arg-type]
            unit=s.unit or UnitKind.INR,
            excluded_categories=raw.excluded_categories,
        )

    if rule_type == RuleType.LATE_FEE_SLAB:
        return _lower_late_fee_slabs(raw, gst_flag, issues)

    if rule_type == RuleType.INTEREST_RATE:
        monthly_pct = s.pct if s.unit != UnitKind.PERCENT_PER_ANNUM else None
        annual_pct = (
            s.apr if s.apr is not None else (s.pct if s.unit == UnitKind.PERCENT_PER_ANNUM else None)
        )
        if monthly_pct is None and annual_pct is None:
            _warn_incomplete(
                issues, "interest_rate is missing monthly_rate_percent and annual_apr_percent."
            )
            return None
        return InterestRateParams(
            monthly_rate_percent=monthly_pct,
            annual_apr_percent=annual_pct,
            methodology=normalize_methodology(raw.methodology),
            interest_free_max_days=raw.interest_free_max_days,
            applies_to_cash_from_day_one=raw.interest_from_day_one,
        )

    if rule_type == RuleType.MINIMUM_AMOUNT_DUE:
        if s.pct is None and s.min_fee is None and s.amt is None:
            _warn_incomplete(issues, "minimum_amount_due is missing percentage and flat floor.")
            return None
        return MinimumAmountDueParams(
            percent_of_retail_due=s.pct,
            flat_floor_inr=s.min_fee if s.min_fee is not None else s.amt,
            include_full_emi=raw.include_full_emi,
            include_full_fees_and_charges=raw.include_full_fees_and_charges,
            include_full_gst=raw.include_full_gst,
            include_overlimit_amount=raw.include_overlimit_amount,
        )

    if rule_type == RuleType.CASH_ADVANCE_CHARGE:
        if s.pct is None and s.min_fee is None and s.amt is None:
            _warn_incomplete(issues, "cash_advance_charge is missing percentage and flat fee.")
            return None
        return CashAdvanceChargeParams(
            fee_percent=s.pct,
            min_fee_inr=s.min_fee if s.min_fee is not None else s.amt,
            max_fee_inr=s.max_fee,
            gst_applicable=gst_flag,
            interest_from_day_one=raw.interest_from_day_one,
        )

    if rule_type == RuleType.FOREIGN_TRANSACTION_FEE:
        if s.pct is None and s.dcc_pct is None:
            _warn_incomplete(
                issues, "foreign_transaction_fee is missing markup_percent and dcc_markup_percent."
            )
            return None
        effective_markup = s.pct if s.pct is not None else s.dcc_pct
        assert effective_markup is not None
        return ForeignTransactionFeeParams(
            markup_percent=effective_markup,
            dcc_markup_percent=s.dcc_pct,
            gst_applicable=gst_flag,
        )

    if rule_type == RuleType.CASHBACK_LIMIT:
        if s.pct is None and s.cap_inr is None:
            _warn_incomplete(issues, "cashback_limit is missing rate_percent and cap_inr.")
            return None
        return CashbackLimitParams(
            category=raw.category or "general",
            rate_percent=s.pct,
            cap_inr=s.cap_inr,
            period=normalize_period(raw.period),  # type: ignore[arg-type]
            excluded_categories=raw.excluded_categories,
        )

    if rule_type == RuleType.TAX_RULE:
        if s.pct is None:
            _warn_incomplete(issues, "tax_rule is missing rate_percent.")
            return None
        return TaxRuleParams(
            tax_name=raw.tax_name or "GST",
            rate_percent=s.pct,
            applies_to=raw.applicable_products,
            exceptions=raw.exceptions,
        )

    if rule_type == RuleType.DEBIT_AMC:
        if s.amt is None:
            _warn_incomplete(issues, "debit_amc is missing amount_inr.")
            return None
        return DebitAmcParams(
            amount_inr=s.amt,
            unit=s.unit or UnitKind.INR,
            waiver_spend_threshold_inr=s.cap_inr,
            waiver_mab_threshold_inr=s.waiver_mab_inr,
            gst_applicable=gst_flag,
        )

    if rule_type == RuleType.ATM_WITHDRAWAL_FEE:
        if s.amt is None and s.pct is None and s.min_fee is None:
            _warn_incomplete(
                issues, "atm_withdrawal_fee is missing fee_per_transaction_inr and fee_percent."
            )
            return None
        raw_scope = (raw.atm_network_scope or "any").strip().lower()
        scope = (
            raw_scope
            if raw_scope in {"any", "own_bank", "other_bank", "international"}
            else "any"
        )
        raw_tier = (raw.location_tier or "any").strip().lower()
        tier = raw_tier if raw_tier in {"any", "metro", "non_metro"} else "any"
        return AtmWithdrawalFeeParams(
            free_transactions_per_month=raw.free_tx_limit,
            fee_per_transaction_inr=s.amt,
            fee_percent=s.pct,
            min_fee_inr=s.min_fee,
            max_fee_inr=s.max_fee,
            atm_network_scope=scope,  # type: ignore[arg-type]
            location_tier=tier,  # type: ignore[arg-type]
            gst_applicable=gst_flag,
        )

    if rule_type == RuleType.CARD_REPLACEMENT_FEE:
        if s.amt is None:
            _warn_incomplete(issues, "card_replacement_fee is missing amount_inr.")
            return None
        return CardReplacementFeeParams(
            amount_inr=s.amt,
            unit=s.unit or UnitKind.INR,
            gst_applicable=gst_flag,
        )

    return DocumentApplicabilityParams(
        applicable_products=raw.applicable_products
        or ([raw.product_scope] if raw.product_scope else []),
        notice_summary=raw.summary,
        publication_date_text=raw.raw_date_text,
    )
