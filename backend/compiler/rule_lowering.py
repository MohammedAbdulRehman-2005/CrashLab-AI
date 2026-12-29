"""Typed rule lowering from untrusted RawExtractedRule into strict FinancialRule DSL.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Validates unit compatibility, resolves effective date provenance without guessing,
delegates typed parameter construction to `param_lowering.py`, and constructs FinancialRule.
"""

from __future__ import annotations

from datetime import date

from backend.compiler.date_parser import (
    extract_verified_table_footer_date,
    parse_iso_date_strict,
)
from backend.compiler.normalization import infer_fee_subtype
from backend.compiler.param_lowering import (
    ParsedScalars,
    lower_rule_params,
    parse_decimal_opt,
)
from backend.schemas.common import (
    EffectiveDateRange,
    EffectiveDateSource,
    RuleOrigin,
    UnitKind,
    VerificationStatus,
)
from backend.schemas.evidence import DocumentRecord, PageEvidence
from backend.schemas.extraction import RawExtractedRule
from backend.schemas.rules import FinancialRule, RuleType, SourceCitation, TableReference
from backend.schemas.verification import IssueSeverity, VerificationIssue

__all__ = [
    "ALLOWED_UNITS_BY_RULE_TYPE",
    "lower_raw_rule",
    "parse_decimal_opt",
]

ALLOWED_UNITS_BY_RULE_TYPE: dict[RuleType, frozenset[UnitKind]] = {
    RuleType.JOINING_FEE: frozenset({UnitKind.INR, UnitKind.PERCENT}),
    RuleType.RENEWAL_FEE: frozenset({UnitKind.INR}),
    RuleType.ANNUAL_FEE_WAIVER: frozenset({UnitKind.INR}),
    RuleType.LATE_FEE_SLAB: frozenset({UnitKind.INR, UnitKind.PERCENT}),
    RuleType.INTEREST_RATE: frozenset(
        {UnitKind.PERCENT_PER_MONTH, UnitKind.PERCENT_PER_ANNUM, UnitKind.PERCENT}
    ),
    RuleType.MINIMUM_AMOUNT_DUE: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.CASH_ADVANCE_CHARGE: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.FOREIGN_TRANSACTION_FEE: frozenset({UnitKind.PERCENT}),
    RuleType.CASHBACK_LIMIT: frozenset({UnitKind.PERCENT, UnitKind.INR}),
    RuleType.TAX_RULE: frozenset({UnitKind.PERCENT}),
    RuleType.DOCUMENT_APPLICABILITY: frozenset({UnitKind.DAYS, UnitKind.BOOLEAN}),
    RuleType.DEBIT_AMC: frozenset({UnitKind.INR}),
    RuleType.ATM_WITHDRAWAL_FEE: frozenset({UnitKind.INR, UnitKind.PERCENT, UnitKind.COUNT}),
    RuleType.CARD_REPLACEMENT_FEE: frozenset({UnitKind.INR}),
}

_UNIT_MAP: dict[str, UnitKind] = {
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


def _parse_unit(raw_unit: str | None) -> UnitKind | None:
    if not raw_unit:
        return None
    normalized = raw_unit.strip().lower().replace(" ", "_").replace("-", "_")
    return _UNIT_MAP.get(normalized)


def _resolve_effective_dates(
    raw: RawExtractedRule,
    rule_type: RuleType,
    *,
    doc_effective_from: date | None,
    doc_effective_until: date | None,
    page: PageEvidence | None,
    doc_effective_date_source: EffectiveDateSource | None,
    issues: list[VerificationIssue],
) -> EffectiveDateRange:
    eff_from, eff_from_err = parse_iso_date_strict(raw.effective_from)
    eff_until, eff_until_err = parse_iso_date_strict(raw.effective_until)
    for err, fname in ((eff_from_err, "effective_from"), (eff_until_err, "effective_until")):
        if err:
            issues.append(
                VerificationIssue(
                    code="invalid_effective_date",
                    severity=IssueSeverity.WARNING,
                    message=err,
                    field_name=fname,
                )
            )

    eff_source: EffectiveDateSource | None = None
    raw_txt = raw.raw_date_text
    if eff_from is not None:
        eff_source = "explicit_clause"
    elif page is not None and page.has_text_layer:
        footer_match = extract_verified_table_footer_date(
            page.text,
            raw.source_quote,
            raw_date_text=raw.raw_date_text,
            rule_type=rule_type,
        )
        if footer_match is not None:
            eff_from, footer_txt, eff_source = footer_match
            raw_txt = raw_txt or footer_txt

    if eff_from is None and doc_effective_from is not None:
        eff_from = doc_effective_from
        eff_source = doc_effective_date_source or "document_header"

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
    return EffectiveDateRange(
        effective_from=eff_from,
        effective_until=eff_until,
        raw_date_text=raw_txt,
        effective_date_source=eff_source,
    )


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

    scalars = ParsedScalars(
        amt=parse_decimal_opt(raw.amount_inr, "amount_inr", issues),
        pct=parse_decimal_opt(raw.percent_value, "percent_value", issues),
        apr=parse_decimal_opt(raw.annual_apr_percent, "annual_apr_percent", issues),
        min_fee=parse_decimal_opt(raw.min_fee_inr, "min_fee_inr", issues),
        max_fee=parse_decimal_opt(raw.max_fee_inr, "max_fee_inr", issues),
        cap_inr=parse_decimal_opt(raw.cap_inr, "cap_inr", issues),
        dcc_pct=parse_decimal_opt(raw.dcc_markup_percent, "dcc_markup_percent", issues),
        waiver_mab_inr=parse_decimal_opt(raw.waiver_mab_inr, "waiver_mab_inr", issues),
        unit=parsed_unit,
    )
    eff_range = _resolve_effective_dates(
        raw,
        rule_type,
        doc_effective_from=doc_effective_from,
        doc_effective_until=doc_effective_until,
        page=page,
        doc_effective_date_source=doc_effective_date_source,
        issues=issues,
    )

    try:
        params = lower_rule_params(rule_type, raw, scalars, issues)
    except Exception as exc:
        issues.append(
            VerificationIssue(
                code="schema_validation_failed",
                severity=IssueSeverity.ERROR,
                message=f"Rule parameters failed strict Pydantic validation: {exc}",
            )
        )
        return None, issues
    if params is None:
        return None, issues

    table_ref = (
        TableReference(
            row_key_text=raw.table_ref.row_key_text,
            column_headers=raw.table_ref.column_headers,
            expected_cell_values=raw.table_ref.expected_cell_values,
        )
        if raw.table_ref is not None
        else None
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
    inferred_subtype = infer_fee_subtype(
        rule_type,
        source_quote=raw.source_quote,
        summary=raw.summary,
        category=raw.category,
        params=params,
    )
    if (
        rule_type == RuleType.FOREIGN_TRANSACTION_FEE
        and scalars.pct is None
        and scalars.dcc_pct is not None
    ):
        inferred_subtype = "dcc_markup"

    try:
        rule = FinancialRule(
            rule_id=raw.rule_id,
            rule_type=rule_type,
            issuer=document.issuer,
            product_name=document.product_name,
            variant=clause_scope or document.variant,
            product_scope=clause_scope,
            fee_subtype=inferred_subtype,
            contract_version_id=document.document_id,
            summary=raw.summary[:500],
            parameters=params,
            exceptions=raw.exceptions,
            prerequisites=raw.prerequisites,
            effective_dates=eff_range,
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
