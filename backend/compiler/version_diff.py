"""Deterministic field-level before-vs-after contract version differencing.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Compares verified rules across two registered contract versions with verbatim citations.
"""

from __future__ import annotations

from backend.acquisition.registry import ContractRegistry
from backend.compiler.version_catalog import (
    best_report_for_document,
    build_version_summary,
)
from backend.schemas.charge_verification import ContractDiffResponse, RuleFieldDiff
from backend.schemas.common import VerificationStatus
from backend.schemas.rules import FinancialRule, LateFeeSlabParams, RuleType
from backend.schemas.verification import CompilationReport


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

    rep_before = best_report_for_document(registry, doc_before.document_id)
    rep_after = best_report_for_document(registry, doc_after.document_id)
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
                    impact_summary=(
                        f"Prior {rb.rule_type.value} clause not present in newer version: {rb.summary}"
                    ),
                )
            )
            continue

        assert rb is not None and ra is not None
        fb = _flatten_params(rb)
        fa = _flatten_params(ra)
        any_field_changed = False

        for fname in sorted(set(fb) | set(fa)):
            vb, va = fb.get(fname), fa.get(fname)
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
