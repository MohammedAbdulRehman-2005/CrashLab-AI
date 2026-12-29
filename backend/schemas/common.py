"""Shared strict types, Decimal helpers, and provenance enums."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, PlainSerializer


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_strict_decimal(value: Any) -> Decimal:
    """Parse Decimal strictly without accepting binary floats."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid Decimal")
    if isinstance(value, float):
        raise ValueError(
            "Binary float is forbidden for financial values; pass Decimal, int, or decimal string."
        )
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Decimal must be finite")
        return value
    if isinstance(value, (int, str)):
        s = str(value).strip().replace(",", "")
        if not s:
            raise ValueError("Empty string is not a valid Decimal")
        try:
            d = Decimal(s)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal string: {value!r}") from exc
        if not d.is_finite():
            raise ValueError("Decimal must be finite")
        return d
    raise ValueError(f"Unsupported type for Decimal: {type(value).__name__}")


StrictDecimal = Annotated[
    Decimal,
    BeforeValidator(_parse_strict_decimal),
    PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json"),
]


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProvenanceKind(StrEnum):
    LIVE_OFFICIAL_FETCH = "live_official_fetch"
    USER_UPLOAD_PUBLIC = "user_upload_public"
    VERIFIED_REFERENCE_FIXTURE = "verified_reference_fixture"
    TEST_FIXTURE = "test_fixture"


class RuleOrigin(StrEnum):
    LIVE_GEMINI_EXTRACTED = "live_gemini_extracted"
    VERIFIED_REFERENCE_FIXTURE = "verified_reference_fixture"
    TEST_FIXTURE = "test_fixture"


class AcquisitionMethod(StrEnum):
    PLAYWRIGHT = "playwright"
    HTTPX = "httpx"
    PLAYWRIGHT_THEN_HTTPX_PDF = "playwright_then_httpx_pdf"
    USER_UPLOAD = "user_upload"
    LOCAL_FIXTURE = "local_fixture"


class UnitKind(StrEnum):
    INR = "INR"
    PERCENT = "percent"
    PERCENT_PER_MONTH = "percent_per_month"
    PERCENT_PER_ANNUM = "percent_per_annum"
    DAYS = "days"
    COUNT = "count"
    BOOLEAN = "boolean"


class VerificationStatus(StrEnum):
    VERIFIED_TEXTUAL_STRUCTURAL = "verified_textual_structural"
    UNVERIFIED = "unverified"
    REJECTED = "rejected"


class TextualMatchStatus(StrEnum):
    EXACT_MATCH = "exact_match"
    NORMALIZED_MATCH = "normalized_match"
    TEXT_LAYER_UNAVAILABLE = "text_layer_unavailable"
    NOT_FOUND = "not_found"
    PAGE_OUT_OF_RANGE = "page_out_of_range"
    DOCUMENT_MISMATCH = "document_mismatch"


class TableMatchStatus(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    ROW_VERIFIED = "row_verified"
    ROW_MISMATCH = "row_mismatch"
    TABLE_NOT_FOUND = "table_not_found"


class SemanticVerificationStatus(StrEnum):
    NOT_PERFORMED = "not_performed_requires_review_or_verifier_model"
    FLAGGED_INCOMPLETE = "flagged_incomplete"
    FLAGGED_CONFLICT = "flagged_conflict"


CardType = Literal["credit", "debit"]
EffectiveDateSource = Literal["explicit_clause", "table_footer", "document_header"]


class EffectiveDateRange(StrictBaseModel):
    """Explicit contractual applicability window.

    Never invent or assume dates: unknown bounds remain None.
    """

    effective_from: date | None = None
    effective_until: date | None = None
    raw_date_text: str | None = None
    effective_date_source: EffectiveDateSource | None = None
