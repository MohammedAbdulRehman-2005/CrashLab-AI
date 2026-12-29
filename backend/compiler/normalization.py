"""Issuer-agnostic text, variant, and fee-subtype normalization helpers.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Shared across rule lowering, conflict detection, evidence grounding, and rule execution.
"""

from __future__ import annotations

import re
from pathlib import Path

from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import (
    AtmWithdrawalFeeParams,
    CashbackLimitParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    RuleParams,
    RuleType,
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CARD_SUFFIX_RE = re.compile(
    r"\b(?:credit\s+cards|credit\s+card|debit\s+cards|debit\s+card|cards|card)\b"
)
_GENERIC_ENTITY_SUFFIXES: tuple[str, ...] = (
    " financial services",
    " limited",
    " ltd",
    " inc",
    " plc",
    " india",
    " bank",
    " cards",
    " card",
)


def normalize_whitespace(text: str) -> str:
    """Normalize unicode dashes, smart quotes, NBSP, and whitespace runs."""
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


def _issuer_prefix_phrases(issuer: str) -> list[str]:
    """Derive generic issuer prefix variants by iteratively stripping legal/entity suffixes."""
    iss_norm = _NON_ALNUM_RE.sub(" ", issuer.lower()).strip()
    if not iss_norm:
        return []
    phrases: list[str] = [iss_norm]
    cur = iss_norm
    changed = True
    while changed:
        changed = False
        for suffix in _GENERIC_ENTITY_SUFFIXES:
            if cur.endswith(suffix):
                trimmed = cur[: -len(suffix)].strip()
                if trimmed and trimmed not in phrases:
                    phrases.append(trimmed)
                    cur = trimmed
                    changed = True
                    break
    return phrases


def normalize_card_variant(
    raw_scope: str | None,
    *,
    issuer: str | None = None,
    product_name: str | None = None,
) -> str:
    """Normalize a card variant / product_scope string deterministically for scoped matching.

    100% issuer-agnostic: strips generic card nouns and any dynamically provided `issuer`
    prefix without maintaining hardcoded bank or card-brand alias lists.
    """
    _ = product_name
    if not raw_scope or not raw_scope.strip():
        return "default"
    norm = _NON_ALNUM_RE.sub(" ", raw_scope.lower()).strip()
    if not norm:
        return "default"

    without_suffix = " ".join(_CARD_SUFFIX_RE.sub(" ", norm).split())
    if without_suffix:
        norm = without_suffix

    if issuer and issuer.strip():
        for phrase in _issuer_prefix_phrases(issuer):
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

    if rule_type == RuleType.ATM_WITHDRAWAL_FEE:
        if isinstance(params, AtmWithdrawalFeeParams):
            return f"{params.atm_network_scope}:{params.location_tier}"
        return cat or "any:any"

    return "default"


def resolve_rule_variant(rule: FinancialRule) -> str:
    """Return the normalized variant key for a compiled FinancialRule."""
    return normalize_card_variant(
        rule.product_scope or rule.variant,
        issuer=rule.issuer,
        product_name=rule.product_name,
    )


def resolve_rule_subtype(rule: FinancialRule) -> str:
    """Return the effective fee_subtype for a compiled FinancialRule."""
    if rule.fee_subtype:
        return rule.fee_subtype
    quote = rule.citations[0].source_quote if rule.citations else ""
    return infer_fee_subtype(
        rule.rule_type,
        source_quote=quote,
        summary=rule.summary,
        params=rule.parameters,
    )


def load_pdf_bytes_if_available(document: DocumentRecord | None) -> bytes | None:
    """Read raw PDF bytes from disk if the registered file_path exists."""
    if document is None:
        return None
    try:
        fp = Path(document.file_path)
        if fp.is_file():
            return fp.read_bytes()
    except OSError:
        return None
    return None
