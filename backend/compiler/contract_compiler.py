"""Deterministic Financial Contract Compiler: conflict detection & schema transparency.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Detects contradictory clauses inside the SAME contract PDF (differing effective dates,
differing interest-free credit periods, or differing fee/rate/slab/waiver/cap parameters
across sections/pages) and emits structured `CONFLICTING_CLAUSES` findings with both
page references, verbatim quotes, and cropped PNG URLs.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.compiler.dsl import infer_fee_subtype, normalize_card_variant
from backend.schemas.common import SemanticVerificationStatus, VerificationStatus
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import (
    AnnualFeeWaiverParams,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    DocumentApplicabilityParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RenewalFeeParams,
    RuleType,
    TaxRuleParams,
)
from backend.schemas.verification import (
    ConflictingClauseFinding,
    IssueSeverity,
    VerificationIssue,
    VerifiedRuleResult,
)


def build_compiled_rule_schema(rule: FinancialRule | None) -> dict[str, Any] | None:
    """Return strict compiled Pydantic rule dump plus typed parameter JSON Schema metadata."""
    if rule is None:
        return None
    params_cls = type(rule.parameters)
    return {
        "schema_model": "FinancialRule",
        "parameters_model": params_cls.__name__,
        "rule_type": rule.rule_type.value,
        "verification_status": rule.verification_status.value,
        "rule_dump": rule.model_dump(mode="json"),
        "parameters_json_schema": params_cls.model_json_schema(),
    }


_PRE_REVISION_TOKENS: tuple[str, ...] = (
    "current charges",
    "current rate",
    "current fee",
    "existing charges",
    "existing rate",
    "prior to",
    "pre-revision",
    "old charges",
    "previous charges",
    "_current",
    "current_",
)
_REVISION_TOKENS: tuple[str, ...] = (
    "w.e.f",
    "wef ",
    "with effect from",
    "revised",
    "new changes",
    "charges w.e.f",
    "effective from",
    "effective ",
)


def _rule_variant_key(r: FinancialRule) -> str:
    return normalize_card_variant(
        r.product_scope or r.variant,
        issuer=r.issuer,
        product_name=r.product_name,
    )


def _rule_subtype_key(r: FinancialRule) -> str:
    if r.fee_subtype:
        return r.fee_subtype
    quote = r.citations[0].source_quote if r.citations else ""
    return infer_fee_subtype(
        r.rule_type,
        source_quote=quote,
        summary=r.summary,
        params=r.parameters,
    )


def _is_undated_pre_revision_partition(r1: FinancialRule, r2: FinancialRule) -> bool:
    """Return True when one rule is an undated 'Current/Existing Charges' prior clause
    cleanly superseded from date D onward by a dated revision (w.e.f. D) of the same
    (rule_type, fee_subtype, normalized_card_variant).

    In that case, the dated revision governs dates >= D without raising a false
    blocking conflict, while the undated prior clause remains UNVERIFIED so pre-D
    dates still strictly abstain.
    """
    ef1 = r1.effective_dates.effective_from
    ef2 = r2.effective_dates.effective_from
    if (ef1 is None) == (ef2 is None):
        return False
    undated, dated = (r1, r2) if ef1 is None else (r2, r1)
    undated_raw = (undated.effective_dates.raw_date_text or "").lower()
    undated_blob = " ".join(
        [
            undated.rule_id,
            undated.summary,
            undated_raw,
            *(c.source_quote for c in undated.citations),
        ]
    ).lower()
    dated_blob = " ".join(
        [
            dated.rule_id,
            dated.summary,
            dated.effective_dates.raw_date_text or "",
            *(c.source_quote for c in dated.citations),
        ]
    ).lower()

    has_pre_cue = any(tok in undated_blob for tok in _PRE_REVISION_TOKENS) or any(
        w in undated_raw for w in ("current", "existing", "prior", "old")
    )
    has_rev_cue = any(tok in dated_blob for tok in _REVISION_TOKENS)
    return has_pre_cue and has_rev_cue


def _dates_overlap(r1: FinancialRule, r2: FinancialRule) -> bool:
    s1 = r1.effective_dates.effective_from or date.min
    e1 = r1.effective_dates.effective_until or date.max
    s2 = r2.effective_dates.effective_from or date.min
    e2 = r2.effective_dates.effective_until or date.max
    return s1 <= e2 and s2 <= e1


def _fmt_effective_window(r: FinancialRule) -> str:
    ef = r.effective_dates.effective_from.isoformat() if r.effective_dates.effective_from else "unset"
    eu = r.effective_dates.effective_until.isoformat() if r.effective_dates.effective_until else "open"
    raw = r.effective_dates.raw_date_text
    base = f"{ef}..{eu}"
    return f"{base} ({raw})" if raw else base


def _summarize_rule_value(r: FinancialRule) -> str:
    p = r.parameters
    if isinstance(p, JoiningFeeParams):
        if p.amount_inr is not None:
            return f"INR {p.amount_inr} (GST={p.gst_applicable})"
        return f"{p.percent_of_limit}% of limit (GST={p.gst_applicable})"
    if isinstance(p, RenewalFeeParams):
        return f"INR {p.amount_inr} / {p.billing_cycle_months}m (GST={p.gst_applicable})"
    if isinstance(p, AnnualFeeWaiverParams):
        return f"threshold INR {p.spend_threshold_inr} ({p.period})"
    if isinstance(p, LateFeeSlabParams):
        slab_str = "; ".join(
            f"{s.min_amount_inr}-{s.max_amount_inr or 'inf'}: "
            f"{s.fee_amount_inr if s.fee_amount_inr is not None else f'{s.fee_percent}%'}"
            for s in sorted(p.slabs, key=lambda x: x.min_amount_inr)
        )
        return f"slabs[{slab_str}] grace={p.grace_days}"
    if isinstance(p, InterestRateParams):
        return (
            f"monthly={p.monthly_rate_percent}%, apr={p.annual_apr_percent}%, "
            f"method={p.methodology.value}, grace_max_days={p.interest_free_max_days}"
        )
    if isinstance(p, MinimumAmountDueParams):
        return f"{p.percent_of_retail_due}% floor INR {p.flat_floor_inr}"
    if isinstance(p, CashAdvanceChargeParams):
        return f"{p.fee_percent}% min INR {p.min_fee_inr} max INR {p.max_fee_inr}"
    if isinstance(p, ForeignTransactionFeeParams):
        return f"forex={p.markup_percent}%, dcc={p.dcc_markup_percent}%"
    if isinstance(p, CashbackLimitParams):
        return f"cat={p.category}, rate={p.rate_percent}%, cap=INR {p.cap_inr} ({p.period})"
    if isinstance(p, TaxRuleParams):
        return f"{p.tax_name} {p.rate_percent}%"
    if isinstance(p, DocumentApplicabilityParams):
        return p.publication_date_text or _fmt_effective_window(r)
    return r.summary


def _conflict_dimension_for_rule_type(rt: RuleType) -> str:
    mapping = {
        RuleType.JOINING_FEE: "joining_fee_amount_or_terms",
        RuleType.RENEWAL_FEE: "renewal_fee_amount_or_terms",
        RuleType.ANNUAL_FEE_WAIVER: "waiver_threshold_or_exclusions",
        RuleType.LATE_FEE_SLAB: "late_fee_slab_parameters",
        RuleType.INTEREST_RATE: "interest_rate_or_methodology",
        RuleType.MINIMUM_AMOUNT_DUE: "minimum_amount_due_formula",
        RuleType.CASH_ADVANCE_CHARGE: "cash_advance_fee_parameters",
        RuleType.FOREIGN_TRANSACTION_FEE: "forex_or_dcc_markup_percent",
        RuleType.CASHBACK_LIMIT: "cashback_rate_or_cap",
        RuleType.TAX_RULE: "tax_rate_percent",
        RuleType.DOCUMENT_APPLICABILITY: "effective_or_publication_dates",
    }
    return mapping.get(rt, "fee_or_rate_parameters")


def _mark_pair_conflicting(
    res_a: VerifiedRuleResult,
    res_b: VerifiedRuleResult,
    finding: ConflictingClauseFinding,
) -> None:
    for res in (res_a, res_b):
        already = any(
            i.code == "CONFLICTING_CLAUSES" and i.message == finding.summary
            for i in res.issues
        )
        if not already:
            res.issues.append(
                VerificationIssue(
                    code="CONFLICTING_CLAUSES",
                    severity=IssueSeverity.ERROR,
                    message=finding.summary,
                    field_name=finding.conflict_dimension,
                )
            )
        # Do not downgrade document_applicability metadata unless needed, but mark semantic conflict
        res.semantic_status = SemanticVerificationStatus.FLAGGED_CONFLICT
        if res.rule is not None and res.rule.rule_type != RuleType.DOCUMENT_APPLICABILITY:
            res.verification_status = VerificationStatus.UNVERIFIED
            res.rule = res.rule.model_copy(
                update={"verification_status": VerificationStatus.UNVERIFIED}
            )
            res.compiled_rule_schema = build_compiled_rule_schema(res.rule)


def _is_doc_date_statement(rule: FinancialRule) -> bool:
    if rule.rule_type != RuleType.DOCUMENT_APPLICABILITY:
        return False
    p = rule.parameters
    if not isinstance(p, DocumentApplicabilityParams):
        return False
    text = f"{rule.summary} {p.notice_summary or ''} {p.publication_date_text or ''}".lower()
    return any(
        kw in text
        for kw in ("published", "publication date", "updated on", "version ", "effective date")
    )


def detect_conflicting_clauses(
    results: list[VerifiedRuleResult],
    *,
    document: DocumentRecord | None = None,
    mutate_results: bool = True,
) -> list[ConflictingClauseFinding]:
    """Deterministically detect contradictory clauses within the same contract PDF.

    Checks:
    1. Differing `interest_free_max_days` across `interest_rate` clauses.
    2. Differing `effective_from` / `effective_until` (or contradictory publication dates)
       on overlapping rules of the same `rule_type` (or conflicting document-date notices).
    3. Differing fee/rate/slab/waiver/cap parameters across rules of the same `rule_type`
       (and same category for `cashback_limit`) with overlapping date windows.
    """
    _ = document  # Reserved for future document-level cross-checks
    findings: list[ConflictingClauseFinding] = []
    seen_keys: set[tuple[str, str, str]] = set()

    active_indices = [
        idx
        for idx, r in enumerate(results)
        if r.rule is not None and r.verification_status != VerificationStatus.REJECTED
    ]

    for pos_i in range(len(active_indices)):
        for pos_j in range(pos_i + 1, len(active_indices)):
            i = active_indices[pos_i]
            j = active_indices[pos_j]
            res_a = results[i]
            res_b = results[j]
            r1 = res_a.rule
            r2 = res_b.rule
            assert r1 is not None and r2 is not None

            if r1.rule_type != r2.rule_type:
                continue

            page_a = res_a.matched_page_number or r1.citations[0].page_number
            page_b = res_b.matched_page_number or r2.citations[0].page_number
            quote_a = r1.citations[0].source_quote
            quote_b = r2.citations[0].source_quote

            # Special check: contradictory document publication / effective date notices inside same PDF
            if r1.rule_type == RuleType.DOCUMENT_APPLICABILITY:
                if _is_doc_date_statement(r1) and _is_doc_date_statement(r2):
                    val_a = _summarize_rule_value(r1)
                    val_b = _summarize_rule_value(r2)
                    if val_a.strip().lower() != val_b.strip().lower():
                        key = (r1.rule_id, r2.rule_id, "effective_or_publication_dates")
                        if key not in seen_keys:
                            seen_keys.add(key)
                            finding = ConflictingClauseFinding(
                                conflict_severity="document_metadata_warning",
                                is_blocking=False,
                                conflict_dimension="effective_or_publication_dates",
                                rule_type=r1.rule_type.value,
                                rule_a_id=r1.rule_id,
                                page_a=page_a,
                                quote_a=quote_a,
                                value_a=val_a,
                                crop_url_a=res_a.crop_image_url,
                                rule_b_id=r2.rule_id,
                                page_b=page_b,
                                quote_b=quote_b,
                                value_b=val_b,
                                crop_url_b=res_b.crop_image_url,
                                summary=(
                                    f"CONFLICTING_CLAUSES: Document states contradictory dates across "
                                    f"Page {page_a} ({val_a}) and Page {page_b} ({val_b})."
                                ),
                            )
                            findings.append(finding)
                            if mutate_results:
                                _mark_pair_conflicting(res_a, res_b, finding)
                continue

            # Scoped conflict key: compare ONLY rules sharing the same
            # (rule_type, fee_subtype, normalized_card_variant) with overlapping windows.
            # Distinct sub-types (e.g. forex_markup vs dcc_markup) and distinct card
            # variants (e.g. Emeralde Private Metal vs Emeralde vs Coral) never conflict.
            subtype_a = _rule_subtype_key(r1)
            subtype_b = _rule_subtype_key(r2)
            if subtype_a != subtype_b:
                continue

            variant_a = _rule_variant_key(r1)
            variant_b = _rule_variant_key(r2)
            if variant_a != variant_b:
                continue

            # Cleanly partitioned 'Current/Existing Charges' prior clause vs explicit w.e.f. D revision:
            # do not mark the dated revision as a blocking conflict for dates >= D; undated prior stays UNVERIFIED.
            if _is_undated_pre_revision_partition(r1, r2):
                continue

            # Check 1: Interest-free credit period mismatch across interest_rate clauses
            if (
                isinstance(r1.parameters, InterestRateParams)
                and isinstance(r2.parameters, InterestRateParams)
                and r1.parameters.interest_free_max_days is not None
                and r2.parameters.interest_free_max_days is not None
                and r1.parameters.interest_free_max_days != r2.parameters.interest_free_max_days
                and _dates_overlap(r1, r2)
            ):
                key = (r1.rule_id, r2.rule_id, "interest_free_max_days")
                if key not in seen_keys:
                    seen_keys.add(key)
                    val_a = f"{r1.parameters.interest_free_max_days} days"
                    val_b = f"{r2.parameters.interest_free_max_days} days"
                    finding = ConflictingClauseFinding(
                        conflict_severity="blocking_rule_conflict",
                        is_blocking=True,
                        conflict_dimension="interest_free_max_days",
                        rule_type=r1.rule_type.value,
                        rule_a_id=r1.rule_id,
                        page_a=page_a,
                        quote_a=quote_a,
                        value_a=val_a,
                        crop_url_a=res_a.crop_image_url,
                        rule_b_id=r2.rule_id,
                        page_b=page_b,
                        quote_b=quote_b,
                        value_b=val_b,
                        crop_url_b=res_b.crop_image_url,
                        summary=(
                            f"CONFLICTING_CLAUSES: Contradictory interest-free credit period "
                            f"between {r1.rule_id} (Page {page_a}: {val_a}) and "
                            f"{r2.rule_id} (Page {page_b}: {val_b})."
                        ),
                    )
                    findings.append(finding)
                    if mutate_results:
                        _mark_pair_conflicting(res_a, res_b, finding)

            # Check 2: Conflicting effective dates on same rule_type with overlapping windows
            ef1 = r1.effective_dates.effective_from
            ef2 = r2.effective_dates.effective_from
            eu1 = r1.effective_dates.effective_until
            eu2 = r2.effective_dates.effective_until
            if (
                (ef1 is not None and ef2 is not None and (ef1 != ef2 or eu1 != eu2))
                and _dates_overlap(r1, r2)
            ):
                key = (r1.rule_id, r2.rule_id, "effective_dates")
                if key not in seen_keys:
                    seen_keys.add(key)
                    val_a = _fmt_effective_window(r1)
                    val_b = _fmt_effective_window(r2)
                    finding = ConflictingClauseFinding(
                        conflict_severity="blocking_rule_conflict",
                        is_blocking=True,
                        conflict_dimension="effective_dates",
                        rule_type=r1.rule_type.value,
                        rule_a_id=r1.rule_id,
                        page_a=page_a,
                        quote_a=quote_a,
                        value_a=val_a,
                        crop_url_a=res_a.crop_image_url,
                        rule_b_id=r2.rule_id,
                        page_b=page_b,
                        quote_b=quote_b,
                        value_b=val_b,
                        crop_url_b=res_b.crop_image_url,
                        summary=(
                            f"CONFLICTING_CLAUSES: Overlapping {r1.rule_type.value} clauses declare "
                            f"differing effective date windows — {r1.rule_id} (Page {page_a}: {val_a}) "
                            f"vs {r2.rule_id} (Page {page_b}: {val_b})."
                        ),
                    )
                    findings.append(finding)
                    if mutate_results:
                        _mark_pair_conflicting(res_a, res_b, finding)

            # Check 3: Differing fee / rate / slab / waiver / cap parameters with overlapping windows
            if not _dates_overlap(r1, r2):
                continue
            if r1.parameters.model_dump(mode="json") != r2.parameters.model_dump(mode="json"):
                dim = _conflict_dimension_for_rule_type(r1.rule_type)
                key = (r1.rule_id, r2.rule_id, dim)
                if key not in seen_keys:
                    seen_keys.add(key)
                    val_a = _summarize_rule_value(r1)
                    val_b = _summarize_rule_value(r2)
                    finding = ConflictingClauseFinding(
                        conflict_severity="blocking_rule_conflict",
                        is_blocking=True,
                        conflict_dimension=dim,
                        rule_type=r1.rule_type.value,
                        rule_a_id=r1.rule_id,
                        page_a=page_a,
                        quote_a=quote_a,
                        value_a=val_a,
                        crop_url_a=res_a.crop_image_url,
                        rule_b_id=r2.rule_id,
                        page_b=page_b,
                        quote_b=quote_b,
                        value_b=val_b,
                        crop_url_b=res_b.crop_image_url,
                        summary=(
                            f"CONFLICTING_CLAUSES: Conflicting {r1.rule_type.value} clauses "
                            f"{r1.rule_id} (Page {page_a}: {val_a}) vs "
                            f"{r2.rule_id} (Page {page_b}: {val_b}) have overlapping or unestablished effective dates."
                        ),
                    )
                    findings.append(finding)
                    if mutate_results:
                        _mark_pair_conflicting(res_a, res_b, finding)

    return findings
