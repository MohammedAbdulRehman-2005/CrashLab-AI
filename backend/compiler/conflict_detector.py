"""Deterministic intra-document conflict detection across verified contract clauses.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
100% issuer-agnostic: scopes conflict checks strictly by
`(rule_type, fee_subtype, normalized_card_variant)` with overlapping effective windows,
and cleanly partitions undated pre-revision clauses from explicit dated revisions.
"""

from __future__ import annotations

from typing import Literal

from backend.compiler.conflict_helpers import (
    CONFLICT_DIMENSIONS,
    build_compiled_rule_schema,
    dates_overlap,
    fmt_effective_window,
    is_doc_date_statement,
    is_undated_pre_revision_partition,
    summarize_rule_value,
)
from backend.compiler.normalization import resolve_rule_subtype, resolve_rule_variant
from backend.schemas.common import SemanticVerificationStatus, VerificationStatus
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import InterestRateParams, RuleType
from backend.schemas.verification import (
    ConflictingClauseFinding,
    IssueSeverity,
    VerificationIssue,
    VerifiedRuleResult,
)

__all__ = [
    "build_compiled_rule_schema",
    "detect_conflicting_clauses",
]


def _mark_pair_conflicting(
    res_a: VerifiedRuleResult,
    res_b: VerifiedRuleResult,
    finding: ConflictingClauseFinding,
) -> None:
    for res in (res_a, res_b):
        already = any(
            i.code == "CONFLICTING_CLAUSES" and i.message == finding.summary for i in res.issues
        )
        if not already:
            res.issues.append(
                VerificationIssue(
                    code="CONFLICTING_CLAUSES",
                    severity=IssueSeverity.ERROR,
                    message=finding.summary,
                    field_name=finding.conflict_dimension,
                )
            )
        res.semantic_status = SemanticVerificationStatus.FLAGGED_CONFLICT
        if res.rule is not None and res.rule.rule_type != RuleType.DOCUMENT_APPLICABILITY:
            res.verification_status = VerificationStatus.UNVERIFIED
            res.rule = res.rule.model_copy(
                update={"verification_status": VerificationStatus.UNVERIFIED}
            )
            res.compiled_rule_schema = build_compiled_rule_schema(res.rule)


def _record_conflict(
    findings: list[ConflictingClauseFinding],
    seen_keys: set[tuple[str, str, str]],
    res_a: VerifiedRuleResult,
    res_b: VerifiedRuleResult,
    *,
    severity: Literal["blocking_rule_conflict", "document_metadata_warning"],
    is_blocking: bool,
    dimension: str,
    val_a: str,
    val_b: str,
    summary: str,
    mutate_results: bool,
) -> None:
    r1, r2 = res_a.rule, res_b.rule
    assert r1 is not None and r2 is not None
    key = (r1.rule_id, r2.rule_id, dimension)
    if key in seen_keys:
        return
    seen_keys.add(key)
    finding = ConflictingClauseFinding(
        conflict_severity=severity,
        is_blocking=is_blocking,
        conflict_dimension=dimension,
        rule_type=r1.rule_type.value,
        rule_a_id=r1.rule_id,
        page_a=res_a.matched_page_number or r1.citations[0].page_number,
        quote_a=r1.citations[0].source_quote,
        value_a=val_a,
        crop_url_a=res_a.crop_image_url,
        rule_b_id=r2.rule_id,
        page_b=res_b.matched_page_number or r2.citations[0].page_number,
        quote_b=r2.citations[0].source_quote,
        value_b=val_b,
        crop_url_b=res_b.crop_image_url,
        summary=summary,
    )
    findings.append(finding)
    if mutate_results:
        _mark_pair_conflicting(res_a, res_b, finding)


def detect_conflicting_clauses(
    results: list[VerifiedRuleResult],
    *,
    document: DocumentRecord | None = None,
    mutate_results: bool = True,
) -> list[ConflictingClauseFinding]:
    """Deterministically detect contradictory clauses within the same contract PDF.

    Compares only rules sharing `(rule_type, fee_subtype, normalized_card_variant)` with
    overlapping effective windows. Distinct sub-types (e.g., forex_markup vs dcc_markup)
    and distinct product variants (e.g., Tier A vs Tier B) never conflict.
    """
    _ = document
    findings: list[ConflictingClauseFinding] = []
    seen_keys: set[tuple[str, str, str]] = set()
    active_indices = [
        idx
        for idx, r in enumerate(results)
        if r.rule is not None and r.verification_status != VerificationStatus.REJECTED
    ]

    for pos_i in range(len(active_indices)):
        for pos_j in range(pos_i + 1, len(active_indices)):
            res_a = results[active_indices[pos_i]]
            res_b = results[active_indices[pos_j]]
            r1, r2 = res_a.rule, res_b.rule
            assert r1 is not None and r2 is not None
            if r1.rule_type != r2.rule_type:
                continue

            page_a = res_a.matched_page_number or r1.citations[0].page_number
            page_b = res_b.matched_page_number or r2.citations[0].page_number

            if r1.rule_type == RuleType.DOCUMENT_APPLICABILITY:
                if is_doc_date_statement(r1) and is_doc_date_statement(r2):
                    val_a, val_b = summarize_rule_value(r1), summarize_rule_value(r2)
                    if val_a.strip().lower() != val_b.strip().lower():
                        _record_conflict(
                            findings,
                            seen_keys,
                            res_a,
                            res_b,
                            severity="document_metadata_warning",
                            is_blocking=False,
                            dimension="effective_or_publication_dates",
                            val_a=val_a,
                            val_b=val_b,
                            summary=(
                                f"CONFLICTING_CLAUSES: Document states contradictory dates across "
                                f"Page {page_a} ({val_a}) and Page {page_b} ({val_b})."
                            ),
                            mutate_results=mutate_results,
                        )
                continue

            if resolve_rule_subtype(r1) != resolve_rule_subtype(r2):
                continue
            if resolve_rule_variant(r1) != resolve_rule_variant(r2):
                continue
            if is_undated_pre_revision_partition(r1, r2) or not dates_overlap(r1, r2):
                continue

            if (
                isinstance(r1.parameters, InterestRateParams)
                and isinstance(r2.parameters, InterestRateParams)
                and r1.parameters.interest_free_max_days is not None
                and r2.parameters.interest_free_max_days is not None
                and r1.parameters.interest_free_max_days != r2.parameters.interest_free_max_days
            ):
                val_a = f"{r1.parameters.interest_free_max_days} days"
                val_b = f"{r2.parameters.interest_free_max_days} days"
                _record_conflict(
                    findings,
                    seen_keys,
                    res_a,
                    res_b,
                    severity="blocking_rule_conflict",
                    is_blocking=True,
                    dimension="interest_free_max_days",
                    val_a=val_a,
                    val_b=val_b,
                    summary=(
                        f"CONFLICTING_CLAUSES: Contradictory interest-free credit period "
                        f"between {r1.rule_id} (Page {page_a}: {val_a}) and "
                        f"{r2.rule_id} (Page {page_b}: {val_b})."
                    ),
                    mutate_results=mutate_results,
                )

            ef1, ef2 = r1.effective_dates.effective_from, r2.effective_dates.effective_from
            eu1, eu2 = r1.effective_dates.effective_until, r2.effective_dates.effective_until
            if ef1 is not None and ef2 is not None and (ef1 != ef2 or eu1 != eu2):
                val_a, val_b = fmt_effective_window(r1), fmt_effective_window(r2)
                _record_conflict(
                    findings,
                    seen_keys,
                    res_a,
                    res_b,
                    severity="blocking_rule_conflict",
                    is_blocking=True,
                    dimension="effective_dates",
                    val_a=val_a,
                    val_b=val_b,
                    summary=(
                        f"CONFLICTING_CLAUSES: Overlapping {r1.rule_type.value} clauses declare "
                        f"differing effective date windows — {r1.rule_id} (Page {page_a}: {val_a}) "
                        f"vs {r2.rule_id} (Page {page_b}: {val_b})."
                    ),
                    mutate_results=mutate_results,
                )

            if r1.parameters.model_dump(mode="json") != r2.parameters.model_dump(mode="json"):
                dim = CONFLICT_DIMENSIONS.get(r1.rule_type, "fee_or_rate_parameters")
                val_a, val_b = summarize_rule_value(r1), summarize_rule_value(r2)
                _record_conflict(
                    findings,
                    seen_keys,
                    res_a,
                    res_b,
                    severity="blocking_rule_conflict",
                    is_blocking=True,
                    dimension=dim,
                    val_a=val_a,
                    val_b=val_b,
                    summary=(
                        f"CONFLICTING_CLAUSES: Conflicting {r1.rule_type.value} clauses "
                        f"{r1.rule_id} (Page {page_a}: {val_a}) vs "
                        f"{r2.rule_id} (Page {page_b}: {val_b}) have overlapping or unestablished effective dates."
                    ),
                    mutate_results=mutate_results,
                )

    return findings
