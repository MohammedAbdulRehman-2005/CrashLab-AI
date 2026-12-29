"""Contract Time Machine: strict historical version matching & supersession precedence.

Strict financial integrity rules:
- Exact issuer + card product + variant matching (never cross-applies another card's fees).
- Strict historical date matching: NEVER silently substitutes a current contract when an
  earlier historical contract version cannot be established.
- Amendment / revision notice precedence when explicit supersession or revision links exist.

Re-exports catalog, timeline, and diffing APIs for full backward compatibility.
"""

from __future__ import annotations

from datetime import date

from backend.acquisition.registry import ContractRegistry
from backend.compiler.normalization import normalize_card_variant, resolve_rule_variant
from backend.compiler.version_catalog import (
    best_report_for_document,
    build_version_summary,
    doc_matches_variant_in_rules,
    get_product_timeline,
    list_products,
    make_product_id,
    slug_token,
)
from backend.compiler.version_diff import diff_contract_versions
from backend.schemas.charge_verification import (
    ContractVersionMatchRequest,
    ContractVersionMatchResult,
    ContractVersionSummary,
    VersionMatchStatus,
)
from backend.schemas.common import VerificationStatus
from backend.schemas.evidence import DocumentRecord, DocumentRelationType
from backend.schemas.rules import FinancialRule, RuleType
from backend.schemas.verification import CompilationReport

__all__ = [
    "build_version_summary",
    "diff_contract_versions",
    "get_product_timeline",
    "list_products",
    "make_product_id",
    "match_contract_version",
]

_VersionItem = tuple[DocumentRecord, CompilationReport | None, ContractVersionSummary]


def _date_in_version_window(as_of_date: date, summary: ContractVersionSummary) -> bool:
    if summary.effective_from is None or as_of_date < summary.effective_from:
        return False
    return summary.effective_until is None or as_of_date <= summary.effective_until


def _verified_rules_for_type(
    report: CompilationReport | None, rule_type: RuleType | None, as_of_date: date
) -> list[FinancialRule]:
    if report is None:
        return []
    out: list[FinancialRule] = []
    for vr in report.rules:
        if vr.rule is None or vr.verification_status != VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL:
            continue
        if rule_type is not None and vr.rule.rule_type != rule_type:
            continue
        ef, eu = vr.rule.effective_dates.effective_from, vr.rule.effective_dates.effective_until
        if (ef is not None and as_of_date < ef) or (eu is not None and as_of_date > eu):
            continue
        out.append(vr.rule)
    return out


def _mismatch(
    req: ContractVersionMatchRequest,
    reason: str,
    *,
    product_id: str | None = None,
    checked: int = 0,
) -> ContractVersionMatchResult:
    return ContractVersionMatchResult(
        status=VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
        product_id=product_id,
        as_of_date=req.as_of_date,
        candidate_versions_checked=checked,
        abstention_reason=reason,
    )


def _check_doc_identity(
    req: ContractVersionMatchRequest,
    doc: DocumentRecord,
    *,
    registry: ContractRegistry | None = None,
    product_id: str | None = None,
    checked: int = 0,
    check_product: bool = True,
) -> ContractVersionMatchResult | None:
    if req.issuer and slug_token(req.issuer) != slug_token(doc.issuer):
        return _mismatch(
            req,
            f"Issuer mismatch: requested {req.issuer!r} vs registered {doc.issuer!r} ({doc.document_id}).",
            product_id=product_id,
            checked=checked,
        )
    if check_product and req.product_name and slug_token(req.product_name) != slug_token(doc.product_name):
        return _mismatch(
            req,
            f"Product mismatch: requested {req.product_name!r}, but document {doc.document_id} is for {doc.product_name!r}.",
            product_id=product_id,
            checked=checked,
        )
    if req.variant is not None and slug_token(req.variant) != slug_token(doc.variant or ""):
        if not (
            doc.variant is None
            and registry is not None
            and doc_matches_variant_in_rules(registry, doc, req.variant, req.rule_type)
        ):
            return _mismatch(
                req,
                f"Variant mismatch: requested {req.variant!r} vs registered {doc.variant!r} ({doc.document_id}).",
                product_id=product_id,
                checked=checked,
            )
    return None


def _resolve_product_candidates(
    registry: ContractRegistry, req: ContractVersionMatchRequest
) -> tuple[list[_VersionItem], str | None, ContractVersionMatchResult | None]:
    docs = registry.list_documents()
    target_pid: str | None = req.product_id

    if req.document_id:
        pinned = registry.get_document(req.document_id)
        if pinned is None:
            return [], None, _mismatch(req, f"Requested document_id {req.document_id!r} was not found in the registry.")
        id_err = _check_doc_identity(req, pinned, registry=registry, check_product=True)
        if id_err is not None:
            return [], None, id_err
        target_pid = make_product_id(pinned.issuer, pinned.product_name, pinned.variant)
    elif req.issuer and req.product_name:
        target_pid = make_product_id(req.issuer, req.product_name, req.variant)

    product_items: list[_VersionItem] = []
    for doc in docs:
        pid = make_product_id(doc.issuer, doc.product_name, doc.variant)
        if (req.document_id and doc.document_id == req.document_id) or (
            not req.document_id and (pid == target_pid or doc.document_id == target_pid)
        ):
            rep = best_report_for_document(registry, doc.document_id)
            product_items.append((doc, rep, build_version_summary(doc, rep)))

    if not req.document_id and len(product_items) == 1 and product_items[0][0].document_id == target_pid:
        target_pid = product_items[0][2].product_id
        product_items = [
            (doc, rep, build_version_summary(doc, rep))
            for doc in docs
            if make_product_id(doc.issuer, doc.product_name, doc.variant) == target_pid
            for rep in [best_report_for_document(registry, doc.document_id)]
        ]

    if not product_items:
        return (
            [],
            target_pid,
            _mismatch(
                req,
                f"No registered contract found for exact product/variant {target_pid!r}. "
                "Refusing to substitute another issuer or card variant.",
                product_id=target_pid,
            ),
        )

    id_err = _check_doc_identity(
        req,
        product_items[0][0],
        registry=registry,
        product_id=target_pid,
        checked=len(product_items),
        check_product=False,
    )
    if id_err is not None:
        return [], target_pid, id_err
    return product_items, product_items[0][2].product_id, None


def _apply_supersession_precedence(
    active_items: list[_VersionItem], rule_type: RuleType | None, as_of: date
) -> tuple[list[_VersionItem], bool]:
    amendment_applied = False
    if len(active_items) > 1:
        active_doc_ids = {t[0].document_id for t in active_items}
        superseded_targets: set[str] = set()
        for doc, rep, _ in active_items:
            for rel in doc.relationships:
                if rel.target_document_id not in active_doc_ids:
                    continue
                if rel.relation_type == DocumentRelationType.SUPERSEDES or (
                    rel.relation_type == DocumentRelationType.REVISES
                    and (rule_type is None or _verified_rules_for_type(rep, rule_type, as_of))
                ):
                    superseded_targets.add(rel.target_document_id)
        if superseded_targets:
            reduced = [t for t in active_items if t[0].document_id not in superseded_targets]
            if reduced:
                active_items = reduced
                amendment_applied = True

    if len(active_items) > 1 and rule_type is not None:
        with_rule = [t for t in active_items if _verified_rules_for_type(t[1], rule_type, as_of)]
        if len(with_rule) == 1:
            active_items = with_rule
            amendment_applied = True

    return active_items, amendment_applied


def match_contract_version(
    registry: ContractRegistry, req: ContractVersionMatchRequest
) -> ContractVersionMatchResult:
    """Strictly select the unique contract version governing (product, as_of_date, rule_type)."""
    product_items, canonical_pid, err_result = _resolve_product_candidates(registry, req)
    if err_result is not None:
        return err_result

    if req.as_of_date is None:
        return ContractVersionMatchResult(
            status=VersionMatchStatus.ABSTAIN_MISSING_DATE,
            product_id=canonical_pid,
            as_of_date=None,
            candidate_versions_checked=len(product_items),
            abstention_reason=(
                "Assessment/transaction date (as_of_date) is required for historical contract matching; "
                "refusing to assume the current contract applies."
            ),
        )

    as_of = req.as_of_date
    active_items = [t for t in product_items if _date_in_version_window(as_of, t[2])]
    undated_items = [t for t in product_items if t[2].effective_from is None]

    if not active_items:
        known_starts = sorted(t[2].effective_from for t in product_items if t[2].effective_from is not None)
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

    active_items, amendment_applied = _apply_supersession_precedence(active_items, req.rule_type, as_of)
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
    if matched_doc.variant is None and req.variant is not None and req.rule_type is not None:
        norm_req = normalize_card_variant(
            req.variant, issuer=matched_doc.issuer, product_name=matched_doc.product_name
        )
        var_rules = [r for r in applicable_rules if resolve_rule_variant(r) == norm_req]
        if not var_rules:
            return ContractVersionMatchResult(
                status=VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL,
                product_id=canonical_pid,
                as_of_date=as_of,
                candidate_versions_checked=len(product_items),
                abstention_reason=(
                    f"No verified {req.rule_type.value!r} rule for variant {req.variant!r} "
                    f"is effective on {as_of.isoformat()} in {matched_doc.document_id}."
                ),
            )
        applicable_rules = var_rules
    exceptions_noted = list(
        dict.fromkeys(item for r in applicable_rules for item in (*r.exceptions, *r.prerequisites))
    )
    warnings = (
        [f"{len(undated_items)} additional registered document(s) lacked effective_from dates and were excluded."]
        if undated_items
        else []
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
