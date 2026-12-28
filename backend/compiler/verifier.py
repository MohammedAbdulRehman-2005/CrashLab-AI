"""Evidence Verifier orchestration: textual grounding, table checks, crops, and conflicts.

CRITICAL DISTINCTION:
- `textual_match_status` checks whether a verbatim/normalized quote exists on the cited page.
- `table_match_status` checks whether tabular values co-occur in the SAME extracted row.
- `semantic_status` is explicitly kept separate (`not_performed_requires_review_or_verifier_model`
  unless flagged incomplete/conflicting) — substring match NEVER claims semantic proof!
- `quote_bbox` & `crop_image_url` are populated from the actual registered PDF on disk via
  `backend.acquisition.cropper` (never guessed or fabricated).
"""

from __future__ import annotations

from datetime import date

from backend.acquisition.cropper import locate_quotes_batch
from backend.compiler.conflict_detector import (
    build_compiled_rule_schema,
    detect_conflicting_clauses,
)
from backend.compiler.date_parser import parse_iso_date_strict
from backend.compiler.evidence_grounding import (
    verify_table_association,
    verify_textual_quote,
)
from backend.compiler.normalization import load_pdf_bytes_if_available
from backend.compiler.rule_lowering import lower_raw_rule
from backend.compiler.rule_validator import validate_rule_semantics_and_bounds
from backend.schemas.common import (
    RuleOrigin,
    SemanticVerificationStatus,
    TableMatchStatus,
    TextualMatchStatus,
    VerificationStatus,
)
from backend.schemas.evidence import DocumentRecord, PageEvidence
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule
from backend.schemas.rules import FinancialRule
from backend.schemas.verification import (
    ConflictingClauseFinding,
    IssueSeverity,
    VerificationIssue,
    VerifiedRuleResult,
)

__all__ = [
    "validate_rule_semantics_and_bounds",
    "verify_extraction_envelope",
    "verify_extraction_envelope_with_conflicts",
    "verify_table_association",
    "verify_textual_quote",
]

_REJECTED_TEXT_STATUSES: frozenset[TextualMatchStatus] = frozenset(
    {
        TextualMatchStatus.NOT_FOUND,
        TextualMatchStatus.PAGE_OUT_OF_RANGE,
        TextualMatchStatus.DOCUMENT_MISMATCH,
    }
)


def _classify_rule_status(
    rule: FinancialRule | None,
    text_status: TextualMatchStatus,
    table_status: TableMatchStatus,
    issues: list[VerificationIssue],
) -> tuple[VerificationStatus, SemanticVerificationStatus]:
    has_error = any(i.severity == IssueSeverity.ERROR for i in issues)
    has_missing_date = any(i.code == "missing_effective_date" for i in issues)
    has_incomplete = any(i.code == "incomplete_rule" for i in issues)
    has_table_warn = table_status == TableMatchStatus.TABLE_NOT_FOUND

    if rule is None:
        ver_status = (
            VerificationStatus.UNVERIFIED
            if has_incomplete and not has_error
            else VerificationStatus.REJECTED
        )
        sem_status = (
            SemanticVerificationStatus.FLAGGED_INCOMPLETE
            if has_incomplete
            else SemanticVerificationStatus.NOT_PERFORMED
        )
        return ver_status, sem_status

    if (
        has_error
        or text_status in _REJECTED_TEXT_STATUSES
        or table_status == TableMatchStatus.ROW_MISMATCH
    ):
        return VerificationStatus.REJECTED, SemanticVerificationStatus.NOT_PERFORMED

    if (
        text_status == TextualMatchStatus.TEXT_LAYER_UNAVAILABLE
        or has_table_warn
        or has_missing_date
    ):
        sem_status = (
            SemanticVerificationStatus.FLAGGED_INCOMPLETE
            if text_status == TextualMatchStatus.TEXT_LAYER_UNAVAILABLE
            else SemanticVerificationStatus.NOT_PERFORMED
        )
        return VerificationStatus.UNVERIFIED, sem_status

    return VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL, SemanticVerificationStatus.NOT_PERFORMED


def _attach_quote_crops(
    results: list[VerifiedRuleResult],
    raw_rules: list[RawExtractedRule],
    document: DocumentRecord,
    pdf_bytes: bytes | None,
) -> None:
    if pdf_bytes is None or not results:
        return
    batch_indices: list[int] = []
    batch_reqs: list[tuple[int, str]] = []
    for idx, (res_item, raw_item) in enumerate(zip(results, raw_rules)):
        if res_item.matched_page_number is not None and res_item.textual_match_status in {
            TextualMatchStatus.EXACT_MATCH,
            TextualMatchStatus.NORMALIZED_MATCH,
        }:
            batch_indices.append(idx)
            batch_reqs.append((res_item.matched_page_number, raw_item.source_quote))
    if not batch_reqs:
        return
    try:
        located = locate_quotes_batch(pdf_bytes, document.document_id, batch_reqs)
        for idx, (q_bbox, c_url, m_strat, is_approx) in zip(batch_indices, located):
            results[idx].quote_bbox = q_bbox
            results[idx].crop_image_url = c_url
            results[idx].match_strategy = m_strat
            results[idx].is_approximate_match = is_approx
    except Exception:
        pass


def verify_extraction_envelope_with_conflicts(
    envelope: ExtractionEnvelope,
    document: DocumentRecord,
    pages: list[PageEvidence],
    origin: RuleOrigin,
) -> tuple[
    list[VerifiedRuleResult],
    list[ConflictingClauseFinding],
    date | None,
    date | None,
    date | None,
    list[str],
]:
    """Verify extracted rules, populate real PyMuPDF bboxes/crop URLs, and detect conflicts."""
    pages_by_num = {p.page_number: p for p in pages}
    warnings: list[str] = []
    pdf_bytes = load_pdf_bytes_if_available(document)

    pub_date, pub_err = parse_iso_date_strict(envelope.publication_date)
    doc_eff_from, ef_err = parse_iso_date_strict(envelope.effective_from)
    doc_eff_until, eu_err = parse_iso_date_strict(envelope.effective_until)
    for err in (pub_err, ef_err, eu_err):
        if err:
            warnings.append(err)

    pub_date = pub_date or document.publication_date
    doc_eff_from = doc_eff_from or document.effective_from
    doc_eff_until = doc_eff_until or document.effective_until
    if doc_eff_from is None:
        warnings.append("Document effective_from date is not explicitly established; stored as null.")

    results: list[VerifiedRuleResult] = []
    for raw in envelope.extracted_rules:
        text_status, matched_page, char_span, text_issues = verify_textual_quote(
            raw.source_quote, raw.page_number, pages_by_num
        )
        page_obj = pages_by_num.get(matched_page or raw.page_number)
        rule, lowering_issues = lower_raw_rule(
            raw,
            document=document,
            origin=origin,
            doc_effective_from=doc_eff_from,
            doc_effective_until=doc_eff_until,
            page=page_obj,
            doc_effective_date_source="document_header" if doc_eff_from is not None else None,
        )

        all_issues: list[VerificationIssue] = [*text_issues, *lowering_issues]
        table_status = TableMatchStatus.NOT_APPLICABLE
        if rule is not None:
            table_status, table_issues = verify_table_association(
                rule.citations[0].table_ref, page_obj
            )
            all_issues.extend(table_issues)
            all_issues.extend(validate_rule_semantics_and_bounds(rule))

        ver_status, sem_status = _classify_rule_status(rule, text_status, table_status, all_issues)
        if rule is not None:
            rule = rule.model_copy(update={"verification_status": ver_status})

        results.append(
            VerifiedRuleResult(
                rule=rule,
                raw_rule_id=raw.rule_id,
                rule_type=raw.rule_type,
                verification_status=ver_status,
                textual_match_status=text_status,
                table_match_status=table_status,
                semantic_status=sem_status,
                matched_page_number=matched_page,
                matched_char_span=char_span,
                quote_bbox=None,
                crop_image_url=None,
                raw_extracted_rule_json=raw.model_dump(mode="json"),
                compiled_rule_schema=build_compiled_rule_schema(rule),
                issues=all_issues,
            )
        )

    _attach_quote_crops(results, envelope.extracted_rules, document, pdf_bytes)
    conflicting_clauses = detect_conflicting_clauses(
        results, document=document, mutate_results=True
    )
    for finding in conflicting_clauses:
        warnings.append(finding.summary)

    return results, conflicting_clauses, pub_date, doc_eff_from, doc_eff_until, warnings


def verify_extraction_envelope(
    envelope: ExtractionEnvelope,
    document: DocumentRecord,
    pages: list[PageEvidence],
    origin: RuleOrigin,
) -> tuple[list[VerifiedRuleResult], date | None, date | None, date | None, list[str]]:
    """Backward-compatible wrapper returning (results, pub_date, eff_from, eff_until, warnings)."""
    results, _, pub_date, doc_eff_from, doc_eff_until, warnings = (
        verify_extraction_envelope_with_conflicts(envelope, document, pages, origin=origin)
    )
    return results, pub_date, doc_eff_from, doc_eff_until, warnings
