"""Verification, conflict detection, compilation report, and deterministic interpreter schemas."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field

from backend.schemas.common import (
    RuleOrigin,
    SemanticVerificationStatus,
    StrictBaseModel,
    StrictDecimal,
    TableMatchStatus,
    TextualMatchStatus,
    VerificationStatus,
)
from backend.schemas.rules import FinancialRule, RuleType


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class VerificationIssue(StrictBaseModel):
    code: str
    severity: IssueSeverity
    message: str
    field_name: str | None = None


class ConflictingClauseFinding(StrictBaseModel):
    """Explicit compiler finding for contradictory clauses inside the same contract PDF."""

    finding_code: Literal["CONFLICTING_CLAUSES"] = "CONFLICTING_CLAUSES"
    conflict_severity: Literal["document_metadata_warning", "blocking_rule_conflict"] = (
        "blocking_rule_conflict"
    )
    is_blocking: bool = True
    conflict_dimension: str
    rule_type: str
    rule_a_id: str
    page_a: int = Field(ge=1)
    quote_a: str
    value_a: str
    crop_url_a: str | None = None
    rule_b_id: str
    page_b: int = Field(ge=1)
    quote_b: str
    value_b: str
    crop_url_b: str | None = None
    summary: str


class VerifiedRuleResult(StrictBaseModel):
    rule: FinancialRule | None = None
    raw_rule_id: str
    rule_type: str
    verification_status: VerificationStatus
    textual_match_status: TextualMatchStatus
    table_match_status: TableMatchStatus
    semantic_status: SemanticVerificationStatus
    matched_page_number: int | None = None
    matched_char_span: tuple[int, int] | None = None
    quote_bbox: tuple[float, float, float, float] | None = None
    crop_image_url: str | None = None
    match_strategy: str | None = None
    is_approximate_match: bool = False
    raw_extracted_rule_json: dict[str, Any] | None = None
    compiled_rule_schema: dict[str, Any] | None = None
    issues: list[VerificationIssue] = Field(default_factory=list)


class CompilationReport(StrictBaseModel):
    report_id: str
    document_id: str
    document_sha256: str
    origin: RuleOrigin
    model_id: str | None = None
    api_version: str | None = None
    compiled_at: datetime
    is_mock_or_fixture: bool
    summary_counts: dict[str, int]
    rules: list[VerifiedRuleResult]
    conflicting_clauses: list[ConflictingClauseFinding] = Field(default_factory=list)
    abstentions: list[str] = Field(default_factory=list)
    document_effective_from: date | None = None
    document_effective_until: date | None = None
    document_publication_date: date | None = None
    warnings: list[str] = Field(default_factory=list)


class CompileRequest(StrictBaseModel):
    document_id: str
    model: str | None = None


class EvaluationStatus(StrEnum):
    COMPUTED = "computed"
    ABSTAIN = "abstain"


class EvaluationRequest(StrictBaseModel):
    report_id: str
    rule_type: RuleType
    as_of_date: date | None = None
    context: dict[str, str | int | bool | None] = Field(default_factory=dict)
    gst_rate_percent: StrictDecimal | None = None


class EvaluationTraceStep(StrictBaseModel):
    step: str
    formula: str
    value: str
    rule_id: str
    evidence_ids: list[str]


class EvaluationResult(StrictBaseModel):
    status: EvaluationStatus
    rule_type: RuleType
    as_of_date: date | None = None
    rule_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    base_amount_inr: StrictDecimal | None = None
    gst_amount_inr: StrictDecimal | None = None
    total_amount_inr: StrictDecimal | None = None
    rate_percent: StrictDecimal | None = None
    waived: bool | None = None
    abstention_reason: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    trace: list[EvaluationTraceStep] = Field(default_factory=list)
    disclaimer: str = (
        "Deterministic computation from verified contractual rules only; "
        "not legal advice or a final regulatory determination."
    )
