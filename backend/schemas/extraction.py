"""Gemini structured extraction payload schemas.

These schemas are converted to JSON Schema for Interactions API `response_format`.
Keep them clean and flat enough to stay well within JSON Schema enforcement limits.
"""

from __future__ import annotations

from pydantic import Field

from backend.schemas.common import StrictBaseModel


class RawTableRefPayload(StrictBaseModel):
    row_key_text: str | None = Field(
        default=None, description="Row label text if extracted from a table."
    )
    column_headers: list[str] = Field(
        default_factory=list, description="Header labels associated with the extracted values."
    )
    expected_cell_values: list[str] = Field(
        default_factory=list, description="Exact cell strings from that same row."
    )


class RawSlabPayload(StrictBaseModel):
    min_amount_inr: str = Field(description="Lower bound in INR as a plain decimal string.")
    max_amount_inr: str | None = Field(
        default=None, description="Upper bound in INR as a plain decimal string, or null if open."
    )
    min_inclusive: bool = True
    max_inclusive: bool = True
    fee_amount_inr: str | None = Field(
        default=None, description="Flat fee in INR as a plain decimal string, or null."
    )
    fee_percent: str | None = Field(
        default=None, description="Percentage fee as a plain decimal string, or null."
    )


class RawExtractedRule(StrictBaseModel):
    rule_id: str = Field(
        min_length=3,
        max_length=120,
        description="Short deterministic identifier unique within the document (3-120 chars, e.g. 'joining_fee_01').",
    )
    rule_type: str = Field(
        description=(
            "One of: joining_fee, renewal_fee, annual_fee_waiver, late_fee_slab, "
            "interest_rate, minimum_amount_due, cash_advance_charge, foreign_transaction_fee, "
            "cashback_limit, tax_rule, document_applicability, debit_amc, "
            "atm_withdrawal_fee, card_replacement_fee."
        )
    )
    product_scope: str = Field(description="Exact product or variant named by this clause.")
    summary: str = Field(description="Concise factual summary of the extracted clause.")
    unit: str | None = Field(
        default=None,
        description="Primary unit: INR, percent, percent_per_month, percent_per_annum, days, or null.",
    )
    amount_inr: str | None = Field(default=None, description="Flat amount in INR as decimal string.")
    percent_value: str | None = Field(
        default=None, description="Percentage value as decimal string (e.g. '3.75' for 3.75%)."
    )
    annual_apr_percent: str | None = Field(
        default=None, description="Annualized percentage rate if explicitly stated."
    )
    min_fee_inr: str | None = None
    max_fee_inr: str | None = None
    cap_inr: str | None = None
    period: str | None = Field(
        default=None, description="annual, quarterly, monthly, per_transaction, or null."
    )
    methodology: str | None = Field(
        default=None,
        description=(
            "Interest methodology: daily_reducing_balance, average_daily_balance, "
            "transaction_date_loss_of_grace, or unspecified."
        ),
    )
    interest_free_max_days: int | None = None
    reversal_window_days: int | None = None
    grace_days: int | None = None
    gst_applicable: bool | None = None
    include_full_emi: bool | None = None
    include_full_fees_and_charges: bool | None = None
    include_full_gst: bool | None = None
    include_overlimit_amount: bool | None = None
    interest_from_day_one: bool | None = None
    dcc_markup_percent: str | None = None
    free_tx_limit: int | None = None
    waiver_mab_inr: str | None = None
    atm_network_scope: str | None = None
    location_tier: str | None = None
    category: str | None = None
    tax_name: str | None = None
    slabs: list[RawSlabPayload] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    excluded_categories: list[str] = Field(default_factory=list)
    applicable_products: list[str] = Field(default_factory=list)
    effective_from: str | None = Field(
        default=None, description="ISO YYYY-MM-DD ONLY if explicitly stated in the document, else null."
    )
    effective_until: str | None = Field(
        default=None, description="ISO YYYY-MM-DD ONLY if explicitly stated in the document, else null."
    )
    raw_date_text: str | None = Field(
        default=None, description="Exact date wording copied verbatim if present."
    )
    page_number: int = Field(ge=1, description="1-indexed PDF page containing the source quote.")
    source_quote: str = Field(
        description="Verbatim quote copied directly from the cited page supporting this rule."
    )
    table_ref: RawTableRefPayload | None = None
    extraction_notes: str | None = Field(
        default=None, description="Note ambiguity, missing conditions, or cross-references."
    )


class ExtractionEnvelope(StrictBaseModel):
    document_title: str | None = None
    issuer_mentioned: str | None = None
    publication_date: str | None = Field(
        default=None, description="ISO YYYY-MM-DD ONLY if explicitly stated, else null."
    )
    effective_from: str | None = Field(
        default=None, description="ISO YYYY-MM-DD ONLY if explicitly stated, else null."
    )
    effective_until: str | None = Field(
        default=None, description="ISO YYYY-MM-DD ONLY if explicitly stated, else null."
    )
    supersedes_notice: str | None = None
    extracted_rules: list[RawExtractedRule] = Field(default_factory=list)
    abstentions: list[str] = Field(
        default_factory=list,
        description="List categories that could not be established from the document.",
    )
