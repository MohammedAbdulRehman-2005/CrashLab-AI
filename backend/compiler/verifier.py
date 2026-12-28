"""Evidence Verifier: textual grounding, table row checks, PyMuPDF bbox crops, and conflicts.

CRITICAL DISTINCTION:
- `textual_match_status` checks whether a verbatim/normalized quote exists on the cited page.
- `table_match_status` checks whether tabular values co-occur in the SAME extracted row.
- `semantic_status` is explicitly kept separate (`not_performed_requires_review_or_verifier_model`
  unless flagged incomplete/conflicting) — substring match NEVER claims semantic proof!
- `quote_bbox` & `crop_image_url` are populated from the actual registered PDF on disk via
  `backend.acquisition.cropper` (never guessed or fabricated).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from backend.acquisition.cropper import locate_quotes_batch
from backend.compiler.contract_compiler import (
    build_compiled_rule_schema,
    detect_conflicting_clauses,
)
from backend.compiler.dsl import lower_raw_rule, parse_iso_date_strict
from backend.schemas.common import (
    RuleOrigin,
    SemanticVerificationStatus,
    TableMatchStatus,
    TextualMatchStatus,
    VerificationStatus,
)
from backend.schemas.evidence import DocumentRecord, PageEvidence
from backend.schemas.extraction import ExtractionEnvelope
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleType,
    TableReference,
    TaxRuleParams,
)
from backend.schemas.verification import (
    ConflictingClauseFinding,
    IssueSeverity,
    VerificationIssue,
    VerifiedRuleResult,
)
from backend.security.prompt_guard import detect_prompt_injection_signals


def _normalize_ws(text: str) -> str:
    return " ".join(
        text.replace("\u00a0", " ")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .split()
    )


def verify_textual_quote(
    quote: str,
    cited_page: int,
    pages_by_num: dict[int, PageEvidence],
) -> tuple[TextualMatchStatus, int | None, tuple[int, int] | None, list[VerificationIssue]]:
    issues: list[VerificationIssue] = []
    if cited_page not in pages_by_num:
        issues.append(
            VerificationIssue(
                code="page_out_of_range",
                severity=IssueSeverity.ERROR,
                message=f"Cited page {cited_page} does not exist in document.",
                field_name="page_number",
            )
        )
        return TextualMatchStatus.PAGE_OUT_OF_RANGE, None, None, issues

    page = pages_by_num[cited_page]
    if not page.has_text_layer:
        issues.append(
            VerificationIssue(
                code="text_layer_unavailable",
                severity=IssueSeverity.WARNING,
                message=(
                    f"Page {cited_page} has no extractable text layer (likely scanned); "
                    "cannot verify quotation deterministically."
                ),
                field_name="source_quote",
            )
        )
        return TextualMatchStatus.TEXT_LAYER_UNAVAILABLE, cited_page, None, issues

    pos = page.text.find(quote)
    if pos >= 0:
        return TextualMatchStatus.EXACT_MATCH, cited_page, (pos, pos + len(quote)), issues

    norm_quote = _normalize_ws(quote)
    norm_page = _normalize_ws(page.text)
    if norm_quote and norm_quote in norm_page:
        norm_pos = norm_page.find(norm_quote)
        return (
            TextualMatchStatus.NORMALIZED_MATCH,
            cited_page,
            (norm_pos, norm_pos + len(norm_quote)),
            issues,
        )

    # Check if quote actually lives on a different page (wrong page reference detection)
    for other_num, other_page in pages_by_num.items():
        if other_num == cited_page or not other_page.has_text_layer:
            continue
        if norm_quote and norm_quote in _normalize_ws(other_page.text):
            issues.append(
                VerificationIssue(
                    code="wrong_page_reference",
                    severity=IssueSeverity.ERROR,
                    message=(
                        f"Quote was not found on cited page {cited_page}, "
                        f"but matched on page {other_num}."
                    ),
                    field_name="page_number",
                )
            )
            return TextualMatchStatus.DOCUMENT_MISMATCH, other_num, None, issues

    issues.append(
        VerificationIssue(
            code="quote_not_found",
            severity=IssueSeverity.ERROR,
            message=f"Source quote not found on page {cited_page} or elsewhere in document.",
            field_name="source_quote",
        )
    )
    return TextualMatchStatus.NOT_FOUND, None, None, issues


def _norm_cell_token(text: str) -> str:
    return _normalize_ws(text).lower().replace(",", "")


def verify_table_association(
    table_ref: TableReference | None,
    page: PageEvidence | None,
) -> tuple[TableMatchStatus, list[VerificationIssue]]:
    issues: list[VerificationIssue] = []
    if table_ref is None:
        return TableMatchStatus.NOT_APPLICABLE, issues
    if page is None or not page.tables:
        issues.append(
            VerificationIssue(
                code="table_not_found",
                severity=IssueSeverity.WARNING,
                message="Rule cites a table reference, but no structured tables were extracted on that page.",
                field_name="table_ref",
            )
        )
        return TableMatchStatus.TABLE_NOT_FOUND, issues

    expected_vals = [_norm_cell_token(v) for v in table_ref.expected_cell_values if v.strip()]
    row_key = _norm_cell_token(table_ref.row_key_text) if table_ref.row_key_text else ""
    if not expected_vals and not row_key:
        return TableMatchStatus.NOT_APPLICABLE, issues

    for table in page.tables:
        all_rows = [table.headers] + table.rows
        for row in all_rows:
            row_joined = " | ".join(_norm_cell_token(c) for c in row)
            key_ok = (not row_key) or (row_key in row_joined)
            vals_ok = all(tok in row_joined for tok in expected_vals)
            if key_ok and vals_ok:
                return TableMatchStatus.ROW_VERIFIED, issues

    issues.append(
        VerificationIssue(
            code="table_row_mismatch",
            severity=IssueSeverity.ERROR,
            message=(
                "Expected table values do not co-occur within the same extracted table row "
                "(possible cross-row mixup or misread table)."
            ),
            field_name="table_ref",
        )
    )
    return TableMatchStatus.ROW_MISMATCH, issues


def validate_rule_semantics_and_bounds(rule: FinancialRule) -> list[VerificationIssue]:
    """Deterministic structural & financial-domain sanity validation."""
    issues: list[VerificationIssue] = []
    p = rule.parameters

    # Prompt injection check inside extracted rule text fields
    joined_fields = " ".join(
        [rule.summary, *rule.exceptions, *rule.prerequisites, rule.citations[0].source_quote]
    )
    inj_hits = detect_prompt_injection_signals(joined_fields)
    if inj_hits:
        issues.append(
            VerificationIssue(
                code="prompt_injection_in_rule",
                severity=IssueSeverity.ERROR,
                message=f"Rule contains prompt-injection pattern(s): {', '.join(inj_hits)}.",
            )
        )

    # Check for forbidden code-like patterns in text fields
    if re.search(r"\b(?:def\s+\w+\(|lambda\s+|eval\(|exec\(|__import__)\b", joined_fields):
        issues.append(
            VerificationIssue(
                code="suspicious_code_fragment",
                severity=IssueSeverity.ERROR,
                message="Rule contains executable-code pattern; rejected by compiler safety policy.",
            )
        )

    if isinstance(p, JoiningFeeParams):
        if p.amount_inr is not None and p.amount_inr < 0:
            issues.append(VerificationIssue(code="negative_fee", severity=IssueSeverity.ERROR, message="Negative joining fee."))
        if p.percent_of_limit is not None and (p.percent_of_limit < 0 or p.percent_of_limit > 100):
            issues.append(VerificationIssue(code="invalid_percentage", severity=IssueSeverity.ERROR, message="Joining fee percent out of [0, 100]."))
    elif isinstance(p, RenewalFeeParams):
        if p.amount_inr < 0:
            issues.append(VerificationIssue(code="negative_fee", severity=IssueSeverity.ERROR, message="Negative renewal fee."))
    elif isinstance(p, AnnualFeeWaiverParams):
        if p.spend_threshold_inr <= 0:
            issues.append(VerificationIssue(code="invalid_threshold", severity=IssueSeverity.ERROR, message="Waiver spend threshold must be > 0."))
    elif isinstance(p, LateFeeSlabParams):
        sorted_slabs = sorted(p.slabs, key=lambda s: s.min_amount_inr)
        for i in range(len(sorted_slabs)):
            curr = sorted_slabs[i]
            if curr.fee_percent is not None and curr.fee_percent > 100:
                issues.append(
                    VerificationIssue(
                        code="invalid_percentage",
                        severity=IssueSeverity.ERROR,
                        message=f"Late fee slab {i} percentage exceeds 100%.",
                    )
                )
            if i + 1 < len(sorted_slabs):
                nxt = sorted_slabs[i + 1]
                if curr.max_amount_inr is None:
                    issues.append(
                        VerificationIssue(
                            code="overlapping_slab",
                            severity=IssueSeverity.ERROR,
                            message=f"Unbounded slab {i} precedes slab {i+1}.",
                            field_name="slabs",
                        )
                    )
                elif nxt.min_amount_inr < curr.max_amount_inr:
                    issues.append(
                        VerificationIssue(
                            code="overlapping_slab",
                            severity=IssueSeverity.ERROR,
                            message=(
                                f"Slab {i} upper bound ({curr.max_amount_inr}) overlaps "
                                f"slab {i+1} lower bound ({nxt.min_amount_inr})."
                            ),
                            field_name="slabs",
                        )
                    )
                elif (
                    nxt.min_amount_inr == curr.max_amount_inr
                    and curr.max_inclusive
                    and nxt.min_inclusive
                ):
                    issues.append(
                        VerificationIssue(
                            code="overlapping_slab_boundary",
                            severity=IssueSeverity.ERROR,
                            message=(
                                f"Boundary {curr.max_amount_inr} is inclusively claimed by both "
                                f"slab {i} and slab {i+1}."
                            ),
                            field_name="slabs",
                        )
                    )
    elif isinstance(p, InterestRateParams):
        if p.monthly_rate_percent is not None and (p.monthly_rate_percent < 0 or p.monthly_rate_percent > 15):
            issues.append(
                VerificationIssue(
                    code="implausible_interest_rate",
                    severity=IssueSeverity.ERROR,
                    message=f"Monthly interest rate {p.monthly_rate_percent}% outside sane [0, 15]% bound.",
                    field_name="monthly_rate_percent",
                )
            )
        if p.annual_apr_percent is not None and (p.annual_apr_percent < 0 or p.annual_apr_percent > 120):
            issues.append(
                VerificationIssue(
                    code="implausible_interest_rate",
                    severity=IssueSeverity.ERROR,
                    message=f"Annual APR {p.annual_apr_percent}% outside sane [0, 120]% bound.",
                    field_name="annual_apr_percent",
                )
            )
    elif isinstance(p, MinimumAmountDueParams):
        if p.percent_of_retail_due is not None and (p.percent_of_retail_due < 0 or p.percent_of_retail_due > 100):
            issues.append(VerificationIssue(code="invalid_percentage", severity=IssueSeverity.ERROR, message="MAD percentage outside [0, 100]."))
        if p.flat_floor_inr is not None and p.flat_floor_inr < 0:
            issues.append(VerificationIssue(code="negative_fee", severity=IssueSeverity.ERROR, message="Negative MAD flat floor."))
    elif isinstance(p, CashAdvanceChargeParams):
        if p.fee_percent is not None and (p.fee_percent < 0 or p.fee_percent > 25):
            issues.append(VerificationIssue(code="invalid_percentage", severity=IssueSeverity.ERROR, message="Cash advance % outside [0, 25]."))
        if p.min_fee_inr is not None and p.max_fee_inr is not None and p.min_fee_inr > p.max_fee_inr:
            issues.append(VerificationIssue(code="inverted_bounds", severity=IssueSeverity.ERROR, message="Cash advance min_fee_inr > max_fee_inr."))
    elif isinstance(p, ForeignTransactionFeeParams):
        if p.markup_percent < 0 or p.markup_percent > 20:
            issues.append(VerificationIssue(code="invalid_percentage", severity=IssueSeverity.ERROR, message="Forex markup % outside [0, 20]."))
    elif isinstance(p, CashbackLimitParams):
        if p.rate_percent is not None and (p.rate_percent < 0 or p.rate_percent > 50):
            issues.append(VerificationIssue(code="invalid_percentage", severity=IssueSeverity.ERROR, message="Cashback rate % outside [0, 50]."))
    elif isinstance(p, TaxRuleParams):
        if p.rate_percent < 0 or p.rate_percent > 28:
            issues.append(VerificationIssue(code="invalid_tax_rate", severity=IssueSeverity.ERROR, message="Indian GST rate outside [0, 28]%."))

    # Missing effective dates warning (do NOT invent dates!)
    if (
        rule.rule_type != RuleType.DOCUMENT_APPLICABILITY
        and rule.effective_dates.effective_from is None
    ):
        issues.append(
            VerificationIssue(
                code="missing_effective_date",
                severity=IssueSeverity.WARNING,
                message=(
                    "No explicit effective_from date established; date-aware interpreter "
                    "will abstain unless applicability date is verified."
                ),
                field_name="effective_dates",
            )
        )

    return issues


def _load_pdf_bytes_if_available(document: DocumentRecord) -> bytes | None:
    try:
        fp = Path(document.file_path)
        if fp.is_file():
            return fp.read_bytes()
    except OSError:
        return None
    return None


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
    pdf_bytes = _load_pdf_bytes_if_available(document)

    pub_date, pub_err = parse_iso_date_strict(envelope.publication_date)
    doc_eff_from, ef_err = parse_iso_date_strict(envelope.effective_from)
    doc_eff_until, eu_err = parse_iso_date_strict(envelope.effective_until)
    for err in (pub_err, ef_err, eu_err):
        if err:
            warnings.append(err)
    # Fall back to explicitly established document-level dates from the registry when envelope omits them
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

        has_error = any(i.severity == IssueSeverity.ERROR for i in all_issues)
        has_missing_date = any(i.code == "missing_effective_date" for i in all_issues)
        has_incomplete = any(i.code == "incomplete_rule" for i in all_issues)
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
        elif (
            has_error
            or text_status
            in {
                TextualMatchStatus.NOT_FOUND,
                TextualMatchStatus.PAGE_OUT_OF_RANGE,
                TextualMatchStatus.DOCUMENT_MISMATCH,
            }
            or table_status == TableMatchStatus.ROW_MISMATCH
        ):
            ver_status = VerificationStatus.REJECTED
            sem_status = SemanticVerificationStatus.NOT_PERFORMED
        elif (
            text_status == TextualMatchStatus.TEXT_LAYER_UNAVAILABLE
            or has_table_warn
            or has_missing_date
        ):
            ver_status = VerificationStatus.UNVERIFIED
            sem_status = (
                SemanticVerificationStatus.FLAGGED_INCOMPLETE
                if text_status == TextualMatchStatus.TEXT_LAYER_UNAVAILABLE
                else SemanticVerificationStatus.NOT_PERFORMED
            )
        else:
            ver_status = VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
            sem_status = SemanticVerificationStatus.NOT_PERFORMED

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

    # Batch-locate exact PyMuPDF quote bboxes & crop URLs with a single PDF open
    if pdf_bytes is not None and results:
        batch_indices: list[int] = []
        batch_reqs: list[tuple[int, str]] = []
        for idx, (res_item, raw_item) in enumerate(zip(results, envelope.extracted_rules)):
            if (
                res_item.matched_page_number is not None
                and res_item.textual_match_status
                in {TextualMatchStatus.EXACT_MATCH, TextualMatchStatus.NORMALIZED_MATCH}
            ):
                batch_indices.append(idx)
                batch_reqs.append((res_item.matched_page_number, raw_item.source_quote))
        if batch_reqs:
            try:
                located = locate_quotes_batch(pdf_bytes, document.document_id, batch_reqs)
                for idx, (q_bbox, c_url, m_strat, is_approx) in zip(batch_indices, located):
                    results[idx].quote_bbox = q_bbox
                    results[idx].crop_image_url = c_url
                    results[idx].match_strategy = m_strat
                    results[idx].is_approximate_match = is_approx
            except Exception:
                pass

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
