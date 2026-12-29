"""Constrained Financial Contract Compiler rule schemas (typed Pydantic DSL).

No Python, JS, SQL, shell, or arbitrary expressions are permitted anywhere in rules.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from backend.schemas.common import (
    EffectiveDateRange,
    RuleOrigin,
    StrictBaseModel,
    StrictDecimal,
    UnitKind,
    VerificationStatus,
)


class RuleType(StrEnum):
    JOINING_FEE = "joining_fee"
    RENEWAL_FEE = "renewal_fee"
    ANNUAL_FEE_WAIVER = "annual_fee_waiver"
    LATE_FEE_SLAB = "late_fee_slab"
    INTEREST_RATE = "interest_rate"
    MINIMUM_AMOUNT_DUE = "minimum_amount_due"
    CASH_ADVANCE_CHARGE = "cash_advance_charge"
    FOREIGN_TRANSACTION_FEE = "foreign_transaction_fee"
    CASHBACK_LIMIT = "cashback_limit"
    TAX_RULE = "tax_rule"
    DOCUMENT_APPLICABILITY = "document_applicability"
    DEBIT_AMC = "debit_amc"
    ATM_WITHDRAWAL_FEE = "atm_withdrawal_fee"
    CARD_REPLACEMENT_FEE = "card_replacement_fee"


class MetricName(StrEnum):
    STATEMENT_BALANCE_INR = "statement_balance_inr"
    ANNUAL_SPEND_INR = "annual_spend_inr"
    MONTHLY_SPEND_INR = "monthly_spend_inr"
    QUARTERLY_SPEND_INR = "quarterly_spend_inr"
    CASH_WITHDRAWAL_INR = "cash_withdrawal_inr"
    FOREIGN_TX_INR = "foreign_tx_inr"
    OVERDUE_DAYS = "overdue_days"
    TRANSACTION_AMOUNT_INR = "transaction_amount_inr"
    CASHBACK_SPEND_INR = "cashback_spend_inr"
    REVOLVED_BALANCE_INR = "revolved_balance_inr"


class CompareOp(StrEnum):
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"
    EQ = "eq"
    NEQ = "neq"


class MetricComparison(StrictBaseModel):
    kind: Literal["metric_comparison"] = "metric_comparison"
    metric: MetricName
    op: CompareOp
    value: StrictDecimal
    unit: UnitKind


class AllOfCondition(StrictBaseModel):
    kind: Literal["all_of"] = "all_of"
    clauses: list[ConditionNode] = Field(min_length=1, max_length=10)


class AnyOfCondition(StrictBaseModel):
    kind: Literal["any_of"] = "any_of"
    clauses: list[ConditionNode] = Field(min_length=1, max_length=10)


class NotCondition(StrictBaseModel):
    kind: Literal["not"] = "not"
    clause: ConditionNode


ConditionNode = Annotated[
    Union[MetricComparison, AllOfCondition, AnyOfCondition, NotCondition],
    Field(discriminator="kind"),
]

AllOfCondition.model_rebuild()
AnyOfCondition.model_rebuild()
NotCondition.model_rebuild()


class TableReference(StrictBaseModel):
    table_id: str | None = None
    row_index: int | None = Field(default=None, ge=0)
    column_headers: list[str] = Field(default_factory=list)
    row_key_text: str | None = None
    expected_cell_values: list[str] = Field(default_factory=list)


class SourceCitation(StrictBaseModel):
    evidence_id: str
    document_id: str
    document_sha256: str | None = None
    page_number: int = Field(ge=1)
    source_quote: str = Field(min_length=4, max_length=1500)
    table_ref: TableReference | None = None


class FeeSlab(StrictBaseModel):
    min_amount_inr: StrictDecimal
    max_amount_inr: StrictDecimal | None = None  # None means unbounded upper slab
    min_inclusive: bool = True
    max_inclusive: bool = True
    fee_amount_inr: StrictDecimal | None = None
    fee_percent: StrictDecimal | None = None
    min_fee_inr: StrictDecimal | None = None
    max_fee_inr: StrictDecimal | None = None

    @model_validator(mode="after")
    def _validate_slab(self) -> FeeSlab:
        if self.min_amount_inr < 0:
            raise ValueError("min_amount_inr cannot be negative")
        if self.max_amount_inr is not None and self.max_amount_inr < self.min_amount_inr:
            raise ValueError("max_amount_inr must be >= min_amount_inr")
        if self.fee_amount_inr is None and self.fee_percent is None:
            raise ValueError("FeeSlab requires fee_amount_inr or fee_percent")
        if self.fee_amount_inr is not None and self.fee_amount_inr < 0:
            raise ValueError("fee_amount_inr cannot be negative")
        if self.fee_percent is not None and self.fee_percent < 0:
            raise ValueError("fee_percent cannot be negative")
        return self


class JoiningFeeParams(StrictBaseModel):
    kind: Literal["joining_fee"] = "joining_fee"
    amount_inr: StrictDecimal | None = None
    percent_of_limit: StrictDecimal | None = None
    unit: UnitKind = UnitKind.INR
    gst_applicable: bool = True
    reversal_spend_threshold_inr: StrictDecimal | None = None
    reversal_window_days: int | None = Field(default=None, ge=1, le=366)


class RenewalFeeParams(StrictBaseModel):
    kind: Literal["renewal_fee"] = "renewal_fee"
    amount_inr: StrictDecimal
    unit: UnitKind = UnitKind.INR
    billing_cycle_months: int = Field(default=12, ge=1, le=36)
    gst_applicable: bool = True


class AnnualFeeWaiverParams(StrictBaseModel):
    kind: Literal["annual_fee_waiver"] = "annual_fee_waiver"
    spend_threshold_inr: StrictDecimal
    period: Literal["annual", "quarterly", "monthly"] = "annual"
    unit: UnitKind = UnitKind.INR
    excluded_categories: list[str] = Field(default_factory=list)


class LateFeeSlabParams(StrictBaseModel):
    kind: Literal["late_fee_slab"] = "late_fee_slab"
    slabs: list[FeeSlab] = Field(min_length=1, max_length=25)
    gst_applicable: bool = True
    grace_days: int | None = Field(default=None, ge=0, le=30)


class InterestMethod(StrEnum):
    DAILY_REDUCING_BALANCE = "daily_reducing_balance"
    AVERAGE_DAILY_BALANCE = "average_daily_balance"
    TRANSACTION_DATE_LOSS_OF_GRACE = "transaction_date_loss_of_grace"
    UNSPECIFIED = "unspecified"


class InterestRateParams(StrictBaseModel):
    kind: Literal["interest_rate"] = "interest_rate"
    monthly_rate_percent: StrictDecimal | None = None
    annual_apr_percent: StrictDecimal | None = None
    methodology: InterestMethod = InterestMethod.UNSPECIFIED
    interest_free_max_days: int | None = Field(default=None, ge=0, le=90)
    applies_to_cash_from_day_one: bool | None = None


class MinimumAmountDueParams(StrictBaseModel):
    kind: Literal["minimum_amount_due"] = "minimum_amount_due"
    percent_of_retail_due: StrictDecimal | None = None
    flat_floor_inr: StrictDecimal | None = None
    include_full_emi: bool | None = None
    include_full_fees_and_charges: bool | None = None
    include_full_gst: bool | None = None
    include_overlimit_amount: bool | None = None
    include_previous_overdue_mad: bool | None = None


class CashAdvanceChargeParams(StrictBaseModel):
    kind: Literal["cash_advance_charge"] = "cash_advance_charge"
    fee_percent: StrictDecimal | None = None
    min_fee_inr: StrictDecimal | None = None
    max_fee_inr: StrictDecimal | None = None
    gst_applicable: bool = True
    interest_from_day_one: bool | None = None


class ForeignTransactionFeeParams(StrictBaseModel):
    kind: Literal["foreign_transaction_fee"] = "foreign_transaction_fee"
    markup_percent: StrictDecimal
    dcc_markup_percent: StrictDecimal | None = None
    gst_applicable: bool = True


class CashbackLimitParams(StrictBaseModel):
    kind: Literal["cashback_limit"] = "cashback_limit"
    category: str
    rate_percent: StrictDecimal | None = None
    cap_inr: StrictDecimal | None = None
    period: Literal["monthly", "quarterly", "annual", "per_transaction", "unspecified"] = (
        "unspecified"
    )
    excluded_categories: list[str] = Field(default_factory=list)


class TaxRuleParams(StrictBaseModel):
    kind: Literal["tax_rule"] = "tax_rule"
    tax_name: str = "GST"
    rate_percent: StrictDecimal
    applies_to: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)


class DocumentApplicabilityParams(StrictBaseModel):
    kind: Literal["document_applicability"] = "document_applicability"
    applicable_products: list[str] = Field(default_factory=list)
    notice_summary: str | None = None
    supersedes_reference: str | None = None
    publication_date_text: str | None = None


class DebitAmcParams(StrictBaseModel):
    kind: Literal["debit_amc"] = "debit_amc"
    amount_inr: StrictDecimal
    unit: UnitKind = UnitKind.INR
    billing_cycle_months: int = Field(default=12, ge=1, le=36)
    waiver_spend_threshold_inr: StrictDecimal | None = None
    waiver_mab_threshold_inr: StrictDecimal | None = None
    gst_applicable: bool = True


class AtmWithdrawalFeeParams(StrictBaseModel):
    kind: Literal["atm_withdrawal_fee"] = "atm_withdrawal_fee"
    free_transactions_per_month: int | None = Field(default=None, ge=0, le=100)
    fee_per_transaction_inr: StrictDecimal | None = None
    fee_percent: StrictDecimal | None = None
    min_fee_inr: StrictDecimal | None = None
    max_fee_inr: StrictDecimal | None = None
    atm_network_scope: Literal["any", "own_bank", "other_bank", "international"] = "any"
    location_tier: Literal["any", "metro", "non_metro"] = "any"
    gst_applicable: bool = True


class CardReplacementFeeParams(StrictBaseModel):
    kind: Literal["card_replacement_fee"] = "card_replacement_fee"
    amount_inr: StrictDecimal
    unit: UnitKind = UnitKind.INR
    gst_applicable: bool = True


RuleParams = Annotated[
    Union[
        JoiningFeeParams,
        RenewalFeeParams,
        AnnualFeeWaiverParams,
        LateFeeSlabParams,
        InterestRateParams,
        MinimumAmountDueParams,
        CashAdvanceChargeParams,
        ForeignTransactionFeeParams,
        CashbackLimitParams,
        TaxRuleParams,
        DocumentApplicabilityParams,
        DebitAmcParams,
        AtmWithdrawalFeeParams,
        CardReplacementFeeParams,
    ],
    Field(discriminator="kind"),
]


class FinancialRule(StrictBaseModel):
    rule_id: str = Field(min_length=3, max_length=120)
    rule_type: RuleType
    issuer: str
    product_name: str
    variant: str | None = None
    product_scope: str | None = None
    fee_subtype: str | None = None
    contract_version_id: str
    summary: str = Field(max_length=500)
    parameters: RuleParams
    condition: ConditionNode | None = None
    exceptions: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    effective_dates: EffectiveDateRange = Field(default_factory=EffectiveDateRange)
    citations: list[SourceCitation] = Field(min_length=1, max_length=10)
    origin: RuleOrigin
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED

    @model_validator(mode="after")
    def _match_type_and_params(self) -> FinancialRule:
        if self.parameters.kind != self.rule_type.value:
            raise ValueError(
                f"parameters.kind ({self.parameters.kind}) must match rule_type ({self.rule_type.value})"
            )
        return self
