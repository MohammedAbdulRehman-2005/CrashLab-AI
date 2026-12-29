"""Contract Time Machine catalog, version summaries, and supersession timelines.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Groups registered documents into deterministic issuer/product/variant families and
constructs chronological timelines without inventing missing effective dates.
"""

from __future__ import annotations

import re
from datetime import date

from backend.acquisition.registry import ContractRegistry
from backend.compiler.normalization import normalize_card_variant, resolve_rule_variant
from backend.schemas.charge_verification import (
    ContractTimelineResponse,
    ContractVersionSummary,
    ProductCatalogEntry,
)
from backend.schemas.common import ProvenanceKind, RuleOrigin, VerificationStatus
from backend.schemas.evidence import DocumentKind, DocumentRecord, DocumentRelationType
from backend.schemas.rules import RuleType
from backend.schemas.verification import CompilationReport

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slug_token(text: str) -> str:
    """Normalize a label into a deterministic lowercase ASCII slug."""
    return _SLUG_RE.sub("-", text.strip().lower()).strip("-")


def make_product_id(issuer: str, product_name: str, variant: str | None = None) -> str:
    """Create a deterministic, URL-safe product key for issuer + product_name + variant."""
    parts = [slug_token(issuer), slug_token(product_name)]
    if variant and variant.strip():
        parts.append(slug_token(variant))
    return "__".join(p for p in parts if p)


def best_report_for_document(
    registry: ContractRegistry, document_id: str
) -> CompilationReport | None:
    """Return the highest-priority CompilationReport for `document_id`."""
    reports = registry.list_reports(document_id=document_id)
    if not reports:
        return None
    reports_sorted = sorted(
        reports,
        key=lambda r: (
            1 if r.summary_counts.get("verified_textual_structural", 0) > 0 else 0,
            1 if r.origin == RuleOrigin.LIVE_GEMINI_EXTRACTED else 0,
            r.compiled_at.isoformat(),
        ),
        reverse=True,
    )
    return reports_sorted[0]


def _effective_window(
    doc: DocumentRecord, report: CompilationReport | None
) -> tuple[date | None, date | None, date | None]:
    """Derive (effective_from, effective_until, publication_date) without inventing dates."""
    eff_from = doc.effective_from
    eff_until = doc.effective_until
    pub_date = doc.publication_date

    if report is not None:
        eff_from = eff_from or report.document_effective_from
        eff_until = eff_until or report.document_effective_until
        pub_date = pub_date or report.document_publication_date

        if eff_from is None:
            rule_starts = sorted(
                {
                    vr.rule.effective_dates.effective_from
                    for vr in report.rules
                    if vr.rule is not None
                    and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
                    and vr.rule.effective_dates.effective_from is not None
                }
            )
            if rule_starts:
                eff_from = rule_starts[0]
        if eff_until is None:
            rule_ends = sorted(
                {
                    vr.rule.effective_dates.effective_until
                    for vr in report.rules
                    if vr.rule is not None
                    and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
                    and vr.rule.effective_dates.effective_until is not None
                }
            )
            if rule_ends and all(
                vr.rule.effective_dates.effective_until is not None
                for vr in report.rules
                if vr.rule is not None
                and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
                and vr.rule.rule_type != RuleType.DOCUMENT_APPLICABILITY
            ):
                eff_until = rule_ends[-1]

    return eff_from, eff_until, pub_date


def build_version_summary(
    doc: DocumentRecord,
    report: CompilationReport | None,
) -> ContractVersionSummary:
    """Build a structured ContractVersionSummary from a document and its best report."""
    eff_from, eff_until, pub_date = _effective_window(doc, report)
    verified_cnt = (
        report.summary_counts.get("verified_textual_structural", 0) if report else 0
    )
    total_cnt = report.summary_counts.get("total", 0) if report else 0
    supersedes = [
        r.target_document_id
        for r in doc.relationships
        if r.relation_type in {DocumentRelationType.SUPERSEDES, DocumentRelationType.REVISES}
    ]
    superseded_by = [
        r.target_document_id
        for r in doc.relationships
        if r.relation_type == DocumentRelationType.SUPERSEDED_BY
    ]
    is_amendment = doc.document_kind == DocumentKind.REVISION_NOTICE or bool(supersedes)
    is_demo = doc.provenance in {
        ProvenanceKind.VERIFIED_REFERENCE_FIXTURE,
        ProvenanceKind.TEST_FIXTURE,
    }
    return ContractVersionSummary(
        document_id=doc.document_id,
        report_id=report.report_id if report else None,
        product_id=make_product_id(doc.issuer, doc.product_name, doc.variant),
        issuer=doc.issuer,
        product_name=doc.product_name,
        variant=doc.variant,
        card_type=doc.card_type,
        document_kind=doc.document_kind,
        title=doc.title,
        provenance=doc.provenance,
        origin=report.origin if report else None,
        source_url=doc.source_url,
        document_sha256=doc.document_sha256,
        publication_date=pub_date,
        effective_from=eff_from,
        effective_until=eff_until,
        is_verified_report=(verified_cnt > 0),
        verified_rule_count=verified_cnt,
        total_rule_count=total_cnt,
        supersedes_document_ids=supersedes,
        superseded_by_document_ids=superseded_by,
        is_amendment=is_amendment,
        is_hypothetical_demo=is_demo,
        date_notes=doc.date_notes,
    )


def list_products(registry: ContractRegistry) -> list[ProductCatalogEntry]:
    """Group registered documents into exact issuer/product/variant catalog entries."""
    docs = registry.list_documents()
    grouped: dict[
        str, list[tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]]
    ] = {}
    for doc in docs:
        rep = best_report_for_document(registry, doc.document_id)
        summary = build_version_summary(doc, rep)
        grouped.setdefault(summary.product_id, []).append((doc, rep, summary))

    catalog: list[ProductCatalogEntry] = []
    for pid, items in grouped.items():
        items.sort(
            key=lambda t: (t[2].effective_from or date.min, t[0].retrieved_at.isoformat())
        )
        latest_doc, latest_rep, _ = items[-1]
        starts = [t[2].effective_from for t in items if t[2].effective_from is not None]
        provs = sorted({t[0].provenance.value for t in items})
        verified_total = sum(t[2].verified_rule_count for t in items)
        is_demo = all(t[2].is_hypothetical_demo for t in items)
        catalog.append(
            ProductCatalogEntry(
                product_id=pid,
                issuer=latest_doc.issuer,
                product_name=latest_doc.product_name,
                variant=latest_doc.variant,
                card_type=latest_doc.card_type,
                version_count=len(items),
                has_verified_rules=(verified_total > 0),
                verified_rule_count=verified_total,
                earliest_effective_from=min(starts) if starts else None,
                latest_effective_from=max(starts) if starts else None,
                provenance_kinds=provs,
                is_demo_reference=is_demo,
                latest_document_id=latest_doc.document_id,
                latest_report_id=latest_rep.report_id if latest_rep else None,
            )
        )

    catalog.sort(
        key=lambda c: (
            0 if c.has_verified_rules else 1,
            0 if not c.is_demo_reference else 1,
            c.issuer.lower(),
            c.product_name.lower(),
        )
    )
    return catalog


def get_product_timeline(
    registry: ContractRegistry, product_id: str
) -> ContractTimelineResponse | None:
    """Return chronological contract timeline and supersession lineage for a product."""
    docs = registry.list_documents()
    matching: list[tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]] = []
    for doc in docs:
        pid = make_product_id(doc.issuer, doc.product_name, doc.variant)
        if pid == product_id or doc.document_id == product_id:
            rep = best_report_for_document(registry, doc.document_id)
            matching.append((doc, rep, build_version_summary(doc, rep)))

    if not matching:
        return None

    canonical_pid = matching[0][2].product_id
    if product_id != canonical_pid:
        matching = []
        for doc in docs:
            if make_product_id(doc.issuer, doc.product_name, doc.variant) == canonical_pid:
                rep = best_report_for_document(registry, doc.document_id)
                matching.append((doc, rep, build_version_summary(doc, rep)))

    matching.sort(
        key=lambda t: (t[2].effective_from or date.min, t[0].retrieved_at.isoformat())
    )
    versions = [t[2] for t in matching]
    edges: list[dict[str, str]] = [
        {
            "from_document_id": doc.document_id,
            "to_document_id": rel.target_document_id,
            "relation_type": rel.relation_type.value,
            "note": rel.note or "",
        }
        for doc, _, _ in matching
        for rel in doc.relationships
        if rel.relation_type in {DocumentRelationType.SUPERSEDES, DocumentRelationType.REVISES}
    ]

    starts = [v.effective_from for v in versions if v.effective_from is not None]
    notes = [
        (
            f"Earliest established effective date is {min(starts).isoformat()}; "
            "queries before this date will strictly abstain."
        )
        if starts
        else (
            "No verified effective_from dates are established for this product's documents yet; "
            "date-sensitive contract matching will strictly abstain."
        )
    ]

    first = versions[0]
    return ContractTimelineResponse(
        product_id=canonical_pid,
        issuer=first.issuer,
        product_name=first.product_name,
        variant=first.variant,
        card_type=first.card_type,
        versions=versions,
        supersession_edges=edges,
        notes=notes,
    )


def doc_matches_variant_in_rules(
    registry: ContractRegistry,
    doc: DocumentRecord,
    req_variant: str,
    rule_type: RuleType | None,
) -> bool:
    """Return True if a bank-wide schedule (doc.variant is None) has verified rules for req_variant."""
    rep = best_report_for_document(registry, doc.document_id)
    if rep is None:
        return False
    norm_req = normalize_card_variant(req_variant, issuer=doc.issuer, product_name=doc.product_name)
    if not norm_req or norm_req == "default":
        return False
    return any(
        vr.rule is not None
        and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        and (rule_type is None or vr.rule.rule_type == rule_type)
        and resolve_rule_variant(vr.rule) == norm_req
        for vr in rep.rules
    )
