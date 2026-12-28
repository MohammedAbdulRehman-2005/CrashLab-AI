"""Deterministic textual quotation and structured table-row evidence grounding.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Checks exact/normalized verbatim quote presence on the cited PDF page, detects
wrong-page citations, and verifies that tabular values co-occur in the same row.
"""

from __future__ import annotations

from backend.compiler.normalization import normalize_whitespace
from backend.schemas.common import TableMatchStatus, TextualMatchStatus
from backend.schemas.evidence import PageEvidence
from backend.schemas.rules import TableReference
from backend.schemas.verification import IssueSeverity, VerificationIssue


def verify_textual_quote(
    quote: str,
    cited_page: int,
    pages_by_num: dict[int, PageEvidence],
) -> tuple[TextualMatchStatus, int | None, tuple[int, int] | None, list[VerificationIssue]]:
    """Verify whether `quote` appears verbatim or whitespace-normalized on `cited_page`."""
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

    norm_quote = normalize_whitespace(quote)
    norm_page = normalize_whitespace(page.text)
    if norm_quote and norm_quote in norm_page:
        norm_pos = norm_page.find(norm_quote)
        return (
            TextualMatchStatus.NORMALIZED_MATCH,
            cited_page,
            (norm_pos, norm_pos + len(norm_quote)),
            issues,
        )

    for other_num, other_page in pages_by_num.items():
        if other_num == cited_page or not other_page.has_text_layer:
            continue
        if norm_quote and norm_quote in normalize_whitespace(other_page.text):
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
    return normalize_whitespace(text).lower().replace(",", "")


def verify_table_association(
    table_ref: TableReference | None,
    page: PageEvidence | None,
) -> tuple[TableMatchStatus, list[VerificationIssue]]:
    """Verify that expected cell values and row key co-occur in the same extracted row."""
    issues: list[VerificationIssue] = []
    if table_ref is None:
        return TableMatchStatus.NOT_APPLICABLE, issues
    if page is None or not page.tables:
        issues.append(
            VerificationIssue(
                code="table_not_found",
                severity=IssueSeverity.WARNING,
                message=(
                    "Rule cites a table reference, but no structured tables were extracted on that page."
                ),
                field_name="table_ref",
            )
        )
        return TableMatchStatus.TABLE_NOT_FOUND, issues

    expected_vals = [_norm_cell_token(v) for v in table_ref.expected_cell_values if v.strip()]
    row_key = _norm_cell_token(table_ref.row_key_text) if table_ref.row_key_text else ""
    if not expected_vals and not row_key:
        return TableMatchStatus.NOT_APPLICABLE, issues

    for table in page.tables:
        for row in [table.headers, *table.rows]:
            row_joined = " | ".join(_norm_cell_token(c) for c in row)
            key_ok = (not row_key) or (row_key in row_joined)
            if key_ok and all(tok in row_joined for tok in expected_vals):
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
