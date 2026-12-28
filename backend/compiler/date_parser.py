"""Strict calendar date parsing and structural table-footer date resolution.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
100% issuer-agnostic: uses only general typographic/outline structure (never hardcoded
bank names or issuer-specific section titles) and refuses to guess ambiguous dates.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from backend.compiler.normalization import normalize_whitespace
from backend.schemas.rules import RuleType

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_EFF_CUE = (
    r"(?:with\s+effect\s+from|w\.?\s*e\.?\s*f\.?|effective\s+from|"
    r"effective|applicable\s+from|applicable\s+w\.?\s*e\.?\s*f\.?)"
)
_MONTH_PAT = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_EXPLICIT_EFF_ISO_RE = re.compile(
    rf"(?P<full>{_EFF_CUE}\s*[:\-]?\s*(?P<iso>\d{{4}}-\d{{2}}-\d{{2}}))\b", re.IGNORECASE
)
_EXPLICIT_EFF_DMY_RE = re.compile(
    rf"(?P<full>{_EFF_CUE}\s*[:\-]?\s*(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+"
    rf"(?P<month>{_MONTH_PAT})\.?[,.\s'\u2018\u2019\-]+(?P<year>\d{{2,4}}))\b",
    re.IGNORECASE,
)
_EXPLICIT_EFF_MDY_RE = re.compile(
    rf"(?P<full>{_EFF_CUE}\s*[:\-]?\s*(?P<month>{_MONTH_PAT})\.?\s+"
    rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?[,.\s'\u2018\u2019\-]+(?P<year>\d{{2,4}}))\b",
    re.IGNORECASE,
)
_NON_EFFECTIVE_LABEL_RE = re.compile(
    r"\b(?:updated\s+on|last\s+updated|published\s+on|correct\s+as\s+on|version\s+\d)\b",
    re.IGNORECASE,
)
_PRE_REVISION_LABEL_RE = re.compile(
    r"\b(?:current|existing|prior|previous|old|pre[\-\s]?revision)\b", re.IGNORECASE
)
_OUTLINE_HEADING_RE = re.compile(
    r"^[ \t]*(?:"
    r"(?:[ivx]{1,4}|[a-z])\.\s+[A-Z]"
    r"|[A-Za-z]\)\s+[A-Z]"
    r"|(?:Section|Clause|Schedule|Part)\s+[A-Z0-9]+\b"
    r"|\d+\.\s+[A-Z][^\n]{4,70}:\s*$"
    r")"
)
_ALL_CAPS_HEADING_RE = re.compile(r"^[A-Z]{2,}(?:[ &/\-]+[A-Z]{2,})+:?$")
_PAREN_BLOCK_RE = re.compile(r"\(([^()]{4,80})\)")
_NUMBERED_EXCEPTION_PREFIX_RE = re.compile(r"(?:^|\n)[ \t]*\d+\.\s+")
_STANDALONE_FOOTER_LINE_RE = re.compile(
    rf"^[ \t]*(?:note\s*:\s*)?(?:new\s+changes\s+|revised\s+)?{_EFF_CUE}\b", re.IGNORECASE
)
_CHAR_FOLD: dict[str, str] = {
    "\u00a0": " ", "\u2013": "-", "\u2014": "-",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
}


def parse_iso_date_strict(raw: str | None) -> tuple[date | None, str | None]:
    """Accept strict YYYY-MM-DD only; never invent or infer missing date parts."""
    if raw is None:
        return None, None
    s = raw.strip()
    if not s:
        return None, None
    if not _ISO_DATE_RE.match(s):
        return None, f"Date {s!r} is not strict ISO YYYY-MM-DD; refusing to guess."
    try:
        return date.fromisoformat(s), None
    except ValueError:
        return None, f"Calendar date {s!r} is invalid."


def _parse_year_str(raw_year: str) -> int | None:
    if len(raw_year) == 4:
        yr = int(raw_year)
        return yr if 1990 <= yr <= 2100 else None
    return 2000 + int(raw_year) if len(raw_year) == 2 else None


def parse_explicit_effective_date_text(text: str | None) -> tuple[date, str] | None:
    """Deterministically parse an explicit full calendar date preceded by an effective-date cue.

    Refuses month-only strings, ambiguous numeric slash dates, 'Updated on', 'Last updated',
    'Published on', 'Version ... Dated', and 'correct as on' headers.
    """
    if not text or not text.strip():
        return None
    norm = normalize_whitespace(text)

    m_iso = _EXPLICIT_EFF_ISO_RE.search(norm)
    if m_iso:
        try:
            return date.fromisoformat(m_iso.group("iso")), m_iso.group("full").strip()
        except ValueError:
            return None

    for pattern in (_EXPLICIT_EFF_DMY_RE, _EXPLICIT_EFF_MDY_RE):
        match = pattern.search(norm)
        if not match:
            continue
        month = _MONTH_MAP.get(match.group("month").lower())
        year = _parse_year_str(match.group("year"))
        if month is not None and year is not None:
            try:
                return date(year, month, int(match.group("day"))), match.group("full").strip()
            except ValueError:
                return None

    return None


def _is_structural_heading_line(line: str) -> bool:
    """Detect general structural outline or ALL-CAPS section headings without splitting table cells."""
    stripped = line.strip()
    if not stripped or len(stripped) > 80:
        return False
    return bool(_OUTLINE_HEADING_RE.match(line) or _ALL_CAPS_HEADING_RE.match(stripped))


def _find_section_boundaries(page_text: str) -> list[int]:
    """Return character offsets of structural section headings within page_text."""
    offsets: list[int] = []
    pos = 0
    for line in page_text.splitlines(keepends=True):
        if _is_structural_heading_line(line):
            offsets.append(pos)
        pos += len(line)
    return offsets


def _locate_quote_span_in_text(page_text: str, quote: str) -> tuple[int, int] | None:
    """Locate source_quote inside page_text returning original character offsets."""
    if not page_text or not quote:
        return None
    exact_pos = page_text.find(quote)
    if exact_pos >= 0:
        return exact_pos, exact_pos + len(quote)

    norm_quote = normalize_whitespace(quote)
    if not norm_quote:
        return None

    norm_chars: list[str] = []
    orig_idx: list[int] = []
    in_ws = True
    for idx, ch in enumerate(page_text):
        mapped = _CHAR_FOLD.get(ch, ch)
        if mapped.isspace():
            if not in_ws:
                norm_chars.append(" ")
                orig_idx.append(idx)
                in_ws = True
        else:
            norm_chars.append(mapped)
            orig_idx.append(idx)
            in_ws = False
    if norm_chars and norm_chars[-1] == " ":
        norm_chars.pop()
        orig_idx.pop()

    pos = "".join(norm_chars).find(norm_quote)
    if pos < 0:
        return None
    return orig_idx[pos], orig_idx[pos + len(norm_quote) - 1] + 1


def _local_section_slice(page_text: str, q_start: int, q_end: int) -> tuple[int, int]:
    """Return [sec_start, sec_end] bounding the section/table containing [q_start, q_end]."""
    boundaries = _find_section_boundaries(page_text)
    prior = [b for b in boundaries if b <= q_start]
    sec_start = prior[-1] if prior else max(0, q_start - 300)
    following = [b for b in boundaries if b >= q_end]
    sec_end = min(len(page_text), q_end + 800, following[0]) if following else min(len(page_text), q_end + 800)
    return sec_start, sec_end


def _is_inside_numbered_exception(local_block: str, match_start: int) -> bool:
    lookback = local_block[max(0, match_start - 220) : match_start]
    numbered_hits = list(_NUMBERED_EXCEPTION_PREFIX_RE.finditer(lookback))
    if not numbered_hits:
        return False
    between = lookback[numbered_hits[-1].start() :]
    return "\n\n" not in between and not _find_section_boundaries(between)


def extract_verified_table_footer_date(
    page_text: str,
    source_quote: str,
    *,
    raw_date_text: str | None = None,
    rule_type: RuleType | None = None,
) -> tuple[date, str, Literal["explicit_clause", "table_footer"]] | None:
    """Resolve a verbatim-verified effective date from the clause's local page/table footer.

    Refuses non-effective labels, undated pre-revision columns, numbered variant exceptions,
    unbound '#(wef ...)' footnotes, and ambiguous multi-date sections.
    """
    if rule_type == RuleType.DOCUMENT_APPLICABILITY or not page_text or not source_quote:
        return None

    span = _locate_quote_span_in_text(page_text, source_quote)
    if span is None:
        return None
    q_start, q_end = span
    sec_start, sec_end = _local_section_slice(page_text, q_start, q_end)
    local_block = page_text[sec_start:sec_end]
    norm_quote = normalize_whitespace(source_quote)
    norm_block = normalize_whitespace(local_block)

    if raw_date_text and raw_date_text.strip():
        parsed_raw = parse_explicit_effective_date_text(raw_date_text)
        if parsed_raw is None:
            if _PRE_REVISION_LABEL_RE.search(raw_date_text) or _NON_EFFECTIVE_LABEL_RE.search(
                raw_date_text
            ):
                return None
        else:
            d_raw, matched_phrase = parsed_raw
            norm_matched = normalize_whitespace(matched_phrase).lower()
            idx_in_block = norm_block.lower().find(norm_matched)
            if idx_in_block >= 0:
                if "#" in norm_block[max(0, idx_in_block - 4) : idx_in_block] and "#" not in source_quote:
                    return None
                kind: Literal["explicit_clause", "table_footer"] = (
                    "explicit_clause" if norm_matched in norm_quote.lower() else "table_footer"
                )
                return d_raw, raw_date_text.strip(), kind

    candidates: dict[date, tuple[str, Literal["explicit_clause", "table_footer"]]] = {}
    q_rel_start, q_rel_end = q_start - sec_start, q_end - sec_start

    for m in _PAREN_BLOCK_RE.finditer(local_block):
        inner = m.group(1)
        if _NON_EFFECTIVE_LABEL_RE.search(inner) or _PRE_REVISION_LABEL_RE.search(inner):
            continue
        parsed = parse_explicit_effective_date_text(inner)
        if parsed is None:
            continue
        if "#" in local_block[max(0, m.start() - 3) : m.start()] and "#" not in source_quote:
            continue
        in_quote = (m.start() >= q_rel_start and m.end() <= q_rel_end) or (
            normalize_whitespace(m.group(0)).lower() in norm_quote.lower()
        )
        if not in_quote and _is_inside_numbered_exception(local_block, m.start()):
            continue
        src_kind: Literal["explicit_clause", "table_footer"] = (
            "explicit_clause" if in_quote else "table_footer"
        )
        candidates[parsed[0]] = (normalize_whitespace(m.group(0)), src_kind)

    for line in local_block[q_rel_end:].splitlines():
        stripped = line.strip()
        if (
            not stripped
            or len(stripped) > 90
            or (stripped.startswith("#") and "#" not in source_quote)
            or _NON_EFFECTIVE_LABEL_RE.search(stripped)
            or _PRE_REVISION_LABEL_RE.search(stripped)
            or not _STANDALONE_FOOTER_LINE_RE.match(stripped)
        ):
            continue
        parsed = parse_explicit_effective_date_text(stripped)
        if parsed is not None:
            candidates.setdefault(parsed[0], (normalize_whitespace(stripped), "table_footer"))

    if len(candidates) == 1:
        only_date, (raw_txt, src_kind) = next(iter(candidates.items()))
        return only_date, raw_txt, src_kind
    return None
