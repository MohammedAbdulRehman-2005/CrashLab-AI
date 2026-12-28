"""Contract Time Machine: deterministic version matching, precedence, and before/after diffs.

Strict financial integrity rules:
- Exact issuer + card product + variant matching (never cross-applies another card's fees).
- Strict historical date matching: NEVER silently substitutes a current contract when an
  earlier historical contract version cannot be established.
- Amendment / revision notice precedence when explicit supersession or revision links exist.
- Deterministic field-level before-vs-after rule diffs with verbatim source citations.
"""

from __future__ import annotations

import re
from datetime import date

from backend.acquisition.registry import ContractRegistry
from backend.schemas.charge_verification import (
    ContractDiffResponse,
    ContractTimelineResponse,
    ContractVersionMatchRequest,
    ContractVersionMatchResult,
    ContractVersionSummary,
    ProductCatalogEntry,
    RuleFieldDiff,
    VersionMatchStatus,
)
from backend.schemas.common import ProvenanceKind, RuleOrigin, VerificationStatus
from backend.schemas.evidence import DocumentKind, DocumentRecord, DocumentRelationType
from backend.schemas.rules import FinancialRule, LateFeeSlabParams, RuleType
from backend.schemas.verification import CompilationReport

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", text.strip().lower()).strip("-")


def make_product_id(issuer: str, product_name: str, variant: str | None = None) -> str:
    """Create a deterministic, URL-safe product key for issuer + product_name + variant."""
    parts = [_slug(issuer), _slug(product_name)]
    if variant and variant.strip():
        parts.append(_slug(variant))
    return "__".join(p for p in parts if p)


def _best_report_for_document(
    registry: ContractRegistry, document_id: str
) -> CompilationReport | None:
    reports = registry.list_reports(document_id=document_id)
    if not reports:
        return None
    # Prefer live Gemini reports with verified rules, then most recent verified report, then latest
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
    """Derive effective_from, effective_until, publication_date without inventing dates."""
    eff_from = doc.effective_from
    eff_until = doc.effective_until
    pub_date = doc.publication_date

    if report is not None:
        if eff_from is None:
            eff_from = report.document_effective_from
        if eff_until is None:
            eff_until = report.document_effective_until
        if pub_date is None:
            pub_date = report.document_publication_date

        # If still unset at document level, inspect verified rules' unanimous dates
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
    grouped: dict[str, list[tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]]] = {}
    for doc in docs:
        rep = _best_report_for_document(registry, doc.document_id)
        summary = build_version_summary(doc, rep)
        grouped.setdefault(summary.product_id, []).append((doc, rep, summary))

    catalog: list[ProductCatalogEntry] = []
    for pid, items in grouped.items():
        # Order chronologically by effective_from (fallback retrieved_at)
        items.sort(
            key=lambda t: (
                t[2].effective_from or date.min,
                t[0].retrieved_at.isoformat(),
            )
        )
        latest_doc, latest_rep, latest_sum = items[-1]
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

    # Sort verified products first, then real official docs, then alphabetically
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
            rep = _best_report_for_document(registry, doc.document_id)
            matching.append((doc, rep, build_version_summary(doc, rep)))

    if not matching:
        return None

    # If looked up by a single document_id, expand to all versions of its product_id
    canonical_pid = matching[0][2].product_id
    if product_id != canonical_pid:
        matching = []
        for doc in docs:
            if make_product_id(doc.issuer, doc.product_name, doc.variant) == canonical_pid:
                rep = _best_report_for_document(registry, doc.document_id)
                matching.append((doc, rep, build_version_summary(doc, rep)))

    matching.sort(
        key=lambda t: (
            t[2].effective_from or date.min,
            t[0].retrieved_at.isoformat(),
        )
    )
    versions = [t[2] for t in matching]
    edges: list[dict[str, str]] = []
    for doc, _, _ in matching:
        for rel in doc.relationships:
            if rel.relation_type in {
                DocumentRelationType.SUPERSEDES,
                DocumentRelationType.REVISES,
            }:
                edges.append(
                    {
                        "from_document_id": doc.document_id,
                        "to_document_id": rel.target_document_id,
                        "relation_type": rel.relation_type.value,
                        "note": rel.note or "",
                    }
                )

    notes: list[str] = []
    starts = [v.effective_from for v in versions if v.effective_from is not None]
    if starts:
        notes.append(
            f"Earliest established effective date is {min(starts).isoformat()}; "
            "queries before this date will strictly abstain."
        )
    else:
        notes.append(
            "No verified effective_from dates are established for this product's documents yet; "
            "date-sensitive contract matching will strictly abstain."
        )

    first = versions[0]
    return ContractTimelineResponse(
        product_id=canonical_pid,
        issuer=first.issuer,
        product_name=first.product_name,
        variant=first.variant,
        versions=versions,
        supersession_edges=edges,
        notes=notes,
    )


def _date_in_version_window(as_of_date: date, summary: ContractVersionSummary) -> bool:
    if summary.effective_from is None:
        return False
    if as_of_date < summary.effective_from:
        return False
    if summary.effective_until is not None and as_of_date > summary.effective_until:
        return False
    return True


def _verified_rules_for_type(
    report: CompilationReport | None,
    rule_type: RuleType | None,
    as_of_date: date,
) -> list[FinancialRule]:
    if report is None:
        return []
    out: list[FinancialRule] = []
    for vr in report.rules:
        if (
            vr.rule is None
            or vr.verification_status != VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        ):
            continue
        if rule_type is not None and vr.rule.rule_type != rule_type:
            continue
        ef = vr.rule.effective_dates.effective_from
        eu = vr.rule.effective_dates.effective_until
        if ef is not None and as_of_date < ef:
            continue
        if eu is not None and as_of_date > eu:
            continue
        out.append(vr.rule)
    return out


def match_contract_version(
    registry: ContractRegistry,
    req: ContractVersionMatchRequest,
) -> ContractVersionMatchResult:
    """Strictly select the unique contract version governing (product, as_of_date, rule_type).

    NEVER silently substitutes a newer/current contract for an unknown historical date,
    and NEVER cross-matches a different issuer or card variant.
    """
    docs = registry.list_documents()

    # Resolve target product_id and check exact product/variant match
    target_pid: str | None = req.product_id
    if req.document_id:
        pinned = registry.get_document(req.document_id)
        if pinned is None:
            return ContractVersionMatchResult(
                status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                as_of_date=req.as_of_date,
                abstention_reason=f"Requested document_id {req.document_id!r} was not found in the registry.",
            )
        # If issuer/product/variant were ALSO specified, enforce exact match!
        if req.issuer and _slug(req.issuer) != _slug(pinned.issuer):
            return ContractVersionMatchResult(
                status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                as_of_date=req.as_of_date,
                abstention_reason=(
                    f"Issuer mismatch: requested {req.issuer!r}, but document {pinned.document_id} "
                    f"belongs to {pinned.issuer!r}."
                ),
            )
        if req.product_name and _slug(req.product_name) != _slug(pinned.product_name):
            return ContractVersionMatchResult(
                status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                as_of_date=req.as_of_date,
                abstention_reason=(
                    f"Product mismatch: requested {req.product_name!r}, but document {pinned.document_id} "
                    f"is for {pinned.product_name!r}."
                ),
            )
        if req.variant is not None and _slug(req.variant) != _slug(pinned.variant or ""):
            return ContractVersionMatchResult(
                status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                as_of_date=req.as_of_date,
                abstention_reason=(
                    f"Variant mismatch: requested {req.variant!r}, but document {pinned.document_id} "
                    f"is for variant {pinned.variant!r}."
                ),
            )
        target_pid = make_product_id(pinned.issuer, pinned.product_name, pinned.variant)
    elif req.issuer and req.product_name:
        target_pid = make_product_id(req.issuer, req.product_name, req.variant)

    # Gather exact product candidates
    product_items: list[tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]] = []
    for doc in docs:
        pid = make_product_id(doc.issuer, doc.product_name, doc.variant)
        if req.document_id:
            if doc.document_id == req.document_id:
                rep = _best_report_for_document(registry, doc.document_id)
                product_items.append((doc, rep, build_version_summary(doc, rep)))
        elif pid == target_pid or doc.document_id == target_pid:
            rep = _best_report_for_document(registry, doc.document_id)
            product_items.append((doc, rep, build_version_summary(doc, rep)))

    # If matched via document_id passed inside product_id, expand to full product family
    if not req.document_id and len(product_items) == 1 and product_items[0][0].document_id == target_pid:
        target_pid = product_items[0][2].product_id
        product_items = []
        for doc in docs:
            if make_product_id(doc.issuer, doc.product_name, doc.variant) == target_pid:
                rep = _best_report_for_document(registry, doc.document_id)
                product_items.append((doc, rep, build_version_summary(doc, rep)))

    if not product_items:
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
            product_id=target_pid,
            as_of_date=req.as_of_date,
            candidate_versions_checked=0,
            abstention_reason=(
                f"No registered contract found for exact product/variant {target_pid!r}. "
                "Refusing to substitute another issuer or card variant."
            ),
        )

    # Check issuer/product/variant consistency if caller also provided explicit fields alongside product_id
    sample_doc = product_items[0][0]
    if req.issuer and _slug(req.issuer) != _slug(sample_doc.issuer):
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
            product_id=target_pid,
            as_of_date=req.as_of_date,
            candidate_versions_checked=len(product_items),
            abstention_reason=f"Issuer mismatch: requested {req.issuer!r} vs registered {sample_doc.issuer!r}.",
        )
    if req.variant is not None and _slug(req.variant) != _slug(sample_doc.variant or ""):
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
            product_id=target_pid,
            as_of_date=req.as_of_date,
            candidate_versions_checked=len(product_items),
            abstention_reason=f"Variant mismatch: requested {req.variant!r} vs registered {sample_doc.variant!r}.",
        )

    if req.as_of_date is None:
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_MISSING_DATE,
            product_id=product_items[0][2].product_id,
            as_of_date=None,
            candidate_versions_checked=len(product_items),
            abstention_reason=(
                "Assessment/transaction date (as_of_date) is required for historical contract matching; "
                "refusing to assume the current contract applies."
            ),
        )

    as_of = req.as_of_date
    canonical_pid = product_items[0][2].product_id

    # Filter versions whose established effective window covers as_of_date
    active_items = [t for t in product_items if _date_in_version_window(as_of, t[2])]
    undated_items = [t for t in product_items if t[2].effective_from is None]

    if not active_items:
        known_starts = sorted(
            t[2].effective_from for t in product_items if t[2].effective_from is not None
        )
        if known_starts and as_of < known_starts[0]:
            reason = (
                f"Requested date {as_of.isoformat()} precedes the earliest verified contract version "
                f"effective {known_starts[0].isoformat()}. Strictly abstaining rather than substituting "
                "a newer contract schedule."
            )
        elif undated_items and not known_starts:
            reason = (
                f"Registered contract document(s) for {canonical_pid} have no established effective_from date; "
                f"cannot verify which contract version applied on {as_of.isoformat()}."
            )
        else:
            reason = (
                f"No registered contract version covers date {as_of.isoformat()} for {canonical_pid} "
                "(date falls outside all established effective date ranges)."
            )
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL,
            product_id=canonical_pid,
            as_of_date=as_of,
            candidate_versions_checked=len(product_items),
            abstention_reason=reason,
        )

    # Apply amendment / supersession precedence if multiple active versions overlap on as_of_date
    amendment_applied = False
    warnings: list[str] = []
    if len(active_items) > 1:
        active_doc_ids = {t[0].document_id for t in active_items}
        superseded_targets: set[str] = set()
        for doc, rep, summary in active_items:
            for rel in doc.relationships:
                if rel.target_document_id in active_doc_ids:
                    if rel.relation_type == DocumentRelationType.SUPERSEDES:
                        superseded_targets.add(rel.target_document_id)
                    elif rel.relation_type == DocumentRelationType.REVISES:
                        # A partial revision notice takes precedence for rule_types it verifies
                        if req.rule_type is None or _verified_rules_for_type(rep, req.rule_type, as_of):
                            superseded_targets.add(rel.target_document_id)

        if superseded_targets:
            reduced = [t for t in active_items if t[0].document_id not in superseded_targets]
            if reduced:
                active_items = reduced
                amendment_applied = True

    # If a specific rule_type was requested and an amendment didn't touch it, keep versions that contain it
    if len(active_items) > 1 and req.rule_type is not None:
        with_rule = [
            t for t in active_items if _verified_rules_for_type(t[1], req.rule_type, as_of)
        ]
        if len(with_rule) == 1:
            active_items = with_rule
            amendment_applied = True

    if len(active_items) > 1:
        ids = ", ".join(t[0].document_id for t in active_items)
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_AMBIGUOUS_VERSIONS,
            product_id=canonical_pid,
            as_of_date=as_of,
            candidate_versions_checked=len(product_items),
            abstention_reason=(
                f"Ambiguous contract match on {as_of.isoformat()}: multiple overlapping versions "
                f"({ids}) with no supersession/revision precedence."
            ),
        )

    matched_doc, matched_rep, matched_summary = active_items[0]
    if matched_rep is None or not matched_summary.is_verified_report:
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT,
            product_id=canonical_pid,
            as_of_date=as_of,
            matched_version=matched_summary,
            candidate_versions_checked=len(product_items),
            amendment_precedence_applied=amendment_applied,
            abstention_reason=(
                f"Document {matched_doc.document_id} covers {as_of.isoformat()}, "
                "but has no verified compilation report."
            ),
        )

    applicable_rules = _verified_rules_for_type(matched_rep, req.rule_type, as_of)
    exceptions_noted: list[str] = []
    for r in applicable_rules:
        exceptions_noted.extend(r.exceptions)
        exceptions_noted.extend(r.prerequisites)
    exceptions_noted = list(dict.fromkeys(exceptions_noted))

    if undated_items:
        warnings.append(
            f"{len(undated_items)} additional registered document(s) lacked effective_from dates and were excluded."
        )

    return ContractVersionMatchResult(
        status=VersionMatchStatus.MATCHED,
        product_id=canonical_pid,
        as_of_date=as_of,
        matched_version=matched_summary,
        applicable_rule_ids=[r.rule_id for r in applicable_rules],
        candidate_versions_checked=len(product_items),
        product_exceptions_noted=exceptions_noted,
        amendment_precedence_applied=amendment_applied,
        warnings=warnings,
    )


def _format_slabs(p: LateFeeSlabParams) -> str:
    parts: list[str] = []
    for s in sorted(p.slabs, key=lambda x: x.min_amount_inr):
        hi = f"₹{s.max_amount_inr}" if s.max_amount_inr is not None else "above"
        fee = f"₹{s.fee_amount_inr}" if s.fee_amount_inr is not None else f"{s.fee_percent}%"
        parts.append(f"₹{s.min_amount_inr}–{hi}: {fee}")
    return "; ".join(parts)


def _extract_rule_map(report: CompilationReport | None) -> dict[str, FinancialRule]:
    """Key verified rules by (rule_type[:category]) for deterministic before/after comparison."""
    if report is None:
        return {}
    out: dict[str, FinancialRule] = {}
    for vr in report.rules:
        if (
            vr.rule is None
            or vr.verification_status != VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        ):
            continue
        r = vr.rule
        key = r.rule_type.value
        if r.rule_type == RuleType.CASHBACK_LIMIT:
            cat = getattr(r.parameters, "category", "general")
            key = f"{r.rule_type.value}:{cat.strip().lower()}"
        out[key] = r
    return out


def _flatten_params(rule: FinancialRule) -> dict[str, str]:
    p = rule.parameters
    if isinstance(p, LateFeeSlabParams):
        return {
            "slabs": _format_slabs(p),
            "gst_applicable": str(p.gst_applicable),
            "grace_days": str(p.grace_days) if p.grace_days is not None else "unspecified",
        }
    dumped = p.model_dump(mode="json")
    dumped.pop("kind", None)
    flat: dict[str, str] = {}
    for k, v in dumped.items():
        if v is None:
            flat[k] = "unspecified"
        elif isinstance(v, list):
            flat[k] = ", ".join(str(x) for x in v) if v else "none"
        else:
            flat[k] = str(v)
    return flat


def diff_contract_versions(
    registry: ContractRegistry,
    before_document_id: str,
    after_document_id: str,
) -> ContractDiffResponse:
    """Compute a deterministic before-vs-after diff between two contract versions."""
    doc_before = registry.get_document(before_document_id)
    doc_after = registry.get_document(after_document_id)
    if doc_before is None:
        raise KeyError(f"Before document {before_document_id!r} not found.")
    if doc_after is None:
        raise KeyError(f"After document {after_document_id!r} not found.")

    rep_before = _best_report_for_document(registry, doc_before.document_id)
    rep_after = _best_report_for_document(registry, doc_after.document_id)
    sum_before = build_version_summary(doc_before, rep_before)
    sum_after = build_version_summary(doc_after, rep_after)

    map_before = _extract_rule_map(rep_before)
    map_after = _extract_rule_map(rep_after)
    all_keys = sorted(set(map_before) | set(map_after))

    diffs: list[RuleFieldDiff] = []
    changed = added = removed = unchanged = 0

    for key in all_keys:
        rb = map_before.get(key)
        ra = map_after.get(key)

        if rb is None and ra is not None:
            added += 1
            diffs.append(
                RuleFieldDiff(
                    rule_type=ra.rule_type,
                    field_path=key,
                    change_kind="added",
                    before_value=None,
                    after_value=ra.summary,
                    after_rule_id=ra.rule_id,
                    after_evidence_ids=[c.evidence_id for c in ra.citations],
                    after_quote=ra.citations[0].source_quote,
                    impact_summary=f"New {ra.rule_type.value} clause added: {ra.summary}",
                )
            )
            continue

        if rb is not None and ra is None:
            removed += 1
            diffs.append(
                RuleFieldDiff(
                    rule_type=rb.rule_type,
                    field_path=key,
                    change_kind="removed",
                    before_value=rb.summary,
                    after_value=None,
                    before_rule_id=rb.rule_id,
                    before_evidence_ids=[c.evidence_id for c in rb.citations],
                    before_quote=rb.citations[0].source_quote,
                    impact_summary=f"Prior {rb.rule_type.value} clause not present in newer version: {rb.summary}",
                )
            )
            continue

        assert rb is not None and ra is not None
        fb = _flatten_params(rb)
        fa = _flatten_params(ra)
        field_names = sorted(set(fb) | set(fa))
        any_field_changed = False

        for fname in field_names:
            vb = fb.get(fname)
            va = fa.get(fname)
            if vb != va:
                any_field_changed = True
                changed += 1
                diffs.append(
                    RuleFieldDiff(
                        rule_type=ra.rule_type,
                        field_path=f"{key}.{fname}",
                        change_kind="modified",
                        before_value=vb,
                        after_value=va,
                        before_rule_id=rb.rule_id,
                        after_rule_id=ra.rule_id,
                        before_evidence_ids=[c.evidence_id for c in rb.citations],
                        after_evidence_ids=[c.evidence_id for c in ra.citations],
                        before_quote=rb.citations[0].source_quote,
                        after_quote=ra.citations[0].source_quote,
                        impact_summary=f"{ra.rule_type.value} {fname} revised from {vb} to {va}.",
                    )
                )

        if not any_field_changed:
            unchanged += 1
            diffs.append(
                RuleFieldDiff(
                    rule_type=ra.rule_type,
                    field_path=key,
                    change_kind="unchanged",
                    before_value=rb.summary,
                    after_value=ra.summary,
                    before_rule_id=rb.rule_id,
                    after_rule_id=ra.rule_id,
                    before_evidence_ids=[c.evidence_id for c in rb.citations],
                    after_evidence_ids=[c.evidence_id for c in ra.citations],
                    before_quote=rb.citations[0].source_quote,
                    after_quote=ra.citations[0].source_quote,
                    impact_summary=f"{ra.rule_type.value} unchanged between versions.",
                )
            )

    summary_text = (
        f"Compared {sum_before.title or sum_before.document_id} "
        f"(effective {sum_before.effective_from or 'unset'}) vs "
        f"{sum_after.title or sum_after.document_id} "
        f"(effective {sum_after.effective_from or 'unset'}): "
        f"{changed} modified field(s), {added} added clause(s), "
        f"{removed} removed clause(s), {unchanged} unchanged clause(s)."
    )

    return ContractDiffResponse(
        product_id=sum_after.product_id,
        before_version=sum_before,
        after_version=sum_after,
        changed_count=changed,
        added_count=added,
        removed_count=removed,
        unchanged_count=unchanged,
        diffs=diffs,
        summary=summary_text,
    )
