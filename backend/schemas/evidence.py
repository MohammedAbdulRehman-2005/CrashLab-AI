"""Evidence acquisition and Contract Registry schemas."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import Field

from backend.schemas.common import (
    AcquisitionMethod,
    CardType,
    ProvenanceKind,
    StrictBaseModel,
)


class DocumentRelationType(StrEnum):
    SUPERSEDES = "supersedes"
    SUPERSEDED_BY = "superseded_by"
    REVISES = "revises"
    COMPANION_TO = "companion_to"


class DocumentKind(StrEnum):
    MITC = "mitc"
    KEY_FACT_STATEMENT = "kfs"
    SCHEDULE_OF_CHARGES = "schedule_of_charges"
    REVISION_NOTICE = "revision_notice"
    PRODUCT_PAGE = "product_page"
    TERMS_AND_CONDITIONS = "terms_and_conditions"
    OTHER_CONTRACTUAL = "other_contractual"


class TableEvidence(StrictBaseModel):
    table_id: str
    page_number: int = Field(ge=1)
    table_index: int = Field(ge=0)
    headers: list[str]
    rows: list[list[str]]
    bbox: tuple[float, float, float, float] | None = None
    crop_image_url: str | None = None


class PageLocateResponse(StrictBaseModel):
    found: bool
    bbox: tuple[float, float, float, float] | None = None
    page_width: float
    page_height: float
    crop_image_url: str | None = None
    match_strategy: str | None = None
    is_approximate_match: bool = False


class PageEvidence(StrictBaseModel):
    evidence_id: str
    document_id: str
    page_number: int = Field(ge=1)
    text: str
    char_count: int = Field(ge=0)
    has_text_layer: bool
    rendered_image_path: str | None = None
    image_width: int | None = None
    image_height: int | None = None
    tables: list[TableEvidence] = Field(default_factory=list)


class DiscoveredLink(StrictBaseModel):
    url: str
    link_text: str
    classified_kind: DocumentKind
    source_page_url: str
    allowed_domain: bool


class DocumentRelationship(StrictBaseModel):
    relation_type: DocumentRelationType
    target_document_id: str
    note: str | None = None


class SecurityInspectionSummary(StrictBaseModel):
    file_size_bytes: int
    page_count: int
    is_encrypted: bool
    has_javascript: bool
    has_launch_action: bool
    has_embedded_files: bool
    has_open_action: bool
    prompt_injection_signals: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DocumentRecord(StrictBaseModel):
    document_id: str
    issuer: str
    product_name: str
    variant: str | None = None
    card_type: CardType = "credit"
    document_kind: DocumentKind = DocumentKind.OTHER_CONTRACTUAL
    title: str | None = None
    source_url: str | None = None
    redirect_chain: list[str] = Field(default_factory=list)
    retrieved_at: datetime
    document_sha256: str
    file_path: str
    acquisition_method: AcquisitionMethod
    provenance: ProvenanceKind
    page_count: int = Field(ge=1)
    # Never invent or assume dates: remain None unless explicitly stated / verified.
    publication_date: date | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    date_notes: str | None = None
    relationships: list[DocumentRelationship] = Field(default_factory=list)
    security_summary: SecurityInspectionSummary
    discovered_links: list[DiscoveredLink] = Field(default_factory=list)


class AcquireUrlRequest(StrictBaseModel):
    url: str
    issuer: str = Field(min_length=2, max_length=120)
    product_name: str = Field(min_length=2, max_length=160)
    variant: str | None = Field(default=None, max_length=120)
    card_type: CardType = "credit"
    document_kind: DocumentKind = DocumentKind.MITC
    prefer_playwright: bool = False
    follow_first_pdf_link: bool = False
    supersedes_document_id: str | None = None


class AcquisitionResponse(StrictBaseModel):
    document: DocumentRecord | None = None
    discovered_links: list[DiscoveredLink] = Field(default_factory=list)
    pages_summary: list[dict[str, object]] = Field(default_factory=list)
    acquisition_method_used: AcquisitionMethod | None = None
    status: str
    message: str
