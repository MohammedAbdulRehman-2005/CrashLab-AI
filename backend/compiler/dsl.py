"""Typed rule lowering and strict Decimal/date normalization facade (zero eval/exec).

Re-exports all public DSL symbols from single-responsibility modules:
- `backend.compiler.normalization` (card variant & fee subtype normalization)
- `backend.compiler.date_parser` (strict ISO & structural table-footer date parsing)
- `backend.compiler.rule_lowering` (Decimal parsing & RawExtractedRule lowering)
"""

from __future__ import annotations

from backend.compiler.date_parser import (
    extract_verified_table_footer_date,
    parse_explicit_effective_date_text,
    parse_iso_date_strict,
)
from backend.compiler.normalization import (
    infer_fee_subtype,
    normalize_card_variant,
    normalize_whitespace,
    resolve_rule_subtype,
    resolve_rule_variant,
)
from backend.compiler.rule_lowering import (
    ALLOWED_UNITS_BY_RULE_TYPE,
    lower_raw_rule,
    parse_decimal_opt,
)

__all__ = [
    "ALLOWED_UNITS_BY_RULE_TYPE",
    "extract_verified_table_footer_date",
    "infer_fee_subtype",
    "lower_raw_rule",
    "normalize_card_variant",
    "normalize_whitespace",
    "parse_decimal_opt",
    "parse_explicit_effective_date_text",
    "parse_iso_date_strict",
    "resolve_rule_subtype",
    "resolve_rule_variant",
]
