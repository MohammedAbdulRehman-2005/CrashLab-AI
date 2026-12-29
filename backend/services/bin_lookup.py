"""Safe offline 6-to-8 digit BIN/IIN identification and local ContractRegistry matching.

Strictly rejects any input shorter than 6 digits, longer than 8 digits (including 9-digit
or 16-digit PANs), or containing non-digit characters (apart from optional spaces/hyphens)
without logging or retaining rejected inputs.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.acquisition.registry import ContractRegistry
from backend.compiler.version_catalog import list_products
from backend.schemas.cards import (
    BIN_VALIDATION_ERROR_MESSAGE,
    BinLookupResponse,
    CardNetwork,
)
from backend.schemas.charge_verification import ProductCatalogEntry
from backend.schemas.common import CardType

_BIN_DATA_PATH = Path(__file__).resolve().parent / "bin_prefixes_in.json"
_ASCII_BIN_RE = re.compile(r"^[0-9]{6,8}$")
_ALLOWED_SEP_RE = re.compile(r"[ -]+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_ISSUER_STOPWORDS = frozenset(
    {
        "bank",
        "ltd",
        "limited",
        "india",
        "credit",
        "debit",
        "card",
        "cards",
        "financial",
        "services",
        "small",
        "finance",
    }
)


class BinValidationError(ValueError):
    """Raised when BIN input is not strictly 6-8 ASCII digits (mapped to HTTP 400)."""


def normalize_and_validate_bin(raw_value: Any) -> str:
    """Validate that input is strictly 6-8 ASCII digits (spaces/hyphens allowed only as separators).

    Raises BinValidationError with exact user-facing message for <6 digits, >8 digits
    (including 9-digit or 16-digit card numbers), or non-numeric characters.
    Never includes the raw rejected input in the exception message.
    """
    if not isinstance(raw_value, str):
        raise BinValidationError(BIN_VALIDATION_ERROR_MESSAGE)
    stripped = _ALLOWED_SEP_RE.sub("", raw_value.strip())
    if not _ASCII_BIN_RE.match(stripped):
        raise BinValidationError(BIN_VALIDATION_ERROR_MESSAGE)
    return stripped


@lru_cache(maxsize=1)
def _load_bin_prefix_index() -> dict[str, dict[str, Any]]:
    payload = json.loads(_BIN_DATA_PATH.read_text(encoding="utf-8"))
    index: dict[str, dict[str, Any]] = {}
    for entry in payload.get("prefixes", []):
        prefix = str(entry["prefix"]).strip()
        if _ASCII_BIN_RE.match(prefix):
            index[prefix] = entry
    return index


def infer_network_from_iin(bin_prefix: str) -> CardNetwork:
    """Infer payment card network purely from public ISO/IEC 7812 & NPCI RuPay IIN ranges."""
    if not bin_prefix or not bin_prefix.isdigit():
        return "Unknown"
    if bin_prefix.startswith("4"):
        return "Visa"
    d2 = int(bin_prefix[:2])
    d3 = int(bin_prefix[:3])
    d4 = int(bin_prefix[:4])
    if 51 <= d2 <= 55 or 2221 <= d4 <= 2720:
        return "Mastercard"
    if d2 in {34, 37}:
        return "Amex"
    if (300 <= d3 <= 305) or d2 in {36, 38, 39}:
        return "Diners"
    # NPCI RuPay IIN ranges in India (checked before generic Discover 65xx)
    if (
        d3 in {607, 608, 820}
        or d4 in {6521, 6522, 6528, 6529, 6530}
        or 8172 <= d4 <= 8199
        or bin_prefix.startswith("5085")
    ):
        return "RuPay"
    if d4 == 6011 or 644 <= d3 <= 649 or d2 == 65:
        return "Discover"
    return "Unknown"


def _tokenize(text: str | None) -> list[str]:
    if not text:
        return []
    return [tok for tok in _NON_ALNUM_RE.sub(" ", text.lower()).split() if tok]


def _issuer_core(issuer: str) -> tuple[str, ...]:
    toks = _tokenize(issuer)
    core = [t for t in toks if t not in _ISSUER_STOPWORDS]
    return tuple(core if core else toks)


def _issuers_compatible(bin_issuer: str, reg_issuer: str) -> bool:
    if _tokenize(bin_issuer) == _tokenize(reg_issuer):
        return True
    c1, c2 = _issuer_core(bin_issuer), _issuer_core(reg_issuer)
    if c1 and c2 and c1 == c2:
        return True
    # Handle State Bank of India <-> SBI Card / SBI equivalence
    s1 = " ".join(_tokenize(bin_issuer))
    s2 = " ".join(_tokenize(reg_issuer))
    sbi_forms = {"sbi", "sbi card", "state bank of india"}
    if s1 in sbi_forms and s2 in sbi_forms:
        return True
    return False


def _hint_overlap_score(product_hint: str | None, entry: ProductCatalogEntry) -> int:
    if not product_hint:
        return 0
    hint_tokens = set(_tokenize(product_hint)) - _ISSUER_STOPWORDS
    entry_tokens = (
        set(_tokenize(entry.product_name)) | set(_tokenize(entry.variant))
    ) - _ISSUER_STOPWORDS
    return len(hint_tokens & entry_tokens)


def identify_bin(raw_bin: Any, registry: ContractRegistry) -> BinLookupResponse:
    """Identify card issuer/network/type from a safe 6-8 digit BIN and match local registry."""
    bin_prefix = normalize_and_validate_bin(raw_bin)
    index = _load_bin_prefix_index()

    # Longest-prefix lookup: 8 -> 7 -> 6 digits
    entry: dict[str, Any] | None = None
    for length in (8, 7, 6):
        if len(bin_prefix) >= length:
            cand = index.get(bin_prefix[:length])
            if cand is not None:
                entry = cand
                break

    if entry is None:
        network = infer_network_from_iin(bin_prefix)
        return BinLookupResponse(
            bin_prefix=bin_prefix,
            bin_known=False,
            issuer=None,
            card_type=None,
            network=network,
            card_tier=None,
            product_hint=None,
            country_code="IN" if network == "RuPay" else None,
            registry_match=False,
            matched_products=[],
            recommended_product_id=None,
            recommended_document_id=None,
            upload_prompt=(
                f"BIN prefix {bin_prefix} ({network} network) is not in the offline Indian issuer catalog. "
                "Upload your bank's official MITC or Debit Card Schedule of Charges PDF in Contract Registry "
                "to audit charges deterministically."
            ),
        )

    issuer = str(entry["issuer"])
    card_type: CardType = entry["card_type"]
    network: CardNetwork = entry["network"]
    card_tier: str | None = entry.get("card_tier")
    product_hint: str | None = entry.get("product_hint")
    country_code: str | None = entry.get("country_code", "IN")

    catalog = list_products(registry)
    matched = [
        prod
        for prod in catalog
        if prod.card_type == card_type and _issuers_compatible(issuer, prod.issuer)
    ]

    # Rank verified products first, then strongest product_hint overlap, then version count
    matched.sort(
        key=lambda p: (
            1 if p.has_verified_rules else 0,
            _hint_overlap_score(product_hint, p),
            p.verified_rule_count,
            p.version_count,
        ),
        reverse=True,
    )

    if matched:
        top = matched[0]
        return BinLookupResponse(
            bin_prefix=bin_prefix,
            bin_known=True,
            issuer=issuer,
            card_type=card_type,
            network=network,
            card_tier=card_tier,
            product_hint=product_hint,
            country_code=country_code,
            registry_match=True,
            matched_products=matched,
            recommended_product_id=top.product_id,
            recommended_document_id=top.latest_document_id,
            upload_prompt=None,
        )

    doc_label = (
        "Credit Card MITC / Schedule of Charges"
        if card_type == "credit"
        else "Debit Card Schedule of Charges"
    )
    return BinLookupResponse(
        bin_prefix=bin_prefix,
        bin_known=True,
        issuer=issuer,
        card_type=card_type,
        network=network,
        card_tier=card_tier,
        product_hint=product_hint,
        country_code=country_code,
        registry_match=False,
        matched_products=[],
        recommended_product_id=None,
        recommended_document_id=None,
        upload_prompt=(
            f"Identified {issuer} ({card_type} / {network}), but no matching {card_type} card contract "
            f"is currently registered. Upload {issuer}'s official {doc_label} PDF live in Contract Registry "
            "to run deterministic verification."
        ),
    )
