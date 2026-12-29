"""Verified rule selection, variant/subtype disambiguation, and exact Decimal GST application.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

from backend.compiler.decimal_context import (
    HUNDRED,
    ZERO,
    abstain_result,
    ctx_bool,
    ctx_str,
    round_inr,
)
from backend.compiler.normalization import (
    normalize_card_variant,
    resolve_rule_subtype,
    resolve_rule_variant,
)
from backend.schemas.common import TableMatchStatus, TextualMatchStatus, VerificationStatus
from backend.schemas.rules import (
    AtmWithdrawalFeeParams,
    CashbackLimitParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    RuleType,
    TaxRuleParams,
)
from backend.schemas.verification import (
    CompilationReport,
    EvaluationRequest,
    EvaluationResult,
    EvaluationStatus,
    EvaluationTraceStep,
)


def select_verified_rules(
    report: CompilationReport,
    rule_type: RuleType,
    as_of_date: date | None,
) -> tuple[list[FinancialRule], str | None]:
    """Return verified rules matching rule_type and effective date window."""
    candidates: list[FinancialRule] = [
        vr.rule
        for vr in report.rules
        if vr.rule is not None
        and vr.rule.rule_type == rule_type
        and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
    ]
    if not candidates:
        return (
            [],
            f"No verified rule of type {rule_type.value!r} available in report {report.report_id}.",
        )

    if as_of_date is not None:
        matched: list[FinancialRule] = []
        undated: list[FinancialRule] = []
        for c in candidates:
            ef = c.effective_dates.effective_from
            eu = c.effective_dates.effective_until
            if ef is None:
                undated.append(c)
                continue
            if as_of_date < ef:
                continue
            if eu is not None and as_of_date > eu:
                continue
            matched.append(c)
        if not matched and undated:
            return (
                [],
                f"Effective date is unestablished for rule(s); cannot safely match as_of_date={as_of_date}.",
            )
        if not matched:
            return [], f"No verified {rule_type.value!r} rule is effective on {as_of_date}."
        return matched, None

    return candidates, None


def disambiguate_candidate_rules(
    candidates: list[FinancialRule],
    req: EvaluationRequest,
) -> tuple[list[FinancialRule], str | None, list[str]]:
    """Narrow verified candidates by card variant, fee subtype, and cashback category."""
    req_variant = ctx_str(req.context, "variant") or ctx_str(req.context, "product_scope")
    if len(candidates) > 1 and req_variant:
        sample = candidates[0]
        req_norm_var = normalize_card_variant(
            req_variant, issuer=sample.issuer, product_name=sample.product_name
        )
        exact_var = [c for c in candidates if resolve_rule_variant(c) == req_norm_var]
        if exact_var:
            candidates = exact_var

    if req.rule_type == RuleType.FOREIGN_TRANSACTION_FEE:
        want_dcc = bool(
            ctx_bool(req.context, "is_dcc_transaction") or ctx_bool(req.context, "is_dcc")
        )
        if want_dcc:
            dcc_exact = [c for c in candidates if resolve_rule_subtype(c) == "dcc_markup"]
            dcc_combo = [c for c in candidates if resolve_rule_subtype(c) == "forex_and_dcc"]
            dcc_with_rate = [
                c
                for c in candidates
                if isinstance(c.parameters, ForeignTransactionFeeParams)
                and c.parameters.dcc_markup_percent is not None
            ]
            candidates = dcc_exact or dcc_combo or dcc_with_rate or candidates
        else:
            fx_exact = [c for c in candidates if resolve_rule_subtype(c) == "forex_markup"]
            fx_combo = [c for c in candidates if resolve_rule_subtype(c) == "forex_and_dcc"]
            if fx_exact:
                candidates = fx_exact
            elif fx_combo:
                candidates = fx_combo
            elif all(resolve_rule_subtype(c) == "dcc_markup" for c in candidates):
                return (
                    [],
                    (
                        "Only Dynamic Currency Conversion (DCC) fee clause(s) verified; "
                        "refusing to apply a DCC rate to a standard foreign currency transaction."
                    ),
                    ["forex_markup_percent"],
                )

    if len(candidates) > 1 and req.rule_type == RuleType.CASHBACK_LIMIT:
        req_cat = (ctx_str(req.context, "transaction_category") or "").lower()
        exact = [
            c
            for c in candidates
            if isinstance(c.parameters, CashbackLimitParams)
            and c.parameters.category.strip().lower() == req_cat
        ]
        if len(exact) == 1:
            candidates = exact
        elif req_cat:
            substr = [
                c
                for c in candidates
                if isinstance(c.parameters, CashbackLimitParams)
                and (
                    req_cat in c.parameters.category.strip().lower()
                    or c.parameters.category.strip().lower() in req_cat
                )
            ]
            if len(substr) == 1:
                candidates = substr
            elif len(substr) > 1:
                signatures = {
                    (c.parameters.rate_percent, c.parameters.cap_inr)
                    for c in substr
                    if isinstance(c.parameters, CashbackLimitParams)
                }
                if len(signatures) == 1:
                    best = max(
                        substr,
                        key=lambda c: len(
                            c.parameters.excluded_categories
                            if isinstance(c.parameters, CashbackLimitParams)
                            else []
                        ),
                    )
                    candidates = [best]
        if len(candidates) > 1:
            general = [
                c
                for c in candidates
                if isinstance(c.parameters, CashbackLimitParams)
                and c.parameters.category.strip().lower() in {"general", "all", "default"}
            ]
            if len(general) == 1:
                candidates = general

    if len(candidates) > 1 and req.rule_type == RuleType.ATM_WITHDRAWAL_FEE:
        req_scope = (ctx_str(req.context, "atm_network_scope") or "").lower()
        req_tier = (ctx_str(req.context, "location_tier") or "").lower()
        if req_scope:
            scoped = [
                c
                for c in candidates
                if isinstance(c.parameters, AtmWithdrawalFeeParams)
                and c.parameters.atm_network_scope == req_scope
            ]
            if scoped:
                candidates = scoped
        if len(candidates) > 1 and req_tier:
            tiered = [
                c
                for c in candidates
                if isinstance(c.parameters, AtmWithdrawalFeeParams)
                and c.parameters.location_tier == req_tier
            ]
            if tiered:
                candidates = tiered

    return candidates, None, []


def find_verified_gst_rate(
    report: CompilationReport, as_of_date: date | None
) -> tuple[Decimal | None, FinancialRule | None]:
    """Locate a verified TAX_RULE effective on `as_of_date` (or unique verbatim co-doc tax clause)."""
    rules, _ = select_verified_rules(report, RuleType.TAX_RULE, as_of_date)
    for r in rules:
        if isinstance(r.parameters, TaxRuleParams):
            return r.parameters.rate_percent, r
    co_doc = [
        vr.rule for vr in report.rules
        if vr.rule is not None and vr.rule.rule_type == RuleType.TAX_RULE
        and isinstance(vr.rule.parameters, TaxRuleParams)
        and vr.textual_match_status in {TextualMatchStatus.EXACT_MATCH, TextualMatchStatus.NORMALIZED_MATCH}
        and vr.table_match_status != TableMatchStatus.ROW_MISMATCH
        and vr.issues and all(i.code == "missing_effective_date" for i in vr.issues)
    ]
    if co_doc and len({r.parameters.rate_percent for r in co_doc}) == 1:
        return co_doc[0].parameters.rate_percent, co_doc[0]
    return None, None


def apply_gst(
    rule: FinancialRule,
    report: CompilationReport,
    req: EvaluationRequest,
    base_inr: Decimal,
    gst_applicable: bool,
    trace: list[EvaluationTraceStep],
    *,
    rate_percent: Decimal | None = None,
    waived: bool | None = None,
    extra_evidence_ids: list[str] | None = None,
) -> EvaluationResult:
    """Apply verified GST/tax using exact Decimal ROUND_HALF_UP arithmetic or abstain."""
    ev_ids = list(
        dict.fromkeys([*(c.evidence_id for c in rule.citations), *(extra_evidence_ids or [])])
    )
    rounded_base = round_inr(base_inr)

    if not gst_applicable:
        trace.append(
            EvaluationTraceStep(
                step="tax",
                formula="GST not applicable per verified clause",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return EvaluationResult(
            status=EvaluationStatus.COMPUTED,
            rule_type=rule.rule_type,
            as_of_date=req.as_of_date,
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
            base_amount_inr=rounded_base,
            gst_amount_inr=ZERO,
            total_amount_inr=rounded_base,
            rate_percent=rate_percent,
            waived=waived,
            trace=trace,
        )

    if rounded_base == ZERO:
        trace.append(
            EvaluationTraceStep(
                step="gst",
                formula="0.00 * GST = 0.00",
                value="0.00",
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        return EvaluationResult(
            status=EvaluationStatus.COMPUTED,
            rule_type=rule.rule_type,
            as_of_date=req.as_of_date,
            rule_id=rule.rule_id,
            evidence_ids=ev_ids,
            base_amount_inr=ZERO,
            gst_amount_inr=ZERO,
            total_amount_inr=ZERO,
            rate_percent=rate_percent,
            waived=waived,
            trace=trace,
        )

    gst_rate = req.gst_rate_percent
    tax_rule: FinancialRule | None = None
    if gst_rate is None:
        gst_rate, tax_rule = find_verified_gst_rate(report, req.as_of_date)
    if gst_rate is None:
        return abstain_result(
            rule.rule_type,
            "Clause states tax/GST is applicable, but no verified tax_rule exists in this contract and gst_rate_percent was not supplied.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["gst_rate_percent"],
            base_amount_inr=rounded_base,
            trace=trace,
        )
    if gst_rate < 0 or gst_rate > Decimal("28"):
        return abstain_result(
            rule.rule_type,
            f"Supplied gst_rate_percent ({gst_rate}%) is outside valid bounds [0, 28]%.",
            as_of_date=req.as_of_date,
            rule=rule,
            base_amount_inr=rounded_base,
            trace=trace,
        )

    tax_ev_ids = [c.evidence_id for c in tax_rule.citations] if tax_rule else ev_ids
    all_ev_ids = list(dict.fromkeys([*ev_ids, *tax_ev_ids]))

    with localcontext() as ctx:
        ctx.prec = 28
        gst_amt = round_inr(rounded_base * gst_rate / HUNDRED)
        total_amt = round_inr(rounded_base + gst_amt)

    trace.append(
        EvaluationTraceStep(
            step="gst",
            formula=f"{rounded_base} * {gst_rate}% / 100 (ROUND_HALF_UP)",
            value=str(gst_amt),
            rule_id=tax_rule.rule_id if tax_rule else rule.rule_id,
            evidence_ids=tax_ev_ids,
        )
    )
    return EvaluationResult(
        status=EvaluationStatus.COMPUTED,
        rule_type=rule.rule_type,
        as_of_date=req.as_of_date,
        rule_id=rule.rule_id,
        evidence_ids=all_ev_ids,
        base_amount_inr=rounded_base,
        gst_amount_inr=gst_amt,
        total_amount_inr=total_amt,
        rate_percent=rate_percent,
        waived=waived,
        trace=trace,
    )
