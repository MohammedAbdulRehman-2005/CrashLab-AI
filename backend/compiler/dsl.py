"""Typed rule lowering and strict Decimal/date normalization (zero eval/exec)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from backend.schemas.common import (
    EffectiveDateRange,
    EffectiveDateSource,
    RuleOrigin,
    UnitKind,
    VerificationStatus,
)
from backend.schemas.evidence import DocumentRecord, PageEvidence
from backend.schemas.extraction import RawExtractedRule
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    DocumentApplicabilityParams,
    FeeSlab,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestMethod,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleParams,
    RuleType,
    SourceCitation,
    TableReference,
    TaxRuleParams,
)
from backend.schemas.verification import IssueSeverity, VerificationIssue

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CARD_SUFFIX_RE = re.compile(
    r"\b(?:credit\s+cards|credit\s+card|debit\s+cards|debit\s+card|cards|card)\b"
)
_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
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
    rf"(?P<full>{_EFF_CUE}\s*[:\-]?\s*(?P<iso>\d{{4}}-\d{{2}}-\d{{2}}))\b",
    re.IGNORECASE,
)
_EXPLICIT_EFF_DMY_RE = re.compile(
    rf"(?P<full>{_EFF_CUE}\s*[:\-]?\s*(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+"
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
    r"\b(?:current|existing|prior|previous|old|pre[\-\s]?revision)\b",
    re.IGNORECASE,
)
_SECTION_BOUNDARY_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    r"(?:[ivx]{1,4}|[a-z])\.\s+[A-Z]"
    r"|[A-Z]\)\s+[A-Z]"
    r"|Dynamic\s+Currency\s+Conversion\b"
    r"|Foreign\s+currency\s+transactions\b"
    r"|Charges\s+in\s+case\s+of\s+default\b"
    r"|Other\s+Charges\s*&\s*Fees\b"
    r"|Cash\s+Advance\s*$"
    r"|Late\s+Payment\s*$"
    r"|Milestone\s+Benefit\b"
    r"|Rent\s+Pay\s+Transactions\b"
    r")"
)
_PAREN_BLOCK_RE = re.compile(r"\(([^()]{4,80})\)")
_NUMBERED_EXCEPTION_PREFIX_RE = re.compile(r"(?:^|\n)[ \t]*\d+\.\s+")
_STANDALONE_FOOTER_LINE_RE = re.compile(
    rf"^[ \t]*(?:note\s*:\s*)?(?:new\s+changes\s+|revised\s+)?{_EFF_CUE}\b",
    re.IGNORECASE,
)


def _norm_ws_compact(text: str) -> str:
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


def normalize_card_variant(
    raw_scope: str | None,
    *,
    issuer: str | None = None,
    product_name: str | None = None,
) -> str:
    """Normalize a card variant / product_scope string deterministically for scoped matching."""
    _ = product_name
    if not raw_scope or not raw_scope.strip():
        return "default"
    norm = _NON_ALNUM_RE.sub(" ", raw_scope.lower()).strip()
    if not norm:
        return "default"

    # Remove generic card suffixes first
    without_suffix = " ".join(_CARD_SUFFIX_RE.sub(" ", norm).split())
    if without_suffix:
        norm = without_suffix

    # Strip issuer name phrase (and short bank prefix if distinct from card name) when non-emptying
    if issuer and issuer.strip():
        iss_norm = _NON_ALNUM_RE.sub(" ", issuer.lower()).strip()
        issuer_phrases = [iss_norm]
        if iss_norm.endswith(" bank"):
            issuer_phrases.append(iss_norm[:-5].strip())
        elif iss_norm.endswith(" card"):
            issuer_phrases.append(iss_norm[:-5].strip())
        for phrase in issuer_phrases:
            if not phrase:
                continue
            cand = " ".join(re.sub(rf"\b{re.escape(phrase)}\b", " ", norm).split())
            if cand:
                norm = cand

    norm = " ".join(_CARD_SUFFIX_RE.sub(" ", norm).split())
    return norm if norm else "default"


def infer_fee_subtype(
    rule_type: RuleType,
    *,
    source_quote: str = "",
    summary: str = "",
    category: str | None = None,
    params: RuleParams | None = None,
) -> str:
    """Infer a general deterministic fee_subtype from verified clause attributes."""
    q = source_quote.lower()
    s = summary.lower()
    cat = (category or "").strip().lower()

    if rule_type == RuleType.FOREIGN_TRANSACTION_FEE:
        q_has_dcc = ("dynamic currency conversion" in q) or bool(re.search(r"\bdcc\b", q))
        q_has_forex = any(
            tok in q
            for tok in ("foreign currency", "forex", "fcc", "cross currency", "cross-currency")
        )
        if q_has_dcc and q_has_forex:
            return "forex_and_dcc"
        if q_has_dcc:
            return "dcc_markup"
        if q_has_forex or ("mark-up" in q or "markup" in q):
            return "forex_markup"

        cat_has_dcc = ("dcc" in cat) or ("dynamic currency" in cat)
        cat_has_forex = ("forex" in cat) or ("foreign" in cat)
        if cat_has_dcc and cat_has_forex:
            return "forex_and_dcc"
        if cat_has_dcc:
            return "dcc_markup"

        s_has_dcc = ("dynamic currency conversion" in s) or bool(re.search(r"\bdcc\b", s))
        s_has_forex = any(tok in s for tok in ("foreign currency", "forex", "fcc"))
        if s_has_dcc and not s_has_forex:
            return "dcc_markup"
        if (
            s_has_dcc
            and s_has_forex
            and isinstance(params, ForeignTransactionFeeParams)
            and params.dcc_markup_percent is not None
        ):
            return "forex_and_dcc"
        return "forex_markup"

    if rule_type == RuleType.CASHBACK_LIMIT:
        raw_cat = (
            params.category
            if isinstance(params, CashbackLimitParams)
            else (category or "general")
        )
        cleaned = " ".join(raw_cat.strip().lower().split())
        return cleaned or "general"

    if rule_type == RuleType.INTEREST_RATE:
        combined = f"{cat} {s}"
        if any(k in combined for k in ("promotional", "promo rate", "introductory")):
            return "promo_rate"
        if ("cash advance" in cat or "cash_advance" in cat) and (
            "revolving" not in cat and "retail" not in cat
        ):
            return "cash_advance_interest"
        if ("emi" in cat or "loan on credit card" in cat) and "revolving" not in cat:
            return "emi_interest"
        return "standard_revolving"

    if rule_type == RuleType.CASH_ADVANCE_CHARGE:
        if "domestic" in cat and "international" not in cat:
            return "domestic_atm"
        if "international" in cat and "domestic" not in cat:
            return "international_atm"
        return "default"

    return "default"


def _parse_year_str(raw_year: str) -> int | None:
    if len(raw_year) == 4:
        yr = int(raw_year)
        return yr if 1990 <= yr <= 2100 else None
    if len(raw_year) == 2:
        return 2000 + int(raw_year)
    return None


def parse_explicit_effective_date_text(text: str | None) -> tuple[date, str] | None:
    """Deterministically parse an explicit full calendar date preceded by an effective-date cue.

    Refuses month-only strings, 'Updated on', 'Last updated', 'Published on',
    'Version ... Dated', and 'correct as on' headers.
    """
    if not text or not text.strip():
        return None
    norm = _norm_ws_compact(text)

    # ISO with effective cue
    m_iso = _EXPLICIT_EFF_ISO_RE.search(norm)
    if m_iso:
        try:
            return date.fromisoformat(m_iso.group("iso")), m_iso.group("full").strip()
        except ValueError:
            return None

    # Day Month Year with effective cue (e.g. "w.e.f 1st August'24", "Effective 1st September 2024")
    m_dmy = _EXPLICIT_EFF_DMY_RE.search(norm)
    if m_dmy:
        day = int(m_dmy.group("day"))
        month = _MONTH_MAP.get(m_dmy.group("month").lower())
        year = _parse_year_str(m_dmy.group("year"))
        if month is not None and year is not None:
            try:
                return date(year, month, day), m_dmy.group("full").strip()
            except ValueError:
                return None

    # Month Day Year with effective cue (e.g. "w.e.f. Nov 15, 2024", "Charges w.e.f. Jan 15, 2026")
    m_mdy = _EXPLICIT_EFF_MDY_RE.search(norm)
    if m_mdy:
        day = int(m_mdy.group("day"))
        month = _MONTH_MAP.get(m_mdy.group("month").lower())
        year = _parse_year_str(m_mdy.group("year"))
        if month is not None and year is not None:
            try:
                return date(year, month, day), m_mdy.group("full").strip()
            except ValueError:
                return None

    return None


def _locate_quote_span_in_text(page_text: str, quote: str) -> tuple[int, int] | None:
    """Locate source_quote inside page_text returning original character offsets."""
    if not page_text or not quote:
        return None
    exact_pos = page_text.find(quote)
    if exact_pos >= 0:
        return exact_pos, exact_pos + len(quote)

    norm_quote = _norm_ws_compact(quote)
    if not norm_quote:
        return None

    # Build normalized string with exact index mapping back to page_text
    norm_chars: list[str] = []
    orig_idx: list[int] = []
    in_ws = True
    for idx, ch in enumerate(page_text):
        mapped = (
            " "
            if ch == "\u00a0"
            else "-"
            if ch in {"\u2013", "\u2014"}
            else "'"
            if ch in {"\u2018", "\u2019"}
            else '"'
            if ch in {"\u201c", "\u201d"}
            else ch
        )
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

    norm_page = "".join(norm_chars)
    pos = norm_page.find(norm_quote)
    if pos < 0:
        return None
    end_norm_idx = pos + len(norm_quote) - 1
    return orig_idx[pos], orig_idx[end_norm_idx] + 1


def _local_section_slice(page_text: str, q_start: int, q_end: int) -> tuple[int, int]:
    """Return [sec_start, sec_end] bounding the section/table containing [q_start, q_end]."""
    boundaries = [m.start() for m in _SECTION_BOUNDARY_RE.finditer(page_text)]
    sec_start = max(0, q_start - 300)
    prior = [b for b in boundaries if b <= q_start]
    if prior:
        sec_start = prior[-1]

    sec_end = min(len(page_text), q_end + 800)
    following = [b for b in boundaries if b >= q_end]
    if following:
        sec_end = min(sec_end, following[0])
    return sec_start, sec_end


def extract_verified_table_footer_date(
    page_text: str,
    source_quote: str,
    *,
    raw_date_text: str | None = None,
    rule_type: RuleType | None = None,
) -> tuple[date, str, Literal["explicit_clause", "table_footer"]] | None:
    """Resolve a verbatim-verified effective date from the clause's local page/table footer.

    Strict invariants:
    - Never invents dates; refuses 'Updated on', 'Published on', 'Version Dated', 'correct as on'.
    - Refuses to bind an undated 'Current Charges' / 'Existing' pre-revision clause to a revision date.
    - Refuses numbered variant-specific exception dates unless inside the clause's own source_quote.
    - Refuses footnote-prefixed '#(wef ...)' dates unless '#' is part of the clause quote.
    - Abstains (returns None) if multiple distinct effective dates appear in the local block.
    """
    if rule_type == RuleType.DOCUMENT_APPLICABILITY or not page_text or not source_quote:
        return None

    span = _locate_quote_span_in_text(page_text, source_quote)
    if span is None:
        return None
    q_start, q_end = span
    sec_start, sec_end = _local_section_slice(page_text, q_start, q_end)
    local_block = page_text[sec_start:sec_end]
    norm_quote = _norm_ws_compact(source_quote)
    norm_block = _norm_ws_compact(local_block)

    # Guard: if raw_date_text explicitly marks a pre-revision / undated column ('Current Charges'),
    # never inherit a dated revision column's effective date!
    if raw_date_text and raw_date_text.strip():
        parsed_raw = parse_explicit_effective_date_text(raw_date_text)
        if parsed_raw is None:
            if _PRE_REVISION_LABEL_RE.search(raw_date_text) or _NON_EFFECTIVE_LABEL_RE.search(
                raw_date_text
            ):
                return None
        else:
            d_raw, matched_phrase = parsed_raw
            norm_matched = _norm_ws_compact(matched_phrase)
            if norm_matched.lower() in norm_block.lower():
                # Ensure it is not a footnote-marker '#(wef ...)' unbound to quote
                idx_in_block = norm_block.lower().find(norm_matched.lower())
                prefix_chars = norm_block[max(0, idx_in_block - 4) : idx_in_block]
                if "#" in prefix_chars and "#" not in source_quote:
                    return None
                if norm_matched.lower() in norm_quote.lower():
                    return d_raw, raw_date_text.strip(), "explicit_clause"
                return d_raw, raw_date_text.strip(), "table_footer"

    # Scan local section block ONLY for parenthetical table footers / section headers
    # or standalone post-quote effective-date footer lines.
    candidates: dict[date, tuple[str, Literal["explicit_clause", "table_footer"]]] = {}
    q_rel_start = q_start - sec_start
    q_rel_end = q_end - sec_start

    for m in _PAREN_BLOCK_RE.finditer(local_block):
        inner = m.group(1)
        if _NON_EFFECTIVE_LABEL_RE.search(inner) or _PRE_REVISION_LABEL_RE.search(inner):
            continue
        parsed = parse_explicit_effective_date_text(inner)
        if parsed is None:
            continue
        d_val, _ = parsed
        # Reject footnote-prefixed '#(wef ...)' unless '#' is in source_quote
        before_paren = local_block[max(0, m.start() - 3) : m.start()]
        if "#" in before_paren and "#" not in source_quote:
            continue
        in_quote = (m.start() >= q_rel_start and m.end() <= q_rel_end) or (
            _norm_ws_compact(m.group(0)).lower() in norm_quote.lower()
        )
        if not in_quote:
            # Reject numbered variant-specific exception sentences (e.g., "1. Mark-up ... (w.e.f. ...)")
            lookback = local_block[max(0, m.start() - 220) : m.start()]
            # Check the bullet/paragraph immediately preceding this parenthetical
            para_start = lookback.rfind("\n")
            # Walk back across wrapped lines of the same numbered item
            numbered_hits = list(_NUMBERED_EXCEPTION_PREFIX_RE.finditer(lookback))
            if numbered_hits:
                last_num = numbered_hits[-1]
                between = lookback[last_num.start() :]
                # If no blank line or section heading separated the numbered item from this parenthetical
                if "\n\n" not in between and not _SECTION_BOUNDARY_RE.search(between):
                    continue
            _ = para_start
        src_kind: Literal["explicit_clause", "table_footer"] = (
            "explicit_clause" if in_quote else "table_footer"
        )
        candidates[d_val] = (_norm_ws_compact(m.group(0)), src_kind)

    # Also check standalone post-quote footer lines within the same section (e.g. "w.e.f 1st August'24")
    post_block = local_block[q_rel_end:]
    for line in post_block.splitlines():
        stripped = line.strip()
        if not stripped or len(stripped) > 90:
            continue
        if stripped.startswith("#") and "#" not in source_quote:
            continue
        if _NON_EFFECTIVE_LABEL_RE.search(stripped) or _PRE_REVISION_LABEL_RE.search(stripped):
            continue
        if not _STANDALONE_FOOTER_LINE_RE.match(stripped):
            continue
        parsed = parse_explicit_effective_date_text(stripped)
        if parsed is None:
            continue
        d_val, _ = parsed
        candidates.setdefault(d_val, (_norm_ws_compact(stripped), "table_footer"))

    if len(candidates) == 1:
        only_date, (raw_txt, src_kind) = next(iter(candidates.items()))
        return only_date, raw_txt, src_kind
    return None

ALLOWED_UNITS_BY_RULE_TYPE: dict[RuleType, frozenset[UnitKind]] = {
    RuleType.JOINING_FEE: frozenset({UnitKind.INR, UnitKind.PERCENT}),
    RuleType.RENEWAL_FEE: frozenset({UnitKind.INR}),
    RuleType.ANNUAL_FEE_WAIVER: frozenset({UnitKind.INR}),
    RuleType.LATE_FEE_SLAB: frozenset({UnitKind.INR, UnitKind.PERCENT}),
    RuleType.INTEREST_RATE: frozenset({UnitKind.PERCENT_PER_MONTH, UnitKind.PERCENT_PER_ANNUM, UnitKind.PERCENT}),
    RuleType.MINIMUM_AMOUNT_DUE: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.CASH_ADVANCE_CHARGE: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.FOREIGN_TRANSACTION_FEE: frozenset({UnitKind.PERCENT}),
    RuleType.CASHBACK_LIMIT: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.TAX_RULE: frozenset({UnitKind.PERCENT}),
    RuleType.DOCUMENT_APPLICABILITY: frozenset({UnitKind.DAYS, UnitKind.BOOLEAN}),
}


def parse_decimal_opt(raw: str | None, field_name: str, issues: list[VerificationIssue]) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace(",", "").replace("₹", "").replace("%", "").strip()
    if not cleaned:
        return None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        issues.append(
            VerificationIssue(
                code="invalid_decimal",
                severity=IssueSeverity.ERROR,
                message=f"Could not parse {field_name}={raw!r} as an exact decimal.",
                field_name=field_name,
            )
        )
        return None
    if not val.is_finite():
        issues.append(
            VerificationIssue(
                code="non_finite_decimal",
                severity=IssueSeverity.ERROR,
                message=f"Field {field_name} must be finite.",
                field_name=field_name,
            )
        )
        return None
    return val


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


def _parse_unit(raw_unit: str | None) -> UnitKind | None:
    if not raw_unit:
        return None
    normalized = raw_unit.strip().lower().replace(" ", "_").replace("-", "_")
    mapping = {
        "inr": UnitKind.INR,
        "rs": UnitKind.INR,
        "rupees": UnitKind.INR,
        "percent": UnitKind.PERCENT,
        "%": UnitKind.PERCENT,
        "pct": UnitKind.PERCENT,
        "percent_per_month": UnitKind.PERCENT_PER_MONTH,
        "%_per_month": UnitKind.PERCENT_PER_MONTH,
        "per_month": UnitKind.PERCENT_PER_MONTH,
        "percent_per_annum": UnitKind.PERCENT_PER_ANNUM,
        "%_per_annum": UnitKind.PERCENT_PER_ANNUM,
        "per_annum": UnitKind.PERCENT_PER_ANNUM,
        "apr": UnitKind.PERCENT_PER_ANNUM,
        "days": UnitKind.DAYS,
        "count": UnitKind.COUNT,
        "boolean": UnitKind.BOOLEAN,
    }
    return mapping.get(normalized)


def _normalize_period(raw_period: str | None) -> str:
    if not raw_period:
        return "unspecified"
    p = raw_period.strip().lower()
    if p in {"annual", "quarterly", "monthly", "per_transaction"}:
        return p
    return "unspecified"


def _normalize_methodology(raw: str | None) -> InterestMethod:
    if not raw:
        return InterestMethod.UNSPECIFIED
    m = raw.strip().lower()
    for member in InterestMethod:
        if m == member.value:
            return member
    return InterestMethod.UNSPECIFIED


def lower_raw_rule(
    raw: RawExtractedRule,
    *,
    document: DocumentRecord,
    origin: RuleOrigin,
    doc_effective_from: date | None = None,
    doc_effective_until: date | None = None,
    page: PageEvidence | None = None,
    doc_effective_date_source: EffectiveDateSource | None = None,
) -> tuple[FinancialRule | None, list[VerificationIssue]]:
    """Convert an untrusted RawExtractedRule into a strict typed FinancialRule."""
    issues: list[VerificationIssue] = []

    try:
        rule_type = RuleType(raw.rule_type.strip().lower())
    except ValueError:
        issues.append(
            VerificationIssue(
                code="unknown_rule_type",
                severity=IssueSeverity.ERROR,
                message=f"Unsupported rule_type: {raw.rule_type!r}.",
                field_name="rule_type",
            )
        )
        return None, issues

    parsed_unit: UnitKind | None = None
    if raw.unit is not None:
        parsed_unit = _parse_unit(raw.unit)
        if parsed_unit is None:
            issues.append(
                VerificationIssue(
                    code="invalid_unit",
                    severity=IssueSeverity.ERROR,
                    message=f"Unrecognized unit {raw.unit!r} for rule_type {rule_type.value}.",
                    field_name="unit",
                )
            )
        elif parsed_unit not in ALLOWED_UNITS_BY_RULE_TYPE[rule_type]:
            issues.append(
                VerificationIssue(
                    code="incompatible_unit",
                    severity=IssueSeverity.ERROR,
                    message=(
                        f"Unit {parsed_unit.value!r} is incompatible with {rule_type.value} "
                        f"(allowed: {sorted(u.value for u in ALLOWED_UNITS_BY_RULE_TYPE[rule_type])})."
                    ),
                    field_name="unit",
                )
            )

    amt = parse_decimal_opt(raw.amount_inr, "amount_inr", issues)
    pct = parse_decimal_opt(raw.percent_value, "percent_value", issues)
    apr = parse_decimal_opt(raw.annual_apr_percent, "annual_apr_percent", issues)
    min_fee = parse_decimal_opt(raw.min_fee_inr, "min_fee_inr", issues)
    max_fee = parse_decimal_opt(raw.max_fee_inr, "max_fee_inr", issues)
    cap_inr = parse_decimal_opt(raw.cap_inr, "cap_inr", issues)
    dcc_pct = parse_decimal_opt(raw.dcc_markup_percent, "dcc_markup_percent", issues)

    # Parse rule-level effective dates without guessing, tracking provenance cleanly
    eff_from, eff_from_err = parse_iso_date_strict(raw.effective_from)
    eff_until, eff_until_err = parse_iso_date_strict(raw.effective_until)
    if eff_from_err:
        issues.append(
            VerificationIssue(
                code="invalid_effective_date",
                severity=IssueSeverity.WARNING,
                message=eff_from_err,
                field_name="effective_from",
            )
        )
    if eff_until_err:
        issues.append(
            VerificationIssue(
                code="invalid_effective_date",
                severity=IssueSeverity.WARNING,
                message=eff_until_err,
                field_name="effective_until",
            )
        )

    eff_date_source: EffectiveDateSource | None = None
    resolved_raw_date_text = raw.raw_date_text

    if eff_from is not None:
        eff_date_source = "explicit_clause"
    elif page is not None and page.has_text_layer:
        footer_match = extract_verified_table_footer_date(
            page.text,
            raw.source_quote,
            raw_date_text=raw.raw_date_text,
            rule_type=rule_type,
        )
        if footer_match is not None:
            eff_from, footer_txt, footer_src = footer_match
            eff_date_source = footer_src
            if not resolved_raw_date_text:
                resolved_raw_date_text = footer_txt

    if eff_from is None and doc_effective_from is not None:
        eff_from = doc_effective_from
        eff_date_source = doc_effective_date_source or "document_header"

    eff_until = eff_until or doc_effective_until
    if eff_from and eff_until and eff_from > eff_until:
        issues.append(
            VerificationIssue(
                code="inverted_effective_dates",
                severity=IssueSeverity.ERROR,
                message=f"effective_from ({eff_from}) is after effective_until ({eff_until}).",
                field_name="effective_dates",
            )
        )

    params: RuleParams | None = None
    try:
        if rule_type == RuleType.JOINING_FEE:
            if amt is None and pct is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="joining_fee is missing amount_inr and percent_value.",
                    )
                )
                return None, issues
            params = JoiningFeeParams(
                amount_inr=amt,
                percent_of_limit=pct,
                unit=parsed_unit or (UnitKind.INR if amt is not None else UnitKind.PERCENT),
                gst_applicable=raw.gst_applicable if raw.gst_applicable is not None else True,
                reversal_spend_threshold_inr=cap_inr,
                reversal_window_days=raw.reversal_window_days,
            )
        elif rule_type == RuleType.RENEWAL_FEE:
            if amt is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="renewal_fee is missing amount_inr.",
                    )
                )
                return None, issues
            params = RenewalFeeParams(
                amount_inr=amt,
                unit=parsed_unit or UnitKind.INR,
                gst_applicable=raw.gst_applicable if raw.gst_applicable is not None else True,
            )
        elif rule_type == RuleType.ANNUAL_FEE_WAIVER:
            if amt is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="annual_fee_waiver is missing spend threshold amount_inr.",
                    )
                )
                return None, issues
            period_val = _normalize_period(raw.period)
            waiver_period = period_val if period_val in {"annual", "quarterly", "monthly"} else "annual"
            params = AnnualFeeWaiverParams(
                spend_threshold_inr=amt,
                period=waiver_period,  # type: ignore[arg-type]
                unit=parsed_unit or UnitKind.INR,
                excluded_categories=raw.excluded_categories,
            )
        elif rule_type == RuleType.LATE_FEE_SLAB:
            if not raw.slabs:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="late_fee_slab has no slabs.",
                    )
                )
                return None, issues
            slabs: list[FeeSlab] = []
            for idx, s in enumerate(raw.slabs):
                lo = parse_decimal_opt(s.min_amount_inr, f"slabs[{idx}].min_amount_inr", issues)
                hi = parse_decimal_opt(s.max_amount_inr, f"slabs[{idx}].max_amount_inr", issues)
                fa = parse_decimal_opt(s.fee_amount_inr, f"slabs[{idx}].fee_amount_inr", issues)
                fp = parse_decimal_opt(s.fee_percent, f"slabs[{idx}].fee_percent", issues)
                if lo is None:
                    return None, issues
                slabs.append(
                    FeeSlab(
                        min_amount_inr=lo,
                        max_amount_inr=hi,
                        min_inclusive=s.min_inclusive,
                        max_inclusive=s.max_inclusive,
                        fee_amount_inr=fa,
                        fee_percent=fp,
                    )
                )
            params = LateFeeSlabParams(
                slabs=slabs,
                gst_applicable=raw.gst_applicable if raw.gst_applicable is not None else True,
                grace_days=raw.grace_days,
            )
        elif rule_type == RuleType.INTEREST_RATE:
            monthly_pct = pct if parsed_unit != UnitKind.PERCENT_PER_ANNUM else None
            annual_pct = apr if apr is not None else (
                pct if parsed_unit == UnitKind.PERCENT_PER_ANNUM else None
            )
            if monthly_pct is None and annual_pct is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="interest_rate is missing monthly_rate_percent and annual_apr_percent.",
                    )
                )
                return None, issues
            params = InterestRateParams(
                monthly_rate_percent=monthly_pct,
                annual_apr_percent=annual_pct,
                methodology=_normalize_methodology(raw.methodology),
                interest_free_max_days=raw.interest_free_max_days,
                applies_to_cash_from_day_one=raw.interest_from_day_one,
            )
        elif rule_type == RuleType.MINIMUM_AMOUNT_DUE:
            if pct is None and min_fee is None and amt is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="minimum_amount_due is missing percentage and flat floor.",
                    )
                )
                return None, issues
            params = MinimumAmountDueParams(
                percent_of_retail_due=pct,
                flat_floor_inr=min_fee if min_fee is not None else amt,
                include_full_emi=raw.include_full_emi,
                include_full_fees_and_charges=raw.include_full_fees_and_charges,
                include_full_gst=raw.include_full_gst,
                include_overlimit_amount=raw.include_overlimit_amount,
            )
        elif rule_type == RuleType.CASH_ADVANCE_CHARGE:
            if pct is None and min_fee is None and amt is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="cash_advance_charge is missing percentage and flat fee.",
                    )
                )
                return None, issues
            params = CashAdvanceChargeParams(
                fee_percent=pct,
                min_fee_inr=min_fee if min_fee is not None else amt,
                max_fee_inr=max_fee,
                gst_applicable=raw.gst_applicable if raw.gst_applicable is not None else True,
                interest_from_day_one=raw.interest_from_day_one,
            )
        elif rule_type == RuleType.FOREIGN_TRANSACTION_FEE:
            if pct is None and dcc_pct is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="foreign_transaction_fee is missing markup_percent and dcc_markup_percent.",
                    )
                )
                return None, issues
            # Pure DCC clause when only dcc_markup_percent was populated
            effective_markup = pct if pct is not None else dcc_pct
            assert effective_markup is not None
            params = ForeignTransactionFeeParams(
                markup_percent=effective_markup,
                dcc_markup_percent=dcc_pct,
                gst_applicable=raw.gst_applicable if raw.gst_applicable is not None else True,
            )
        elif rule_type == RuleType.CASHBACK_LIMIT:
            if pct is None and cap_inr is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="cashback_limit is missing rate_percent and cap_inr.",
                    )
                )
                return None, issues
            params = CashbackLimitParams(
                category=raw.category or "general",
                rate_percent=pct,
                cap_inr=cap_inr,
                period=_normalize_period(raw.period),  # type: ignore[arg-type]
                excluded_categories=raw.excluded_categories,
            )
        elif rule_type == RuleType.TAX_RULE:
            if pct is None:
                issues.append(
                    VerificationIssue(
                        code="incomplete_rule",
                        severity=IssueSeverity.WARNING,
                        message="tax_rule is missing rate_percent.",
                    )
                )
                return None, issues
            params = TaxRuleParams(
                tax_name=raw.tax_name or "GST",
                rate_percent=pct,
                applies_to=raw.applicable_products,
                exceptions=raw.exceptions,
            )
        elif rule_type == RuleType.DOCUMENT_APPLICABILITY:
            params = DocumentApplicabilityParams(
                applicable_products=raw.applicable_products or ([raw.product_scope] if raw.product_scope else []),
                notice_summary=raw.summary,
                publication_date_text=raw.raw_date_text,
            )
    except Exception as exc:
        issues.append(
            VerificationIssue(
                code="schema_validation_failed",
                severity=IssueSeverity.ERROR,
                message=f"Rule parameters failed strict Pydantic validation: {exc}",
            )
        )
        return None, issues

    assert params is not None
    table_ref: TableReference | None = None
    if raw.table_ref is not None:
        table_ref = TableReference(
            row_key_text=raw.table_ref.row_key_text,
            column_headers=raw.table_ref.column_headers,
            expected_cell_values=raw.table_ref.expected_cell_values,
        )

    citation = SourceCitation(
        evidence_id=f"{document.document_id}_p{raw.page_number:03d}",
        document_id=document.document_id,
        document_sha256=document.document_sha256,
        page_number=raw.page_number,
        source_quote=raw.source_quote,
        table_ref=table_ref,
    )

    clause_scope = raw.product_scope.strip() if raw.product_scope and raw.product_scope.strip() else None
    resolved_variant = clause_scope or document.variant
    inferred_subtype = infer_fee_subtype(
        rule_type,
        source_quote=raw.source_quote,
        summary=raw.summary,
        category=raw.category,
        params=params,
    )
    if (
        rule_type == RuleType.FOREIGN_TRANSACTION_FEE
        and pct is None
        and dcc_pct is not None
    ):
        inferred_subtype = "dcc_markup"

    try:
        rule = FinancialRule(
            rule_id=raw.rule_id,
            rule_type=rule_type,
            issuer=document.issuer,
            product_name=document.product_name,
            variant=resolved_variant,
            product_scope=clause_scope,
            fee_subtype=inferred_subtype,
            contract_version_id=document.document_id,
            summary=raw.summary[:500],
            parameters=params,
            exceptions=raw.exceptions,
            prerequisites=raw.prerequisites,
            effective_dates=EffectiveDateRange(
                effective_from=eff_from,
                effective_until=eff_until,
                raw_date_text=resolved_raw_date_text,
                effective_date_source=eff_date_source,
            ),
            citations=[citation],
            origin=origin,
            verification_status=VerificationStatus.UNVERIFIED,
        )
    except Exception as exc:
        issues.append(
            VerificationIssue(
                code="rule_construction_failed",
                severity=IssueSeverity.ERROR,
                message=f"FinancialRule construction failed: {exc}",
            )
        )
        return None, issues

    return rule, issues
