"""Strict Pydantic v2 schemas for Charge Verifier, Time Machine, Simulator, Regulatory Engine, and Carbon Synthesis.

All financial quantities use StrictDecimal (binary floats are forbidden).
All request/response models enforce extra='forbid' via StrictBaseModel.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from backend.schemas.common import (
    CardType,
    ProvenanceKind,
    RuleOrigin,
    StrictBaseModel,
    StrictDecimal,
)
from backend.schemas.evidence import DocumentKind
from backend.schemas.rules import RuleType, TableReference
from backend.schemas.verification import ConflictingClauseFinding

# Lightweight defense-in-depth patterns for non-identifying privacy enforcement
_SENSITIVE_LABEL_RE = re.compile(
    r"\b(?:cvv|cvc|cvv2|mpin|atm\s*pin|netbanking\s*password|card\s*pin)\b",
    re.IGNORECASE,
)
_DIGIT_SEQ_RE = re.compile(r"(?:\d[\s-]?){13,19}")


def _passes_luhn(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _reject_sensitive_payment_data(value: str | None) -> str | None:
    if not value:
        return value
    if _SENSITIVE_LABEL_RE.search(value):
        raise ValueError(
            "Sensitive credential terms (CVV/CVC/MPIN/password) are not permitted; "
            "CrashLab accepts non-identifying financial scenario parameters only."
        )
    for match in _DIGIT_SEQ_RE.finditer(value):
        digits_only = re.sub(r"\D", "", match.group(0))
        if _passes_luhn(digits_only):
            raise ValueError(
                "Full payment card numbers (PAN) are strictly forbidden; "
                "enter non-identifying scenario amounts and dates only."
            )
    return value


# ---------------------------------------------------------------------------
# Rule Interpreter Policies & Cost Horizons
# ---------------------------------------------------------------------------


class RoundingPolicy(StrictBaseModel):
    mode: Literal["ROUND_HALF_UP"] = "ROUND_HALF_UP"
    decimal_places: int = Field(default=2, ge=2, le=2)
    currency: Literal["INR"] = "INR"
    currency_unit_policy: str = (
        "All INR amounts are computed with exact Python Decimal (precision 28) and "
        "rounded to 2 decimal places (paise) using ROUND_HALF_UP."
    )


class CostHorizon(StrEnum):
    ONE_TIME = "one_time"
    MONTHLY_RECURRING = "monthly_recurring"
    ANNUAL = "annual"
    FIRST_YEAR = "first_year"
    SUBSEQUENT_YEAR = "subsequent_year"


# ---------------------------------------------------------------------------
# Contract Version Matching & Contract Time Machine
# ---------------------------------------------------------------------------


class VersionMatchStatus(StrEnum):
    MATCHED = "matched"
    ABSTAIN_UNKNOWN_HISTORICAL = "abstain_unknown_historical"
    ABSTAIN_PRODUCT_MISMATCH = "abstain_product_mismatch"
    ABSTAIN_AMBIGUOUS_VERSIONS = "abstain_ambiguous_versions"
    ABSTAIN_UNVERIFIED_CONTRACT = "abstain_unverified_contract"
    ABSTAIN_MISSING_DATE = "abstain_missing_date"


class ContractVersionSummary(StrictBaseModel):
    document_id: str
    report_id: str | None = None
    product_id: str
    issuer: str
    product_name: str
    variant: str | None = None
    card_type: CardType = "credit"
    document_kind: DocumentKind
    title: str | None = None
    provenance: ProvenanceKind
    origin: RuleOrigin | None = None
    source_url: str | None = None
    document_sha256: str
    publication_date: date | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    is_verified_report: bool = False
    verified_rule_count: int = Field(default=0, ge=0)
    total_rule_count: int = Field(default=0, ge=0)
    supersedes_document_ids: list[str] = Field(default_factory=list)
    superseded_by_document_ids: list[str] = Field(default_factory=list)
    is_amendment: bool = False
    is_hypothetical_demo: bool = False
    date_notes: str | None = None


class ContractVersionMatchRequest(StrictBaseModel):
    product_id: str | None = None
    issuer: str | None = None
    product_name: str | None = None
    variant: str | None = None
    document_id: str | None = None
    as_of_date: date | None = None
    rule_type: RuleType | None = None

    @model_validator(mode="after")
    def _require_target(self) -> ContractVersionMatchRequest:
        if not self.product_id and not self.document_id and not (self.issuer and self.product_name):
            raise ValueError(
                "Provide product_id, document_id, or both issuer and product_name."
            )
        return self


class ContractVersionMatchResult(StrictBaseModel):
    status: VersionMatchStatus
    product_id: str | None = None
    as_of_date: date | None = None
    matched_version: ContractVersionSummary | None = None
    applicable_rule_ids: list[str] = Field(default_factory=list)
    abstention_reason: str | None = None
    candidate_versions_checked: int = Field(default=0, ge=0)
    product_exceptions_noted: list[str] = Field(default_factory=list)
    amendment_precedence_applied: bool = False
    warnings: list[str] = Field(default_factory=list)


class RuleFieldDiff(StrictBaseModel):
    rule_type: RuleType
    field_path: str
    change_kind: Literal["added", "removed", "modified", "unchanged"]
    before_value: str | None = None
    after_value: str | None = None
    before_rule_id: str | None = None
    after_rule_id: str | None = None
    before_evidence_ids: list[str] = Field(default_factory=list)
    after_evidence_ids: list[str] = Field(default_factory=list)
    before_quote: str | None = None
    after_quote: str | None = None
    impact_summary: str


class ContractDiffResponse(StrictBaseModel):
    product_id: str
    before_version: ContractVersionSummary
    after_version: ContractVersionSummary
    changed_count: int = Field(ge=0)
    added_count: int = Field(ge=0)
    removed_count: int = Field(ge=0)
    unchanged_count: int = Field(ge=0)
    diffs: list[RuleFieldDiff] = Field(default_factory=list)
    summary: str


class ProductCatalogEntry(StrictBaseModel):
    product_id: str
    issuer: str
    product_name: str
    variant: str | None = None
    card_type: CardType = "credit"
    version_count: int = Field(ge=1)
    has_verified_rules: bool
    verified_rule_count: int = Field(ge=0)
    earliest_effective_from: date | None = None
    latest_effective_from: date | None = None
    provenance_kinds: list[str] = Field(default_factory=list)
    is_demo_reference: bool = False
    latest_document_id: str
    latest_report_id: str | None = None


class ContractTimelineResponse(StrictBaseModel):
    product_id: str
    issuer: str
    product_name: str
    variant: str | None = None
    card_type: CardType = "credit"
    versions: list[ContractVersionSummary] = Field(default_factory=list)
    supersession_edges: list[dict[str, str]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Curated RBI Regulatory Registry & Findings
# ---------------------------------------------------------------------------


class ChargeType(StrEnum):
    JOINING_FEE = "joining_fee"
    RENEWAL_FEE = "renewal_fee"
    ANNUAL_FEE_WAIVER = "annual_fee_waiver"
    LATE_PAYMENT_FEE = "late_payment_fee"
    FOREX_DCC_FEE = "forex_dcc_fee"
    CASH_ADVANCE_FEE = "cash_advance_fee"
    CASHBACK_CAP_EXCLUSION = "cashback_cap_exclusion"
    INTEREST_REVOLVING_CHARGE = "interest_revolving_charge"
    DEBIT_AMC = "debit_amc"
    ATM_WITHDRAWAL_FEE = "atm_withdrawal_fee"
    CARD_REPLACEMENT_FEE = "card_replacement_fee"


class RegulatoryFindingStatus(StrEnum):
    CONSISTENT = "consistent"
    POTENTIAL_INCONSISTENCY = "potential_inconsistency"
    NOT_APPLICABLE = "not_applicable"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class RegulatorySeverity(StrEnum):
    INFORMATIONAL = "informational"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RegulatoryCertainty(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    ABSTAIN = "abstain"


class RbiRegulatoryRule(StrictBaseModel):
    rbi_rule_id: str
    title: str
    direction_name: str
    circular_reference: str
    paragraph_reference: str
    official_source_url: str
    effective_date: date
    amendment_date: date | None = None
    applicable_issuer_categories: list[str] = Field(min_length=1)
    excluded_issuer_categories: list[str] = Field(default_factory=list)
    applicable_products: list[str] = Field(min_length=1)
    applicable_charge_types: list[ChargeType] = Field(default_factory=list)
    summary: str
    preconditions: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    required_evidence_fields: list[str] = Field(default_factory=list)
    assessment_criteria: str

    @field_validator("official_source_url")
    @classmethod
    def _validate_rbi_url(cls, value: str) -> str:
        if not (
            value.startswith("https://www.rbi.org.in/")
            or value.startswith("https://rbi.org.in/")
        ):
            raise ValueError(
                "official_source_url must point directly to https://www.rbi.org.in/ or https://rbi.org.in/"
            )
        return value


class RegulatoryFinding(StrictBaseModel):
    rbi_rule_id: str
    title: str
    paragraph_reference: str
    circular_reference: str
    official_source_url: str
    effective_date: date
    status: RegulatoryFindingStatus
    severity: RegulatorySeverity
    certainty: RegulatoryCertainty
    rationale: str
    evidence_checked: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    relevant_exceptions: list[str] = Field(default_factory=list)
    disclaimer: str = (
        "Automated evidence check against curated RBI Master Direction provisions; "
        "not legal advice or a formal regulatory determination."
    )


class RegulatoryAssessmentRequest(StrictBaseModel):
    product_id: str | None = None
    document_id: str | None = None
    report_id: str | None = None
    charge_type: ChargeType | None = None
    issuer_category: str = "scheduled_commercial_bank_or_card_issuer"
    product_category: str = "credit_card"
    assessment_date: date | None = None
    statement_date: date | None = None
    payment_due_date: date | None = None
    payment_credit_date: date | None = None
    fee_assessment_date: date | None = None
    outstanding_balance_inr: StrictDecimal | None = None
    payment_amount_inr: StrictDecimal | None = None
    minimum_amount_due_inr: StrictDecimal | None = None
    reported_charge_inr: StrictDecimal | None = None
    expected_charge_inr: StrictDecimal | None = None
    notice_days_given: int | None = Field(default=None, ge=0, le=3650)
    prior_kfs_or_mitc_disclosed: bool | None = None
    card_activated_by_customer: bool | None = None
    days_since_card_issuance: int | None = Field(default=None, ge=0, le=3650)
    interest_charged_on_unpaid_taxes_or_penalties: bool | None = None
    past_due_days_reported_to_cic: int | None = Field(default=None, ge=0, le=3650)
    prior_cic_intimation_sent: bool | None = None
    billing_cycle_modification_requested: bool | None = None
    billing_cycle_modification_honored: bool | None = None
    closure_request_days_elapsed: int | None = Field(default=None, ge=0, le=3650)
    dues_cleared_for_closure: bool | None = None


class RegulatoryAssessmentResponse(StrictBaseModel):
    assessed_at: datetime
    registry_version: str
    assessment_date: date | None = None
    findings: list[RegulatoryFinding] = Field(default_factory=list)
    summary_counts: dict[str, int] = Field(default_factory=dict)
    disclaimer: str = (
        "Curated RBI Master Direction assessment is for informational review only "
        "and does not constitute legal advice or a final regulatory determination."
    )


# ---------------------------------------------------------------------------
# Gemini 4 Carbon Synthesis Output
# ---------------------------------------------------------------------------


class CarbonSynthesisPayload(StrictBaseModel):
    """Structured JSON schema returned by Gemini 4 Carbon via Interactions API."""

    plain_language_assessment: str = Field(
        description="Clear, polite, non-legalistic summary preserving exact deterministic INR amounts."
    )
    reasons: list[str] = Field(
        default_factory=list,
        description="Evidence-grounded reasons explaining the deterministic calculation and finding.",
    )
    relevant_exceptions: list[str] = Field(
        default_factory=list,
        description="Contractual exceptions, caps, or regulatory preconditions that could change the outcome.",
    )
    missing_evidence: list[str] = Field(
        default_factory=list,
        description="Information or statement artifacts needed before drawing firmer conclusions.",
    )
    suggested_clarification_questions: list[str] = Field(
        default_factory=list,
        description="Specific factual questions the cardholder can ask the issuer.",
    )
    consumer_clarification_request_text: str = Field(
        description=(
            "Polite, factual consumer clarification message addressed to the issuer's customer support. "
            "Must never allege definitive legal/regulatory violations or include full card numbers."
        )
    )
    disclaimer: str = Field(
        description="Clear statement that this is an automated evidence-grounded review, not legal advice."
    )


class CarbonSynthesisOutput(CarbonSynthesisPayload):
    model_id: str
    api_version: str
    interaction_id: str
    deterministic_numbers_preserved: bool = True
    token_usage: dict[str, int] | None = None


# ---------------------------------------------------------------------------
# Charge Verifier Schemas
# ---------------------------------------------------------------------------


class FindingStatus(StrEnum):
    CONSISTENT = "consistent"
    POTENTIAL_DISCREPANCY = "potential_discrepancy"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    UNSUPPORTED_SCENARIO = "unsupported_scenario"
    NOT_APPLICABLE = "not_applicable"


class FinancialImpact(StrEnum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AssessmentConfidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    ABSTAIN = "abstain"


class EvidenceQuality(StrEnum):
    VERIFIED_PRIMARY = "verified_primary"
    PARTIAL = "partial"
    UNVERIFIED = "unverified"
    MISSING = "missing"


class ChargeFieldDescriptor(StrictBaseModel):
    field_name: str
    label: str
    field_type: Literal["decimal_inr", "date", "boolean", "integer", "string", "decimal_percent"]
    required: bool
    help_text: str
    unit: str | None = None
    placeholder: str | None = None


class ChargeTypeSchemaResponse(StrictBaseModel):
    charge_type: ChargeType
    card_types: list[CardType] = Field(default_factory=lambda: ["credit"])
    financial_direction: Literal["charge", "benefit"] = "charge"
    title: str
    description: str
    cost_horizon: CostHorizon
    mapped_rule_type: RuleType
    privacy_notice: str = (
        "Non-identifying scenario inputs only. Never enter full card numbers (PAN), "
        "CVV/CVC, card expiry dates, OTPs, or banking passwords."
    )
    synthesis_mode_notice: str = (
        "Defaults to Fast Deterministic Audit (include_carbon_synthesis=false, zero LLM wait). "
        "Enable Full Carbon Synthesis (include_carbon_synthesis=true) for on-demand gemini-4-carbon "
        "plain-language synthesis (~12-14s measured P50 latency overhead; deterministic INR numbers are never altered)."
    )
    fields: list[ChargeFieldDescriptor]


class EvidenceReference(StrictBaseModel):
    evidence_id: str
    document_id: str
    document_sha256: str | None = None
    page_number: int = Field(ge=1)
    source_quote: str
    document_title: str | None = None
    source_url: str | None = None
    rule_id: str | None = None
    table_ref: TableReference | None = None
    quote_bbox: tuple[float, float, float, float] | None = None
    crop_image_url: str | None = None
    match_strategy: str | None = None
    is_approximate_match: bool = False


class CalculationStep(StrictBaseModel):
    step: str
    description: str
    formula: str
    value: str
    rule_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class ChargeVerificationRequest(StrictBaseModel):
    """Non-identifying Charge Verification request.

    extra='forbid' strictly blocks unexpected fields such as card_number, cvv, expiry, password.
    """

    product_id: str = Field(min_length=2, max_length=200)
    document_id: str | None = None
    report_id: str | None = None
    issuer: str | None = Field(default=None, max_length=120)
    product_name: str | None = Field(default=None, max_length=160)
    variant: str | None = Field(default=None, max_length=120)
    charge_type: ChargeType
    reported_amount_inr: StrictDecimal | None = None
    tax_included: bool = True
    gst_rate_percent: StrictDecimal | None = None
    outstanding_balance_inr: StrictDecimal | None = None
    statement_date: date | None = None
    payment_due_date: date | None = None
    payment_amount_inr: StrictDecimal | None = None
    payment_credit_date: date | None = None
    fee_assessment_date: date | None = None
    # Dynamic charge-type-specific eligibility / exception fields
    card_membership_year: int | None = Field(default=None, ge=1, le=50)
    annual_spend_inr: StrictDecimal | None = None
    excluded_spend_inr: StrictDecimal | None = None
    spend_within_window_inr: StrictDecimal | None = None
    days_since_issuance: int | None = Field(default=None, ge=0, le=3650)
    transaction_amount_inr: StrictDecimal | None = None
    transaction_category: str | None = Field(default=None, max_length=120)
    is_dcc_transaction: bool = False
    revolving_days: int | None = Field(default=None, ge=0, le=3650)
    missed_payment_cycles: int | None = Field(default=None, ge=0, le=24)
    cycle_balances_inr: list[StrictDecimal] | None = None
    minimum_amount_due_inr: StrictDecimal | None = None
    prior_period_cashback_inr: StrictDecimal | None = None
    previous_cycle_paid_in_full: bool | None = None
    credit_limit_inr: StrictDecimal | None = None
    monthly_atm_tx_count: int | None = Field(default=None, ge=0, le=500)
    atm_network_scope: Literal["any", "own_bank", "other_bank", "international"] | None = None
    location_tier: Literal["any", "metro", "non_metro"] | None = None
    monthly_average_balance_inr: StrictDecimal | None = None
    notice_days_given: int | None = Field(default=None, ge=0, le=3650)
    interest_charged_on_unpaid_taxes_or_penalties: bool | None = None
    is_hypothetical_simulation: bool = False
    include_carbon_synthesis: bool = Field(
        default=False,
        description=(
            "False (default): Fast Deterministic Audit with zero LLM latency. "
            "True: Full Carbon Synthesis invoking gemini-4-carbon on-demand (~12-14s measured P50 synthesis overhead) "
            "while strictly preserving all deterministic INR figures."
        ),
    )
    include_regulatory_assessment: bool = True
    user_context_note: str | None = Field(default=None, max_length=600)

    @field_validator("product_id", "transaction_category", "user_context_note", "issuer", "product_name", "variant")
    @classmethod
    def _guard_non_identifying(cls, value: str | None) -> str | None:
        return _reject_sensitive_payment_data(value)


class ChargeVerificationResponse(StrictBaseModel):
    verification_id: str
    verified_at: datetime
    charge_type: ChargeType
    financial_direction: Literal["charge", "benefit"] = "charge"
    cost_horizon: CostHorizon
    is_hypothetical_simulation: bool
    rounding_policy: RoundingPolicy = Field(default_factory=RoundingPolicy)
    finding_status: FindingStatus
    financial_impact: FinancialImpact
    confidence: AssessmentConfidence
    evidence_quality: EvidenceQuality
    applicable_contract_version: ContractVersionSummary | None = None
    primary_product_document: ContractVersionSummary | None = None
    inherited_master_mitc_document: ContractVersionSummary | None = None
    hierarchical_resolution_note: str | None = None
    version_match_status: VersionMatchStatus
    applicable_rule_id: str | None = None
    applicable_rule_summary: str | None = None
    applicable_rule_parameters: dict[str, object] | None = None
    raw_extracted_rule_json: dict[str, Any] | None = None
    compiled_rule_schema: dict[str, Any] | None = None
    conflicting_clauses: list[ConflictingClauseFinding] = Field(default_factory=list)
    expected_base_charge_inr: StrictDecimal | None = None
    expected_gst_inr: StrictDecimal | None = None
    expected_total_charge_inr: StrictDecimal | None = None
    expected_charge_compared_inr: StrictDecimal | None = None
    reported_charge_inr: StrictDecimal | None = None
    tax_included_in_reported: bool
    monetary_difference_inr: StrictDecimal | None = None
    waived_expected: bool | None = None
    calculation_steps: list[CalculationStep] = Field(default_factory=list)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    relevant_exceptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    abstention_or_status_reason: str
    regulatory_findings: list[RegulatoryFinding] = Field(default_factory=list)
    carbon_synthesis: CarbonSynthesisOutput | None = None
    carbon_synthesis_error: str | None = None
    consumer_clarification_template: str
    disclaimer: str = (
        "Deterministic verification using verified contractual clauses and curated RBI references. "
        "Does not constitute legal advice or a final regulatory finding."
    )


class ChargeVerifierPreset(StrictBaseModel):
    preset_id: str
    label: str
    description: str
    is_hypothetical_demo: bool
    is_real_official_contract: bool
    badge_text: str
    request: ChargeVerificationRequest


# ---------------------------------------------------------------------------
# Financial Crash Simulator Schemas
# ---------------------------------------------------------------------------


class SimulatorRequest(StrictBaseModel):
    product_id: str | None = None
    document_id: str | None = None
    report_id: str | None = None
    as_of_date: date | None = None
    charge_type: ChargeType
    tax_included: bool = True
    gst_rate_percent: StrictDecimal | None = None
    statement_balance_inr: StrictDecimal | None = None
    payment_amount_inr: StrictDecimal | None = None
    minimum_amount_due_inr: StrictDecimal | None = None
    overdue_days: int | None = Field(default=None, ge=0, le=3650)
    missed_payment_cycles: int | None = Field(default=None, ge=0, le=24)
    cycle_balances_inr: list[StrictDecimal] | None = None
    annual_spend_inr: StrictDecimal | None = None
    excluded_spend_inr: StrictDecimal | None = None
    transaction_amount_inr: StrictDecimal | None = None
    transaction_category: str | None = Field(default=None, max_length=120)
    is_dcc_transaction: bool = False
    revolving_days: int | None = Field(default=None, ge=0, le=3650)
    prior_period_cashback_inr: StrictDecimal | None = None
    credit_limit_inr: StrictDecimal | None = None
    monthly_atm_tx_count: int | None = Field(default=None, ge=0, le=500)
    atm_network_scope: Literal["any", "own_bank", "other_bank", "international"] | None = None
    location_tier: Literal["any", "metro", "non_metro"] | None = None
    monthly_average_balance_inr: StrictDecimal | None = None
    previous_cycle_paid_in_full: bool | None = None
    card_membership_year: int | None = Field(default=None, ge=1, le=50)
    is_hypothetical_simulation: bool = True

    @model_validator(mode="after")
    def _require_source(self) -> SimulatorRequest:
        if not self.product_id and not self.document_id and not self.report_id:
            raise ValueError("Provide product_id, document_id, or report_id.")
        return self


class SimulatorResponse(StrictBaseModel):
    is_hypothetical_simulation: bool = True
    status: Literal["computed", "abstain"]
    charge_type: ChargeType
    financial_direction: Literal["charge", "benefit"] = "charge"
    cost_horizon: CostHorizon
    rounding_policy: RoundingPolicy = Field(default_factory=RoundingPolicy)
    contract_version: ContractVersionSummary | None = None
    version_match_status: VersionMatchStatus
    rule_id: str | None = None
    rule_summary: str | None = None
    base_amount_inr: StrictDecimal | None = None
    gst_amount_inr: StrictDecimal | None = None
    total_amount_inr: StrictDecimal | None = None
    rate_percent: StrictDecimal | None = None
    waived: bool | None = None
    cost_breakdown_by_horizon: dict[str, str] = Field(default_factory=dict)
    calculation_steps: list[CalculationStep] = Field(default_factory=list)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    abstention_reason: str | None = None
    disclaimer: str = (
        "Hypothetical deterministic simulation using verified contractual parameters only; "
        "actual card statements may vary with billing cycle dates and issuer adjustments."
    )


class RepaymentSimulationRequest(StrictBaseModel):
    product_id: str | None = None
    document_id: str | None = None
    report_id: str | None = None
    as_of_date: date | None = None
    opening_balance_inr: StrictDecimal
    monthly_payment_inr: StrictDecimal | None = None
    pay_minimum_only: bool = False
    cycles: int = Field(default=6, ge=1, le=36)
    days_per_cycle: int = Field(default=30, ge=28, le=31)
    gst_rate_percent: StrictDecimal | None = None
    is_hypothetical_simulation: bool = True

    @model_validator(mode="after")
    def _validate_payment_mode(self) -> RepaymentSimulationRequest:
        if not self.product_id and not self.document_id and not self.report_id:
            raise ValueError("Provide product_id, document_id, or report_id.")
        if not self.pay_minimum_only and self.monthly_payment_inr is None:
            raise ValueError(
                "Provide monthly_payment_inr or set pay_minimum_only=True."
            )
        return self


class RepaymentCycleBreakdown(StrictBaseModel):
    cycle_number: int = Field(ge=1)
    opening_principal_inr: StrictDecimal
    interest_charge_inr: StrictDecimal
    late_fee_inr: StrictDecimal
    gst_on_charges_inr: StrictDecimal
    minimum_amount_due_inr: StrictDecimal | None = None
    payment_applied_inr: StrictDecimal
    closing_principal_inr: StrictDecimal
    unpaid_charges_and_tax_inr: StrictDecimal
    total_closing_outstanding_inr: StrictDecimal


class RepaymentSimulationResponse(StrictBaseModel):
    is_hypothetical_simulation: bool = True
    status: Literal["computed", "abstain"]
    cost_horizon: CostHorizon = CostHorizon.MONTHLY_RECURRING
    rounding_policy: RoundingPolicy = Field(default_factory=RoundingPolicy)
    contract_version: ContractVersionSummary | None = None
    version_match_status: VersionMatchStatus
    interest_methodology: str | None = None
    annual_apr_percent: StrictDecimal | None = None
    cycles_simulated: int = Field(default=0, ge=0)
    paid_off: bool = False
    total_interest_inr: StrictDecimal | None = None
    total_late_fees_inr: StrictDecimal | None = None
    total_gst_inr: StrictDecimal | None = None
    total_paid_inr: StrictDecimal | None = None
    ending_outstanding_inr: StrictDecimal | None = None
    schedule: list[RepaymentCycleBreakdown] = Field(default_factory=list)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    abstention_reason: str | None = None
    notes: list[str] = Field(default_factory=list)
    disclaimer: str = (
        "Hypothetical revolving repayment simulation strictly avoids capitalizing unpaid taxes or fees "
        "(per RBI Master Direction Para 9(b)(ii)) and uses verified contractual rates only."
    )
