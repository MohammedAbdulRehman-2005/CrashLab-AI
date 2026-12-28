"""Pure deterministic Python Decimal interpreter for verified financial rules.

ZERO eval(), exec(), compile(), subprocess, or dynamic expressions.
ZERO binary float arithmetic: all monetary and rate calculations use exact Python
Decimal (precision 28) rounded to 2 decimal places (INR paise) with ROUND_HALF_UP.

Abstains whenever rules are unverified, dates are unestablished/mismatched,
conflicts exist, billing methodology or rates are missing, or inputs are invalid/negative.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from backend.compiler.dsl import infer_fee_subtype, normalize_card_variant
from backend.schemas.charge_verification import (
    ContractVersionSummary,
    EvidenceReference,
    RepaymentCycleBreakdown,
    RepaymentSimulationRequest,
    RepaymentSimulationResponse,
    RoundingPolicy,
    VersionMatchStatus,
)
from backend.schemas.common import VerificationStatus
from backend.schemas.rules import (
    AllOfCondition,
    AnnualFeeWaiverParams,
    AnyOfCondition,
    CashAdvanceChargeParams,
    CashbackLimitParams,
    CompareOp,
    ConditionNode,
    FinancialRule,
    ForeignTransactionFeeParams,
    InterestMethod,
    InterestRateParams,
    JoiningFeeParams,
    LateFeeSlabParams,
    MetricComparison,
    MinimumAmountDueParams,
    NotCondition,
    RenewalFeeParams,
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

PAISE = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
DAYS_IN_YEAR = Decimal("365")
MONTHS_IN_YEAR = Decimal("12")
ROUNDING_POLICY = RoundingPolicy()


def round_inr(val: Decimal) -> Decimal:
    """Round an exact Decimal to 2 decimal places (INR paise) via ROUND_HALF_UP."""
    with localcontext() as ctx:
        ctx.prec = 28
        return val.quantize(PAISE, rounding=ROUND_HALF_UP)


_round_inr = round_inr


def _ctx_decimal(context: dict[str, str | int | bool | None], key: str) -> Decimal | None:
    raw = context.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        d = Decimal(str(raw).strip().replace(",", ""))
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _ctx_bool(context: dict[str, str | int | bool | None], key: str) -> bool | None:
    raw = context.get(key)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"true", "1", "yes"}:
            return True
        if low in {"false", "0", "no"}:
            return False
    return None


def _ctx_str(context: dict[str, str | int | bool | None], key: str) -> str | None:
    raw = context.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    return s if s else None


def _parse_decimal_list(raw: str | None) -> list[Decimal] | None:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        return None
    out: list[Decimal] = []
    for p in parts:
        try:
            d = Decimal(p)
        except InvalidOperation:
            return None
        if not d.is_finite():
            return None
        out.append(d)
    return out


def _matches_excluded_category(category: str | None, excluded: list[str]) -> str | None:
    if not category or not excluded:
        return None
    norm_cat = category.strip().lower()
    for excl in excluded:
        norm_excl = excl.strip().lower()
        if not norm_excl:
            continue
        if norm_cat == norm_excl or norm_excl in norm_cat or norm_cat in norm_excl:
            return excl
    return None


def evaluate_condition(
    node: ConditionNode,
    context: dict[str, str | int | bool | None],
) -> tuple[bool | None, list[str]]:
    """Evaluate a closed condition AST using Decimal comparisons only."""
    if isinstance(node, MetricComparison):
        val = _ctx_decimal(context, node.metric.value)
        if val is None:
            return None, [node.metric.value]
        target = node.value
        if node.op == CompareOp.LT:
            return val < target, []
        if node.op == CompareOp.LTE:
            return val <= target, []
        if node.op == CompareOp.GT:
            return val > target, []
        if node.op == CompareOp.GTE:
            return val >= target, []
        if node.op == CompareOp.EQ:
            return val == target, []
        if node.op == CompareOp.NEQ:
            return val != target, []
        return None, [node.metric.value]

    if isinstance(node, NotCondition):
        sub, missing = evaluate_condition(node.clause, context)
        if sub is None:
            return None, missing
        return (not sub), []

    if isinstance(node, AllOfCondition):
        missing_all: list[str] = []
        any_unknown = False
        for clause in node.clauses:
            res, miss = evaluate_condition(clause, context)
            if res is False:
                return False, []
            if res is None:
                any_unknown = True
                missing_all.extend(miss)
        return (None, sorted(set(missing_all))) if any_unknown else (True, [])

    if isinstance(node, AnyOfCondition):
        missing_all = []
        any_unknown = False
        for clause in node.clauses:
            res, miss = evaluate_condition(clause, context)
            if res is True:
                return True, []
            if res is None:
                any_unknown = True
                missing_all.extend(miss)
        return (None, sorted(set(missing_all))) if any_unknown else (False, [])

    return None, []


def _abstain(
    rule_type: RuleType,
    reason: str,
    *,
    as_of_date: date | None = None,
    rule: FinancialRule | None = None,
    missing_fields: list[str] | None = None,
    base_amount_inr: Decimal | None = None,
    trace: list[EvaluationTraceStep] | None = None,
) -> EvaluationResult:
    return EvaluationResult(
        status=EvaluationStatus.ABSTAIN,
        rule_type=rule_type,
        as_of_date=as_of_date,
        rule_id=rule.rule_id if rule else None,
        evidence_ids=[c.evidence_id for c in rule.citations] if rule else [],
        base_amount_inr=base_amount_inr,
        abstention_reason=reason,
        missing_fields=missing_fields or [],
        trace=trace or [],
    )


def _select_verified_rules(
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
        return [], f"No verified rule of type {rule_type.value!r} available in report {report.report_id}."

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
            return (
                [],
                f"No verified {rule_type.value!r} rule is effective on {as_of_date}.",
            )
        return matched, None

    return candidates, None


def _find_verified_gst_rate(
    report: CompilationReport, as_of_date: date | None
) -> tuple[Decimal | None, FinancialRule | None]:
    rules, _ = _select_verified_rules(report, RuleType.TAX_RULE, as_of_date)
    for r in rules:
        if isinstance(r.parameters, TaxRuleParams):
            return r.parameters.rate_percent, r
    return None, None


def _apply_gst(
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
    ev_ids = list(dict.fromkeys([*(c.evidence_id for c in rule.citations), *(extra_evidence_ids or [])]))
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
        gst_rate, tax_rule = _find_verified_gst_rate(report, req.as_of_date)
    if gst_rate is None:
        return _abstain(
            rule.rule_type,
            "Clause states tax/GST is applicable, but no verified tax_rule exists in this contract and gst_rate_percent was not supplied.",
            as_of_date=req.as_of_date,
            rule=rule,
            missing_fields=["gst_rate_percent"],
            base_amount_inr=rounded_base,
            trace=trace,
        )
    if gst_rate < 0 or gst_rate > Decimal("28"):
        return _abstain(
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


def _match_late_fee_slab(
    p: LateFeeSlabParams, balance_inr: Decimal
) -> tuple[Decimal | None, str | None, str | None]:
    """Match a non-negative balance against verified slabs.

    Returns (base_fee_inr, formula, error_reason).
    """
    matched_slab = None
    for slab in p.slabs:
        lo_ok = (
            balance_inr >= slab.min_amount_inr
            if slab.min_inclusive
            else balance_inr > slab.min_amount_inr
        )
        if slab.max_amount_inr is None:
            hi_ok = True
        else:
            hi_ok = (
                balance_inr <= slab.max_amount_inr
                if slab.max_inclusive
                else balance_inr < slab.max_amount_inr
            )
        if lo_ok and hi_ok:
            matched_slab = slab
            break

    if matched_slab is None:
        if balance_inr == ZERO:
            return ZERO, "zero balance -> no late payment fee", None
        return (
            None,
            None,
            f"Balance {balance_inr} INR does not fall into any verified late fee slab.",
        )

    with localcontext() as ctx:
        ctx.prec = 28
        if matched_slab.fee_amount_inr is not None:
            lo_b = "[" if matched_slab.min_inclusive else "("
            hi_b = "]" if matched_slab.max_inclusive else ")"
            hi_txt = str(matched_slab.max_amount_inr) if matched_slab.max_amount_inr is not None else "∞"
            return (
                round_inr(matched_slab.fee_amount_inr),
                f"slab {lo_b}{matched_slab.min_amount_inr}, {hi_txt}{hi_b} flat fee",
                None,
            )
        if matched_slab.fee_percent is not None:
            raw_fee = balance_inr * matched_slab.fee_percent / HUNDRED
            if matched_slab.min_fee_inr is not None and raw_fee < matched_slab.min_fee_inr:
                raw_fee = matched_slab.min_fee_inr
            if matched_slab.max_fee_inr is not None and raw_fee > matched_slab.max_fee_inr:
                raw_fee = matched_slab.max_fee_inr
            return (
                round_inr(raw_fee),
                f"{balance_inr} * {matched_slab.fee_percent}% / 100 (bounded)",
                None,
            )
    return None, None, "Matched slab lacks fee amount or percentage."


def _compute_mad_from_params(
    p: MinimumAmountDueParams,
    retail_balance: Decimal,
    context: dict[str, str | int | bool | None],
) -> tuple[Decimal, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        pct_part = (
            retail_balance * p.percent_of_retail_due / HUNDRED
            if p.percent_of_retail_due is not None
            else ZERO
        )
        floor_part = p.flat_floor_inr if p.flat_floor_inr is not None else ZERO
        base_mad = min(retail_balance, max(pct_part, floor_part))
        formula_parts = [
            f"min({retail_balance}, max({retail_balance} * {p.percent_of_retail_due or 0}%, {floor_part}))"
        ]
        additions = ZERO
        if p.include_full_emi:
            emi = _ctx_decimal(context, "emi_amount_inr")
            if emi is not None and emi > 0:
                additions += emi
                formula_parts.append(f"+ EMI({emi})")
        if p.include_full_fees_and_charges:
            fees = _ctx_decimal(context, "fees_and_charges_inr")
            if fees is not None and fees > 0:
                additions += fees
                formula_parts.append(f"+ fees({fees})")
        if p.include_full_gst:
            gst_due = _ctx_decimal(context, "gst_due_inr")
            if gst_due is not None and gst_due > 0:
                additions += gst_due
                formula_parts.append(f"+ GST({gst_due})")
        if p.include_overlimit_amount:
            overlimit = _ctx_decimal(context, "overlimit_amount_inr")
            if overlimit is not None and overlimit > 0:
                additions += overlimit
                formula_parts.append(f"+ overlimit({overlimit})")
        return round_inr(base_mad + additions), " ".join(formula_parts)


def _effective_rule_subtype(rule: FinancialRule) -> str:
    if rule.fee_subtype:
        return rule.fee_subtype
    quote = rule.citations[0].source_quote if rule.citations else ""
    return infer_fee_subtype(
        rule.rule_type,
        source_quote=quote,
        summary=rule.summary,
        params=rule.parameters,
    )


def evaluate_rule(report: CompilationReport, req: EvaluationRequest) -> EvaluationResult:
    """Select the unique date-matched verified rule and execute deterministically."""
    candidates, err = _select_verified_rules(report, req.rule_type, req.as_of_date)
    if err is not None:
        return _abstain(req.rule_type, err, as_of_date=req.as_of_date)

    # Scoped card-variant filtering when multiple variant rules coexist in a master schedule
    req_variant = _ctx_str(req.context, "variant") or _ctx_str(req.context, "product_scope")
    if len(candidates) > 1 and req_variant:
        sample = candidates[0]
        req_norm_var = normalize_card_variant(
            req_variant, issuer=sample.issuer, product_name=sample.product_name
        )
        exact_var = [
            c
            for c in candidates
            if normalize_card_variant(
                c.product_scope or c.variant,
                issuer=c.issuer,
                product_name=c.product_name,
            )
            == req_norm_var
        ]
        if exact_var:
            candidates = exact_var

    # Subtype-aware selection for FOREIGN_TRANSACTION_FEE (dcc_markup vs forex_markup)
    if req.rule_type == RuleType.FOREIGN_TRANSACTION_FEE:
        want_dcc = bool(
            _ctx_bool(req.context, "is_dcc_transaction") or _ctx_bool(req.context, "is_dcc")
        )
        if want_dcc:
            dcc_exact = [c for c in candidates if _effective_rule_subtype(c) == "dcc_markup"]
            dcc_combo = [c for c in candidates if _effective_rule_subtype(c) == "forex_and_dcc"]
            dcc_with_rate = [
                c
                for c in candidates
                if isinstance(c.parameters, ForeignTransactionFeeParams)
                and c.parameters.dcc_markup_percent is not None
            ]
            if dcc_exact:
                candidates = dcc_exact
            elif dcc_combo:
                candidates = dcc_combo
            elif dcc_with_rate:
                candidates = dcc_with_rate
        else:
            fx_exact = [c for c in candidates if _effective_rule_subtype(c) == "forex_markup"]
            fx_combo = [c for c in candidates if _effective_rule_subtype(c) == "forex_and_dcc"]
            if fx_exact:
                candidates = fx_exact
            elif fx_combo:
                candidates = fx_combo
            elif all(_effective_rule_subtype(c) == "dcc_markup" for c in candidates):
                return _abstain(
                    req.rule_type,
                    (
                        "Only Dynamic Currency Conversion (DCC) fee clause(s) verified; "
                        "refusing to apply a DCC rate to a standard foreign currency transaction."
                    ),
                    as_of_date=req.as_of_date,
                    missing_fields=["forex_markup_percent"],
                )

    # Category-aware disambiguation for CASHBACK_LIMIT when multiple categories exist
    if len(candidates) > 1 and req.rule_type == RuleType.CASHBACK_LIMIT:
        req_cat = (_ctx_str(req.context, "transaction_category") or "").lower()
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
                # If multiple clauses from the same contract repeat identical (rate, cap),
                # keep the most informative clause without guessing conflicting rates.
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

    if len(candidates) > 1:
        return _abstain(
            req.rule_type,
            f"Ambiguous rule match: {len(candidates)} verified {req.rule_type.value!r} rules match.",
            as_of_date=req.as_of_date,
        )

    rule = candidates[0]
    ev_ids = [c.evidence_id for c in rule.citations]
    trace: list[EvaluationTraceStep] = []

    if rule.condition is not None:
        cond_result, missing = evaluate_condition(rule.condition, req.context)
        if cond_result is None:
            return _abstain(
                req.rule_type,
                "Missing context metric(s) required to evaluate rule condition.",
                as_of_date=req.as_of_date,
                rule=rule,
                missing_fields=missing,
            )
        trace.append(
            EvaluationTraceStep(
                step="condition",
                formula=rule.condition.kind,
                value=str(cond_result),
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
            )
        )
        if not cond_result:
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=ZERO,
                gst_amount_inr=ZERO,
                total_amount_inr=ZERO,
                waived=True,
                trace=trace,
            )

    p = rule.parameters
    with localcontext() as ctx:
        ctx.prec = 28

        # ------------------------------------------------------------------
        # JOINING FEE (first-year / one-time, flat or % of limit, optional reversal)
        # ------------------------------------------------------------------
        if isinstance(p, JoiningFeeParams):
            if p.reversal_spend_threshold_inr is not None:
                win_spend = _ctx_decimal(req.context, "spend_within_window_inr")
                days_since = _ctx_decimal(req.context, "days_since_issuance")
                if win_spend is not None:
                    if win_spend < 0:
                        return _abstain(
                            req.rule_type,
                            "spend_within_window_inr cannot be negative.",
                            as_of_date=req.as_of_date,
                            rule=rule,
                        )
                    within_window = True
                    if p.reversal_window_days is not None and days_since is not None:
                        if days_since < 0:
                            return _abstain(
                                req.rule_type,
                                "days_since_issuance cannot be negative.",
                                as_of_date=req.as_of_date,
                                rule=rule,
                            )
                        within_window = days_since <= Decimal(p.reversal_window_days)
                    if within_window and win_spend >= p.reversal_spend_threshold_inr:
                        trace.append(
                            EvaluationTraceStep(
                                step="joining_fee_reversal",
                                formula=f"{win_spend} >= {p.reversal_spend_threshold_inr} within window",
                                value="0.00 (reversed/waived)",
                                rule_id=rule.rule_id,
                                evidence_ids=ev_ids,
                            )
                        )
                        return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

            if p.amount_inr is not None:
                base = p.amount_inr
                formula = "flat first-year joining fee"
            elif p.percent_of_limit is not None:
                limit_inr = _ctx_decimal(req.context, "credit_limit_inr")
                if limit_inr is None:
                    return _abstain(
                        req.rule_type,
                        "Joining fee is percentage-based and requires credit_limit_inr.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                        missing_fields=["credit_limit_inr"],
                    )
                if limit_inr < 0:
                    return _abstain(
                        req.rule_type,
                        "credit_limit_inr cannot be negative.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                    )
                base = round_inr(limit_inr * p.percent_of_limit / HUNDRED)
                formula = f"{limit_inr} * {p.percent_of_limit}% / 100"
            else:
                return _abstain(
                    req.rule_type,
                    "Joining fee rule lacks amount_inr and percent_of_limit.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )

            trace.append(
                EvaluationTraceStep(
                    step="joining_fee_base",
                    formula=formula,
                    value=str(round_inr(base)),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(rule, report, req, base, p.gst_applicable, trace, waived=False)

        # ------------------------------------------------------------------
        # RENEWAL FEE (subsequent-year, auto-checks verified spend waiver if spend supplied)
        # ------------------------------------------------------------------
        if isinstance(p, RenewalFeeParams):
            annual_spend = _ctx_decimal(req.context, "annual_spend_inr")
            excluded_spend = _ctx_decimal(req.context, "excluded_spend_inr") or ZERO
            if annual_spend is not None and annual_spend < 0:
                return _abstain(
                    req.rule_type,
                    "annual_spend_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            if excluded_spend < 0:
                return _abstain(
                    req.rule_type,
                    "excluded_spend_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )

            extra_ev: list[str] = []
            if annual_spend is not None:
                waiver_rules, _ = _select_verified_rules(
                    report, RuleType.ANNUAL_FEE_WAIVER, req.as_of_date
                )
                if len(waiver_rules) == 1 and isinstance(
                    waiver_rules[0].parameters, AnnualFeeWaiverParams
                ):
                    wr = waiver_rules[0]
                    wp = wr.parameters
                    assert isinstance(wp, AnnualFeeWaiverParams)
                    extra_ev = [c.evidence_id for c in wr.citations]
                    tx_cat = _ctx_str(req.context, "transaction_category")
                    excl_hit = _matches_excluded_category(tx_cat, wp.excluded_categories)
                    eligible = ZERO if excl_hit else max(ZERO, annual_spend - excluded_spend)
                    waived = eligible >= wp.spend_threshold_inr
                    trace.append(
                        EvaluationTraceStep(
                            step="renewal_waiver_check",
                            formula=(
                                f"category {tx_cat!r} excluded ({excl_hit}) -> eligible 0.00"
                                if excl_hit
                                else f"eligible({annual_spend} - {excluded_spend} = {eligible}) >= {wp.spend_threshold_inr}"
                            ),
                            value=str(waived),
                            rule_id=wr.rule_id,
                            evidence_ids=extra_ev,
                        )
                    )
                    if waived:
                        return _apply_gst(
                            rule,
                            report,
                            req,
                            ZERO,
                            p.gst_applicable,
                            trace,
                            waived=True,
                            extra_evidence_ids=extra_ev,
                        )

            trace.append(
                EvaluationTraceStep(
                    step="renewal_fee_base",
                    formula="flat subsequent-year renewal fee",
                    value=str(round_inr(p.amount_inr)),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(
                rule,
                report,
                req,
                p.amount_inr,
                p.gst_applicable,
                trace,
                waived=False,
                extra_evidence_ids=extra_ev,
            )

        # ------------------------------------------------------------------
        # ANNUAL FEE WAIVER (spend threshold + excluded spend / categories)
        # ------------------------------------------------------------------
        if isinstance(p, AnnualFeeWaiverParams):
            spend = _ctx_decimal(req.context, "annual_spend_inr")
            if spend is None:
                return _abstain(
                    req.rule_type,
                    "Missing annual_spend_inr to evaluate annual fee waiver.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["annual_spend_inr"],
                )
            if spend < 0:
                return _abstain(
                    req.rule_type,
                    "annual_spend_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            excluded_spend = _ctx_decimal(req.context, "excluded_spend_inr") or ZERO
            if excluded_spend < 0:
                return _abstain(
                    req.rule_type,
                    "excluded_spend_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            tx_cat = _ctx_str(req.context, "transaction_category")
            excl_hit = _matches_excluded_category(tx_cat, p.excluded_categories)
            if excl_hit is not None:
                eligible = ZERO
                formula = f"category {tx_cat!r} excluded by {excl_hit!r} -> eligible_spend=0.00 < {p.spend_threshold_inr}"
            else:
                eligible = max(ZERO, spend - excluded_spend)
                formula = (
                    f"({spend} - {excluded_spend}) = {eligible} >= {p.spend_threshold_inr}"
                    if excluded_spend > 0
                    else f"{spend} >= {p.spend_threshold_inr}"
                )
            waived = eligible >= p.spend_threshold_inr
            trace.append(
                EvaluationTraceStep(
                    step="waiver_check",
                    formula=formula,
                    value=str(waived),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=ZERO if waived else None,
                gst_amount_inr=ZERO if waived else None,
                total_amount_inr=ZERO if waived else None,
                waived=waived,
                trace=trace,
            )

        # ------------------------------------------------------------------
        # LATE FEE SLAB (exact boundaries, grace days, zero/neg, partial, multi-cycle)
        # ------------------------------------------------------------------
        if isinstance(p, LateFeeSlabParams):
            bal = _ctx_decimal(req.context, "statement_balance_inr")
            if bal is None:
                return _abstain(
                    req.rule_type,
                    "Missing statement_balance_inr to select late fee slab.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["statement_balance_inr"],
                )
            if bal < 0:
                return _abstain(
                    req.rule_type,
                    "statement_balance_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )

            overdue_days = _ctx_decimal(req.context, "overdue_days")
            if overdue_days is not None:
                if overdue_days < 0:
                    return _abstain(
                        req.rule_type,
                        "overdue_days cannot be negative.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                    )
                if overdue_days == 0:
                    trace.append(
                        EvaluationTraceStep(
                            step="overdue_check",
                            formula="overdue_days == 0 (paid on or before due date)",
                            value="0.00",
                            rule_id=rule.rule_id,
                            evidence_ids=ev_ids,
                        )
                    )
                    return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)
                if p.grace_days is not None and overdue_days <= Decimal(p.grace_days):
                    trace.append(
                        EvaluationTraceStep(
                            step="grace_period_check",
                            formula=f"overdue_days({overdue_days}) <= grace_days({p.grace_days})",
                            value="0.00 (within grace period)",
                            rule_id=rule.rule_id,
                            evidence_ids=ev_ids,
                        )
                    )
                    return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

            missed_cycles = _ctx_decimal(req.context, "missed_payment_cycles")
            if missed_cycles is not None:
                if missed_cycles < 0 or missed_cycles != int(missed_cycles):
                    return _abstain(
                        req.rule_type,
                        "missed_payment_cycles must be a non-negative integer.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                    )
                if missed_cycles == 0:
                    trace.append(
                        EvaluationTraceStep(
                            step="missed_cycles_check",
                            formula="missed_payment_cycles == 0",
                            value="0.00",
                            rule_id=rule.rule_id,
                            evidence_ids=ev_ids,
                        )
                    )
                    return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)
                if missed_cycles > 1:
                    raw_cycle_bals = _ctx_str(req.context, "cycle_balances_inr")
                    cycle_bals = _parse_decimal_list(raw_cycle_bals)
                    if cycle_bals is None or len(cycle_bals) != int(missed_cycles):
                        return _abstain(
                            req.rule_type,
                            (
                                f"Multi-cycle missed payment ({int(missed_cycles)} cycles) requires exact "
                                "per-cycle balances in cycle_balances_inr; refusing to assume subsequent balances."
                            ),
                            as_of_date=req.as_of_date,
                            rule=rule,
                            missing_fields=["cycle_balances_inr"],
                        )
                    total_base = ZERO
                    for idx, c_bal in enumerate(cycle_bals, start=1):
                        if c_bal < 0:
                            return _abstain(
                                req.rule_type,
                                f"Cycle {idx} balance ({c_bal}) cannot be negative.",
                                as_of_date=req.as_of_date,
                                rule=rule,
                            )
                        c_fee, c_formula, c_err = _match_late_fee_slab(p, c_bal)
                        if c_err is not None or c_fee is None:
                            return _abstain(
                                req.rule_type,
                                c_err or "Cycle slab evaluation failed.",
                                as_of_date=req.as_of_date,
                                rule=rule,
                            )
                        total_base += c_fee
                        trace.append(
                            EvaluationTraceStep(
                                step=f"cycle_{idx}_late_fee_slab",
                                formula=f"balance={c_bal}: {c_formula}",
                                value=str(c_fee),
                                rule_id=rule.rule_id,
                                evidence_ids=ev_ids,
                            )
                        )
                    return _apply_gst(
                        rule,
                        report,
                        req,
                        total_base,
                        p.gst_applicable,
                        trace,
                        waived=(total_base == ZERO),
                    )

            # Partial payment handling
            effective_bal = bal
            extra_ev: list[str] = []
            payment_amt = _ctx_decimal(req.context, "payment_amount_inr")
            if payment_amt is not None:
                if payment_amt < 0:
                    return _abstain(
                        req.rule_type,
                        "payment_amount_inr cannot be negative.",
                        as_of_date=req.as_of_date,
                        rule=rule,
                    )
                paid_on_time_or_in_grace = (
                    overdue_days is None
                    or overdue_days == 0
                    or (p.grace_days is not None and overdue_days <= Decimal(p.grace_days))
                )
                if payment_amt >= bal and paid_on_time_or_in_grace:
                    trace.append(
                        EvaluationTraceStep(
                            step="payment_check",
                            formula=f"payment({payment_amt}) >= statement_balance({bal})",
                            value="0.00 (paid in full)",
                            rule_id=rule.rule_id,
                            evidence_ids=ev_ids,
                        )
                    )
                    return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

                if payment_amt > ZERO and payment_amt < bal:
                    mad_inr = _ctx_decimal(req.context, "minimum_amount_due_inr")
                    if mad_inr is not None and mad_inr < 0:
                        return _abstain(
                            req.rule_type,
                            "minimum_amount_due_inr cannot be negative.",
                            as_of_date=req.as_of_date,
                            rule=rule,
                        )
                    if mad_inr is None:
                        mad_rules, _ = _select_verified_rules(
                            report, RuleType.MINIMUM_AMOUNT_DUE, req.as_of_date
                        )
                        if len(mad_rules) == 1 and isinstance(
                            mad_rules[0].parameters, MinimumAmountDueParams
                        ):
                            mr = mad_rules[0]
                            assert isinstance(mr.parameters, MinimumAmountDueParams)
                            mad_inr, mad_formula = _compute_mad_from_params(
                                mr.parameters, bal, req.context
                            )
                            extra_ev = [c.evidence_id for c in mr.citations]
                            trace.append(
                                EvaluationTraceStep(
                                    step="mad_lookup",
                                    formula=mad_formula,
                                    value=str(mad_inr),
                                    rule_id=mr.rule_id,
                                    evidence_ids=extra_ev,
                                )
                            )
                    if mad_inr is None:
                        return _abstain(
                            req.rule_type,
                            (
                                "Partial payment supplied, but minimum_amount_due_inr is missing and "
                                "no verified minimum_amount_due rule exists in this contract."
                            ),
                            as_of_date=req.as_of_date,
                            rule=rule,
                            missing_fields=["minimum_amount_due_inr"],
                            trace=trace,
                        )
                    if payment_amt >= mad_inr and paid_on_time_or_in_grace:
                        trace.append(
                            EvaluationTraceStep(
                                step="partial_payment_mad_satisfied",
                                formula=f"payment({payment_amt}) >= MAD({mad_inr})",
                                value="0.00 (MAD met; revolving interest may still apply)",
                                rule_id=rule.rule_id,
                                evidence_ids=ev_ids,
                            )
                        )
                        return _apply_gst(
                            rule,
                            report,
                            req,
                            ZERO,
                            p.gst_applicable,
                            trace,
                            waived=True,
                            extra_evidence_ids=extra_ev,
                        )
                    effective_bal = round_inr(max(ZERO, bal - payment_amt))
                    trace.append(
                        EvaluationTraceStep(
                            step="adjusted_outstanding_balance",
                            formula=f"statement_balance({bal}) - partial_payment({payment_amt})",
                            value=str(effective_bal),
                            rule_id=rule.rule_id,
                            evidence_ids=ev_ids,
                        )
                    )

            base, formula, slab_err = _match_late_fee_slab(p, effective_bal)
            if slab_err is not None or base is None or formula is None:
                return _abstain(
                    req.rule_type,
                    slab_err or "Failed to match late fee slab.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    trace=trace,
                )

            trace.append(
                EvaluationTraceStep(
                    step="late_fee_slab_match",
                    formula=formula,
                    value=str(base),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(
                rule,
                report,
                req,
                base,
                p.gst_applicable,
                trace,
                waived=(base == ZERO),
                extra_evidence_ids=extra_ev,
            )

        # ------------------------------------------------------------------
        # INTEREST RATE / REVOLVING FINANCE CHARGE
        # ------------------------------------------------------------------
        if isinstance(p, InterestRateParams):
            bal = _ctx_decimal(req.context, "revolved_balance_inr")
            days = _ctx_decimal(req.context, "days")
            if bal is None or days is None:
                missing = []
                if bal is None:
                    missing.append("revolved_balance_inr")
                if days is None:
                    missing.append("days")
                return _abstain(
                    req.rule_type,
                    "Missing revolved_balance_inr or days for interest computation.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=missing,
                )
            if bal < 0 or days < 0:
                return _abstain(
                    req.rule_type,
                    "revolved_balance_inr and days must be non-negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            if p.methodology == InterestMethod.UNSPECIFIED:
                return _abstain(
                    req.rule_type,
                    (
                        "Interest calculation methodology is unspecified in the verified contract; "
                        "refusing to assume a billing methodology."
                    ),
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["interest_methodology"],
                )
            if bal == 0 or days == 0:
                trace.append(
                    EvaluationTraceStep(
                        step="finance_charge",
                        formula="zero balance or zero days -> 0.00",
                        value="0.00",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return _apply_gst(rule, report, req, ZERO, True, trace, waived=True)

            prev_paid_full = _ctx_bool(req.context, "previous_cycle_paid_in_full")
            is_cash = _ctx_bool(req.context, "is_cash_advance") or False
            if (
                prev_paid_full is True
                and not is_cash
                and p.interest_free_max_days is not None
                and days <= Decimal(p.interest_free_max_days)
            ):
                trace.append(
                    EvaluationTraceStep(
                        step="interest_free_grace_check",
                        formula=f"previous_cycle_paid_in_full=True and days({days}) <= max_grace({p.interest_free_max_days})",
                        value="0.00 (within interest-free period)",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return _apply_gst(rule, report, req, ZERO, True, trace, waived=True)

            if p.annual_apr_percent is not None:
                daily_rate = p.annual_apr_percent / HUNDRED / DAYS_IN_YEAR
                formula = f"{bal} * ({p.annual_apr_percent}% / 365) * {days} [{p.methodology.value}]"
                rate_out = p.annual_apr_percent
            elif p.monthly_rate_percent is not None:
                annualized = p.monthly_rate_percent * MONTHS_IN_YEAR
                daily_rate = annualized / HUNDRED / DAYS_IN_YEAR
                formula = f"{bal} * ({p.monthly_rate_percent}% * 12 / 365) * {days} [{p.methodology.value}]"
                rate_out = p.monthly_rate_percent
            else:
                return _abstain(
                    req.rule_type,
                    "No interest rate defined in verified contract.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )

            interest = round_inr(bal * daily_rate * days)
            trace.append(
                EvaluationTraceStep(
                    step="finance_charge",
                    formula=formula,
                    value=str(interest),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(
                rule, report, req, interest, True, trace, rate_percent=rate_out, waived=False
            )

        # ------------------------------------------------------------------
        # CASH ADVANCE CHARGE
        # ------------------------------------------------------------------
        if isinstance(p, CashAdvanceChargeParams):
            amt = _ctx_decimal(req.context, "cash_withdrawal_inr")
            if amt is None:
                return _abstain(
                    req.rule_type,
                    "Missing cash_withdrawal_inr.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["cash_withdrawal_inr"],
                )
            if amt < 0:
                return _abstain(
                    req.rule_type,
                    "cash_withdrawal_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            if amt == 0:
                trace.append(
                    EvaluationTraceStep(
                        step="cash_advance_base",
                        formula="zero withdrawal -> 0.00",
                        value="0.00",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return _apply_gst(rule, report, req, ZERO, p.gst_applicable, trace, waived=True)

            pct_fee = (amt * p.fee_percent / HUNDRED) if p.fee_percent is not None else ZERO
            base = max(pct_fee, p.min_fee_inr) if p.min_fee_inr is not None else pct_fee
            if p.max_fee_inr is not None and base > p.max_fee_inr:
                base = p.max_fee_inr
            rounded_base = round_inr(base)
            note = " (interest accrues from day 1)" if p.interest_from_day_one else ""
            trace.append(
                EvaluationTraceStep(
                    step="cash_advance_base",
                    formula=(
                        f"max({p.min_fee_inr or 0}, {amt} * {p.fee_percent or 0}% / 100)"
                        + (f" capped at {p.max_fee_inr}" if p.max_fee_inr is not None else "")
                        + note
                    ),
                    value=str(rounded_base),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(
                rule,
                report,
                req,
                rounded_base,
                p.gst_applicable,
                trace,
                rate_percent=p.fee_percent,
                waived=False,
            )

        # ------------------------------------------------------------------
        # FOREIGN TRANSACTION & DCC FEE
        # ------------------------------------------------------------------
        if isinstance(p, ForeignTransactionFeeParams):
            amt = _ctx_decimal(req.context, "foreign_tx_inr")
            if amt is None:
                return _abstain(
                    req.rule_type,
                    "Missing foreign_tx_inr.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["foreign_tx_inr"],
                )
            if amt < 0:
                return _abstain(
                    req.rule_type,
                    "foreign_tx_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            is_dcc = bool(
                _ctx_bool(req.context, "is_dcc_transaction") or _ctx_bool(req.context, "is_dcc")
            )
            if is_dcc:
                if p.dcc_markup_percent is not None:
                    applied_rate = p.dcc_markup_percent
                elif _effective_rule_subtype(rule) == "dcc_markup":
                    applied_rate = p.markup_percent
                else:
                    return _abstain(
                        req.rule_type,
                        (
                            "Dynamic Currency Conversion (DCC) fee requested, but no verified "
                            "dcc_markup_percent exists in this contract; refusing to assume DCC rate."
                        ),
                        as_of_date=req.as_of_date,
                        rule=rule,
                        missing_fields=["dcc_markup_percent"],
                    )
                step_name = "dcc_markup_base"
            else:
                applied_rate = p.markup_percent
                step_name = "forex_markup_base"

            if amt == 0:
                trace.append(
                    EvaluationTraceStep(
                        step=step_name,
                        formula="zero transaction amount -> 0.00",
                        value="0.00",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return _apply_gst(
                    rule,
                    report,
                    req,
                    ZERO,
                    p.gst_applicable,
                    trace,
                    rate_percent=applied_rate,
                    waived=True,
                )

            base = round_inr(amt * applied_rate / HUNDRED)
            trace.append(
                EvaluationTraceStep(
                    step=step_name,
                    formula=f"{amt} * {applied_rate}% / 100",
                    value=str(base),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return _apply_gst(
                rule,
                report,
                req,
                base,
                p.gst_applicable,
                trace,
                rate_percent=applied_rate,
                waived=False,
            )

        # ------------------------------------------------------------------
        # MINIMUM AMOUNT DUE
        # ------------------------------------------------------------------
        if isinstance(p, MinimumAmountDueParams):
            retail = _ctx_decimal(req.context, "statement_balance_inr")
            if retail is None:
                return _abstain(
                    req.rule_type,
                    "Missing statement_balance_inr for Minimum Amount Due calculation.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["statement_balance_inr"],
                )
            if retail < 0:
                return _abstain(
                    req.rule_type,
                    "statement_balance_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            mad, mad_formula = _compute_mad_from_params(p, retail, req.context)
            trace.append(
                EvaluationTraceStep(
                    step="mad_base",
                    formula=mad_formula,
                    value=str(mad),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=mad,
                total_amount_inr=mad,
                trace=trace,
            )

        # ------------------------------------------------------------------
        # CASHBACK LIMIT (exclusions, caps, prior-period cap exhaustion)
        # ------------------------------------------------------------------
        if isinstance(p, CashbackLimitParams):
            spend = _ctx_decimal(req.context, "cashback_spend_inr")
            if spend is None or p.rate_percent is None:
                return _abstain(
                    req.rule_type,
                    "Missing cashback_spend_inr or rule rate_percent.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["cashback_spend_inr"] if spend is None else ["rate_percent"],
                )
            if spend < 0:
                return _abstain(
                    req.rule_type,
                    "cashback_spend_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            prior_cb = _ctx_decimal(req.context, "prior_period_cashback_inr") or ZERO
            if prior_cb < 0:
                return _abstain(
                    req.rule_type,
                    "prior_period_cashback_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )

            tx_cat = _ctx_str(req.context, "transaction_category")
            excl_hit = _matches_excluded_category(tx_cat, p.excluded_categories)
            if excl_hit is not None:
                trace.append(
                    EvaluationTraceStep(
                        step="cashback_category_exclusion",
                        formula=f"category {tx_cat!r} excluded by verified clause ({excl_hit!r})",
                        value="0.00",
                        rule_id=rule.rule_id,
                        evidence_ids=ev_ids,
                    )
                )
                return EvaluationResult(
                    status=EvaluationStatus.COMPUTED,
                    rule_type=req.rule_type,
                    as_of_date=req.as_of_date,
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                    base_amount_inr=ZERO,
                    gst_amount_inr=ZERO,
                    total_amount_inr=ZERO,
                    rate_percent=ZERO,
                    waived=True,
                    trace=trace,
                )

            raw_earned = round_inr(spend * p.rate_percent / HUNDRED)
            earned = raw_earned
            cap_note = "uncapped"
            if p.cap_inr is not None:
                remaining_cap = max(ZERO, p.cap_inr - prior_cb)
                earned = min(raw_earned, remaining_cap)
                cap_note = f"remaining_cap=max(0, {p.cap_inr} - {prior_cb})={remaining_cap}"

            trace.append(
                EvaluationTraceStep(
                    step="cashback",
                    formula=f"min({spend} * {p.rate_percent}% / 100 = {raw_earned}, {cap_note})",
                    value=str(round_inr(earned)),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=round_inr(earned),
                gst_amount_inr=ZERO,
                total_amount_inr=round_inr(earned),
                rate_percent=p.rate_percent,
                waived=False,
                trace=trace,
            )

        # ------------------------------------------------------------------
        # TAX RULE
        # ------------------------------------------------------------------
        if isinstance(p, TaxRuleParams):
            amt = _ctx_decimal(req.context, "taxable_amount_inr")
            if amt is None:
                return _abstain(
                    req.rule_type,
                    "Missing taxable_amount_inr.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                    missing_fields=["taxable_amount_inr"],
                )
            if amt < 0:
                return _abstain(
                    req.rule_type,
                    "taxable_amount_inr cannot be negative.",
                    as_of_date=req.as_of_date,
                    rule=rule,
                )
            tax = round_inr(amt * p.rate_percent / HUNDRED)
            trace.append(
                EvaluationTraceStep(
                    step="tax",
                    formula=f"{amt} * {p.rate_percent}% / 100",
                    value=str(tax),
                    rule_id=rule.rule_id,
                    evidence_ids=ev_ids,
                )
            )
            return EvaluationResult(
                status=EvaluationStatus.COMPUTED,
                rule_type=req.rule_type,
                as_of_date=req.as_of_date,
                rule_id=rule.rule_id,
                evidence_ids=ev_ids,
                base_amount_inr=round_inr(amt),
                gst_amount_inr=tax,
                total_amount_inr=round_inr(amt + tax),
                rate_percent=p.rate_percent,
                trace=trace,
            )

    return _abstain(
        req.rule_type,
        f"Rule type {req.rule_type.value!r} is declarative and not directly executable as a charge.",
        as_of_date=req.as_of_date,
        rule=rule,
    )


def simulate_revolving_repayment(
    report: CompilationReport,
    req: RepaymentSimulationRequest,
    *,
    contract_version: ContractVersionSummary | None = None,
    version_match_status: VersionMatchStatus = VersionMatchStatus.MATCHED,
    document_title: str | None = None,
    source_url: str | None = None,
) -> RepaymentSimulationResponse:
    """Deterministic multi-cycle revolving balance repayment simulation.

    Requires verified INTEREST_RATE (with explicit methodology), verified TAX_RULE
    (or explicit gst_rate_percent), and verified MINIMUM_AMOUNT_DUE when pay_minimum_only=True.
    Strictly tracks principal separately from unpaid taxes/fees to prevent capitalization
    of unpaid charges/taxes (RBI Master Direction Para 9(b)(ii)).
    """
    if req.opening_balance_inr < 0:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            abstention_reason="opening_balance_inr cannot be negative.",
        )
    if req.monthly_payment_inr is not None and req.monthly_payment_inr < 0:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            abstention_reason="monthly_payment_inr cannot be negative.",
        )

    int_rules, int_err = _select_verified_rules(report, RuleType.INTEREST_RATE, req.as_of_date)
    if int_err or len(int_rules) != 1 or not isinstance(int_rules[0].parameters, InterestRateParams):
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["interest_rate_rule"],
            abstention_reason=int_err
            or "Exactly one verified interest_rate rule is required for repayment simulation.",
        )
    int_rule = int_rules[0]
    int_params = int_rule.parameters
    assert isinstance(int_params, InterestRateParams)

    if int_params.methodology == InterestMethod.UNSPECIFIED:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["interest_methodology"],
            abstention_reason=(
                "Interest calculation methodology is unspecified in the verified contract; "
                "refusing to assume a billing method for multi-cycle repayment simulation."
            ),
        )

    if int_params.annual_apr_percent is not None:
        annual_apr = int_params.annual_apr_percent
    elif int_params.monthly_rate_percent is not None:
        annual_apr = round_inr(int_params.monthly_rate_percent * MONTHS_IN_YEAR)
    else:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["annual_apr_percent"],
            abstention_reason="Verified interest_rate rule lacks both annual_apr_percent and monthly_rate_percent.",
        )

    gst_rate = req.gst_rate_percent
    tax_rule: FinancialRule | None = None
    if gst_rate is None:
        gst_rate, tax_rule = _find_verified_gst_rate(report, req.as_of_date)
    if gst_rate is None:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["gst_rate_percent"],
            abstention_reason=(
                "No verified tax_rule exists in this contract and gst_rate_percent was not supplied."
            ),
        )

    mad_rules, _ = _select_verified_rules(report, RuleType.MINIMUM_AMOUNT_DUE, req.as_of_date)
    mad_rule = (
        mad_rules[0]
        if len(mad_rules) == 1 and isinstance(mad_rules[0].parameters, MinimumAmountDueParams)
        else None
    )
    if req.pay_minimum_only and mad_rule is None:
        return RepaymentSimulationResponse(
            status="abstain",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["minimum_amount_due_rule"],
            abstention_reason=(
                "pay_minimum_only=True requires a verified minimum_amount_due rule in this contract."
            ),
        )

    late_rules, _ = _select_verified_rules(report, RuleType.LATE_FEE_SLAB, req.as_of_date)
    late_rule = (
        late_rules[0]
        if len(late_rules) == 1 and isinstance(late_rules[0].parameters, LateFeeSlabParams)
        else None
    )

    used_rules: list[FinancialRule] = [int_rule]
    if tax_rule is not None:
        used_rules.append(tax_rule)
    if mad_rule is not None:
        used_rules.append(mad_rule)
    if late_rule is not None:
        used_rules.append(late_rule)

    evidence_refs: list[EvidenceReference] = []
    seen_ev: set[tuple[str, str]] = set()
    for r in used_rules:
        for c in r.citations:
            key = (c.evidence_id, r.rule_id)
            if key in seen_ev:
                continue
            seen_ev.add(key)
            evidence_refs.append(
                EvidenceReference(
                    evidence_id=c.evidence_id,
                    document_id=c.document_id,
                    document_sha256=c.document_sha256,
                    page_number=c.page_number,
                    source_quote=c.source_quote,
                    document_title=document_title,
                    source_url=source_url,
                    rule_id=r.rule_id,
                    table_ref=c.table_ref,
                )
            )

    principal = round_inr(req.opening_balance_inr)
    unpaid_charges_and_tax = ZERO
    total_interest = ZERO
    total_late_fees = ZERO
    total_gst = ZERO
    total_paid = ZERO
    schedule: list[RepaymentCycleBreakdown] = []
    notes: list[str] = [
        f"Interest calculated on principal only ({int_params.methodology.value}, {annual_apr}% APR, {req.days_per_cycle} days/cycle) without capitalizing unpaid fees or GST.",
        "Payments are allocated to GST, fees/charges, and finance charges before reducing retail principal.",
    ]

    with localcontext() as ctx:
        ctx.prec = 28
        daily_rate = annual_apr / HUNDRED / DAYS_IN_YEAR
        cycle_days = Decimal(req.days_per_cycle)

        for cycle in range(1, req.cycles + 1):
            if principal <= ZERO and unpaid_charges_and_tax <= ZERO:
                break

            opening_principal = principal
            interest = round_inr(opening_principal * daily_rate * cycle_days) if opening_principal > ZERO else ZERO
            gst_on_interest = round_inr(interest * gst_rate / HUNDRED)

            # Calculate MAD before payment allocation
            mad_due: Decimal | None = None
            if mad_rule is not None and isinstance(mad_rule.parameters, MinimumAmountDueParams):
                mad_ctx: dict[str, str | int | bool | None] = {
                    "fees_and_charges_inr": str(interest),
                    "gst_due_inr": str(gst_on_interest),
                }
                mad_due, _ = _compute_mad_from_params(mad_rule.parameters, opening_principal, mad_ctx)
                max_due_before_late = round_inr(opening_principal + unpaid_charges_and_tax + interest + gst_on_interest)
                mad_due = min(mad_due, max_due_before_late)

            if req.pay_minimum_only:
                assert mad_due is not None
                planned_payment = mad_due
            else:
                assert req.monthly_payment_inr is not None
                planned_payment = round_inr(req.monthly_payment_inr)

            late_fee = ZERO
            gst_on_late = ZERO
            if (
                mad_due is not None
                and planned_payment < mad_due
                and late_rule is not None
                and isinstance(late_rule.parameters, LateFeeSlabParams)
            ):
                adjusted_out = round_inr(max(ZERO, opening_principal - planned_payment))
                lf, _, lf_err = _match_late_fee_slab(late_rule.parameters, adjusted_out)
                if lf_err is None and lf is not None:
                    late_fee = lf
                    if late_rule.parameters.gst_applicable:
                        gst_on_late = round_inr(late_fee * gst_rate / HUNDRED)

            cycle_gst = round_inr(gst_on_interest + gst_on_late)
            cycle_charges_total = round_inr(unpaid_charges_and_tax + interest + late_fee + cycle_gst)
            total_due = round_inr(opening_principal + cycle_charges_total)
            actual_payment = min(planned_payment, total_due)

            # Allocate payment to charges & GST first, then principal (standard Indian issuer waterfall)
            if actual_payment >= cycle_charges_total:
                rem_for_principal = round_inr(actual_payment - cycle_charges_total)
                unpaid_charges_and_tax = ZERO
                principal = round_inr(max(ZERO, opening_principal - rem_for_principal))
            else:
                unpaid_charges_and_tax = round_inr(cycle_charges_total - actual_payment)
                principal = opening_principal

            total_interest = round_inr(total_interest + interest)
            total_late_fees = round_inr(total_late_fees + late_fee)
            total_gst = round_inr(total_gst + cycle_gst)
            total_paid = round_inr(total_paid + actual_payment)

            schedule.append(
                RepaymentCycleBreakdown(
                    cycle_number=cycle,
                    opening_principal_inr=opening_principal,
                    interest_charge_inr=interest,
                    late_fee_inr=late_fee,
                    gst_on_charges_inr=cycle_gst,
                    minimum_amount_due_inr=mad_due,
                    payment_applied_inr=actual_payment,
                    closing_principal_inr=principal,
                    unpaid_charges_and_tax_inr=unpaid_charges_and_tax,
                    total_closing_outstanding_inr=round_inr(principal + unpaid_charges_and_tax),
                )
            )

    ending = round_inr(principal + unpaid_charges_and_tax)
    return RepaymentSimulationResponse(
        status="computed",
        contract_version=contract_version,
        version_match_status=version_match_status,
        interest_methodology=int_params.methodology.value,
        annual_apr_percent=annual_apr,
        cycles_simulated=len(schedule),
        paid_off=(ending == ZERO),
        total_interest_inr=total_interest,
        total_late_fees_inr=total_late_fees,
        total_gst_inr=total_gst,
        total_paid_inr=total_paid,
        ending_outstanding_inr=ending,
        schedule=schedule,
        evidence_references=evidence_refs,
        notes=notes,
    )
