"""Issuer-agnostic hierarchical contract fallback (Product T&C -> Issuer Master MITC).

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
ZERO bank-name or card-brand string heuristics: resolves solely by exact issuer identity,
matching card_type ('credit'/'debit'), generic schedule DocumentKind, and strict date windows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from backend.acquisition.registry import ContractRegistry
from backend.compiler.charge_reporting import relevant_conflicts_for_rule_type
from backend.compiler.rule_selector import select_verified_rules
from backend.compiler.version_catalog import (
    best_report_for_document,
    build_version_summary,
    make_product_id,
    slug_token,
)
from backend.schemas.charge_verification import (
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionMatchResult,
    ContractVersionSummary,
    VersionMatchStatus,
)
from backend.schemas.common import VerificationStatus
from backend.schemas.evidence import DocumentKind, DocumentRecord
from backend.schemas.rules import RuleType
from backend.schemas.verification import CompilationReport

_MASTER_DOC_KINDS: frozenset[DocumentKind] = frozenset(
    {
        DocumentKind.MITC,
        DocumentKind.SCHEDULE_OF_CHARGES,
        DocumentKind.KEY_FACT_STATEMENT,
    }
)
_MASTER_KIND_PRIORITY: dict[DocumentKind, int] = {
    DocumentKind.MITC: 3,
    DocumentKind.SCHEDULE_OF_CHARGES: 2,
    DocumentKind.KEY_FACT_STATEMENT: 1,
}
_GENERIC_SCHEDULE_TOKENS: frozenset[str] = frozenset(
    {
        "master",
        "mitc",
        "kfs",
        "general",
        "personal",
        "retail",
        "all",
        "standard",
        "english",
        "schedule",
        "charges",
        "of",
        "tariff",
        "portal",
        "discovery",
        "cards",
        "card",
        "credit",
        "debit",
        "common",
        "base",
        "key",
        "fact",
        "statement",
        "sheet",
        "summary",
    }
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class MasterFallbackMatch:
    """Resolved issuer Master MITC / Schedule of Charges fallback bundle."""

    primary_doc: DocumentRecord
    primary_summary: ContractVersionSummary
    master_doc: DocumentRecord
    master_report: CompilationReport
    master_summary: ContractVersionSummary
    note: str


def _is_generic_master_scope(doc: DocumentRecord) -> bool:
    """Return True when a schedule document applies broadly rather than to one named variant."""
    if doc.document_kind not in _MASTER_DOC_KINDS:
        return False
    if not doc.variant or not doc.variant.strip():
        return True
    var_tokens = [t for t in _NON_ALNUM_RE.sub(" ", doc.variant.lower()).split() if t]
    if var_tokens and all(tok in _GENERIC_SCHEDULE_TOKENS for tok in var_tokens):
        return True
    prod_low = doc.product_name.lower()
    return any(
        cue in prod_low
        for cue in ("master mitc", "schedule of charges", "key fact statement", "key fact sheet")
    )


def _format_primary_label(summary: ContractVersionSummary) -> str:
    if summary.variant and summary.variant.strip():
        if summary.variant.strip().lower() not in summary.product_name.lower():
            return f"{summary.product_name} ({summary.variant.strip()})"
    return summary.product_name


def resolve_primary_product_context(
    registry: ContractRegistry,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
) -> tuple[DocumentRecord, ContractVersionSummary] | None:
    """Identify the user's selected primary product doc when no product mismatch occurred."""
    if vm_result.status in {
        VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
        VersionMatchStatus.ABSTAIN_MISSING_DATE,
    }:
        return None

    if vm_result.matched_version is not None:
        doc = registry.get_document(vm_result.matched_version.document_id)
        if doc is not None:
            return doc, vm_result.matched_version

    if req.document_id:
        doc = registry.get_document(req.document_id)
        if doc is not None:
            rep = best_report_for_document(registry, doc.document_id)
            return doc, build_version_summary(doc, rep)

    target_pid = vm_result.product_id or req.product_id
    candidates: list[tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]] = []
    for doc in registry.list_documents():
        pid = make_product_id(doc.issuer, doc.product_name, doc.variant)
        if pid == target_pid or doc.document_id == target_pid:
            rep = best_report_for_document(registry, doc.document_id)
            candidates.append((doc, rep, build_version_summary(doc, rep)))
    if not candidates:
        return None
    candidates.sort(
        key=lambda t: (t[2].effective_from or date.min, t[0].retrieved_at.isoformat()),
        reverse=True,
    )
    return candidates[0][0], candidates[0][2]


def _find_master_candidates_with_rule(
    registry: ContractRegistry,
    primary_doc: DocumentRecord,
    rule_type: RuleType,
    as_of: date,
    *,
    transaction_category: str | None = None,
    variant: str | None = None,
    atm_network_scope: str | None = None,
    location_tier: str | None = None,
) -> list[tuple[DocumentRecord, CompilationReport, ContractVersionSummary]]:
    """Return same-issuer, same-card_type Master MITC documents with verified `rule_type` on `as_of`."""
    primary_issuer_slug = slug_token(primary_doc.issuer)
    matched: list[tuple[DocumentRecord, CompilationReport, ContractVersionSummary]] = []

    for doc in registry.list_documents():
        if doc.document_id == primary_doc.document_id:
            continue
        if doc.card_type != primary_doc.card_type:
            continue
        if slug_token(doc.issuer) != primary_issuer_slug:
            continue
        if not _is_generic_master_scope(doc):
            continue

        rep = best_report_for_document(registry, doc.document_id)
        if rep is None:
            continue

        blocking, _ = relevant_conflicts_for_rule_type(
            rep,
            rule_type,
            transaction_category,
            variant=variant,
            atm_network_scope=atm_network_scope,
            location_tier=location_tier,
        )
        if blocking:
            continue

        rules, err = select_verified_rules(rep, rule_type, as_of)
        if err is not None or not rules:
            continue

        summary = build_version_summary(doc, rep)
        matched.append((doc, rep, summary))

    matched.sort(
        key=lambda item: (
            _MASTER_KIND_PRIORITY.get(item[0].document_kind, 0),
            item[2].effective_from or date.min,
            item[2].verified_rule_count,
            item[0].retrieved_at.isoformat(),
        ),
        reverse=True,
    )
    return matched


def resolve_master_mitc_fallback(
    registry: ContractRegistry,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    rule_type: RuleType,
    as_of: date | None,
) -> MasterFallbackMatch | None:
    """Resolve an issuer's active Master MITC when a variant T&C lacks verified `rule_type`."""
    if as_of is None:
        return None
    primary_ctx = resolve_primary_product_context(registry, req, vm_result)
    if primary_ctx is None:
        return None
    primary_doc, primary_summary = primary_ctx

    # Never bypass a blocking conflict inside the primary contract itself.
    if primary_summary.report_id:
        primary_rep = registry.get_report(primary_summary.report_id)
        if primary_rep is not None:
            blocking, _ = relevant_conflicts_for_rule_type(
                primary_rep,
                rule_type,
                req.transaction_category,
                variant=req.variant,
                atm_network_scope=req.atm_network_scope,
                location_tier=req.location_tier,
            )
            if blocking:
                return None

    masters = _find_master_candidates_with_rule(
        registry,
        primary_doc,
        rule_type,
        as_of,
        transaction_category=req.transaction_category,
        variant=req.variant,
        atm_network_scope=req.atm_network_scope,
        location_tier=req.location_tier,
    )
    if not masters:
        return None

    master_doc, master_rep, master_summary = masters[0]
    primary_label = _format_primary_label(primary_summary)
    note = f"Resolved via {master_summary.product_name} (applies to {primary_label})"
    return MasterFallbackMatch(
        primary_doc=primary_doc,
        primary_summary=primary_summary,
        master_doc=master_doc,
        master_report=master_rep,
        master_summary=master_summary,
        note=note,
    )


def resolve_master_tax_fallback(
    registry: ContractRegistry,
    primary_doc: DocumentRecord | None,
    primary_summary: ContractVersionSummary,
    primary_report: CompilationReport,
    as_of: date | None,
) -> tuple[CompilationReport, DocumentRecord, ContractVersionSummary, str] | None:
    """Inherit a verified TAX_RULE from the same issuer's Master MITC when variant T&C omits GST."""
    if as_of is None or primary_doc is None:
        return None
    masters = _find_master_candidates_with_rule(registry, primary_doc, RuleType.TAX_RULE, as_of)
    if not masters:
        return None

    master_doc, master_rep, master_summary = masters[0]
    tax_vrs = [
        vr
        for vr in master_rep.rules
        if vr.rule is not None
        and vr.rule.rule_type == RuleType.TAX_RULE
        and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        and vr.rule.effective_dates.effective_from is not None
        and vr.rule.effective_dates.effective_from <= as_of
        and (
            vr.rule.effective_dates.effective_until is None
            or as_of <= vr.rule.effective_dates.effective_until
        )
    ]
    if not tax_vrs:
        return None

    merged_report = primary_report.model_copy(
        update={"rules": [*primary_report.rules, tax_vrs[0]]}
    )
    primary_label = _format_primary_label(primary_summary)
    note = f"Resolved tax clause via {master_summary.product_name} (applies to {primary_label})"
    return merged_report, master_doc, master_summary, note


def attach_hierarchy_metadata(
    resp: ChargeVerificationResponse,
    *,
    primary_summary: ContractVersionSummary,
    master_summary: ContractVersionSummary,
    note: str,
    override_applicable_version: bool = True,
) -> ChargeVerificationResponse:
    """Attach hierarchical contract inheritance provenance fields to a response."""
    updates: dict[str, object] = {
        "primary_product_document": primary_summary,
        "inherited_master_mitc_document": master_summary,
        "hierarchical_resolution_note": note,
    }
    if override_applicable_version:
        updates["applicable_contract_version"] = master_summary
    return resp.model_copy(update=updates)
