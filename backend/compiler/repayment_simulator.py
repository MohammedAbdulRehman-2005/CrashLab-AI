"""Deterministic multi-cycle revolving balance repayment simulator.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Tracks principal separately from unpaid taxes and fees to enforce non-capitalization
of unpaid charges/GST (RBI Master Direction Para 9(b)(ii)).
"""

from __future__ import annotations

from decimal import Decimal, localcontext

from backend.compiler.decimal_context import (
    DAYS_IN_YEAR,
    HUNDRED,
    MONTHS_IN_YEAR,
    ZERO,
    round_inr,
)
from backend.compiler.eval_mad import compute_mad_from_params
from backend.compiler.rule_selector import find_verified_gst_rate, select_verified_rules
from backend.compiler.slab_matcher import match_late_fee_slab
from backend.schemas.charge_verification import (
    ContractVersionSummary,
    EvidenceReference,
    RepaymentCycleBreakdown,
    RepaymentSimulationRequest,
    RepaymentSimulationResponse,
    VersionMatchStatus,
)
from backend.schemas.rules import (
    FinancialRule,
    InterestMethod,
    InterestRateParams,
    LateFeeSlabParams,
    MinimumAmountDueParams,
    RuleType,
)
from backend.schemas.verification import CompilationReport


def _abstain_sim(
    reason: str,
    *,
    contract_version: ContractVersionSummary | None,
    version_match_status: VersionMatchStatus,
    missing_fields: list[str] | None = None,
) -> RepaymentSimulationResponse:
    return RepaymentSimulationResponse(
        status="abstain",
        contract_version=contract_version,
        version_match_status=version_match_status,
        missing_fields=missing_fields or [],
        abstention_reason=reason,
    )


def _collect_evidence_refs(
    rules: list[FinancialRule],
    *,
    document_title: str | None,
    source_url: str | None,
) -> list[EvidenceReference]:
    refs: list[EvidenceReference] = []
    seen: set[tuple[str, str]] = set()
    for r in rules:
        for c in r.citations:
            key = (c.evidence_id, r.rule_id)
            if key in seen:
                continue
            seen.add(key)
            refs.append(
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
    return refs


_CATCHALL_VARIANTS = frozenset(
    {
        "all other variants",
        "all other cards",
        "other variants",
        "other cards",
        "all variants",
        "all cards",
        "general",
        "standard",
    }
)


def _select_repayment_interest_rule(
    report: CompilationReport, as_of_date
) -> tuple[FinancialRule | None, str | None]:
    int_rules, int_err = select_verified_rules(report, RuleType.INTEREST_RATE, as_of_date)
    if not int_err and len(int_rules) == 1 and isinstance(int_rules[0].parameters, InterestRateParams):
        return int_rules[0], None

    # On multi-tier Master MITCs, fall back deterministically ONLY if there is a unique
    # general catch-all verified interest_rate rule active on as_of_date.
    candidates: list[FinancialRule] = []
    for vr in report.rules:
        r = vr.rule
        if (
            r is None
            or vr.verification_status.value != "verified_textual_structural"
            or r.rule_type != RuleType.INTEREST_RATE
            or not isinstance(r.parameters, InterestRateParams)
        ):
            continue
        ef, eu = r.effective_dates.effective_from, r.effective_dates.effective_until
        if as_of_date is not None:
            if (ef is not None and as_of_date < ef) or (eu is not None and as_of_date > eu):
                continue
        elif ef is not None or eu is not None:
            continue
        norm_var = (r.variant or "").strip().lower()
        if not norm_var or norm_var in _CATCHALL_VARIANTS:
            candidates.append(r)

    if len(candidates) == 1:
        return candidates[0], None
    return None, int_err or "Exactly one verified interest_rate rule is required for repayment simulation."


def simulate_revolving_repayment(
    report: CompilationReport,
    req: RepaymentSimulationRequest,
    *,
    contract_version: ContractVersionSummary | None = None,
    version_match_status: VersionMatchStatus = VersionMatchStatus.MATCHED,
    document_title: str | None = None,
    source_url: str | None = None,
) -> RepaymentSimulationResponse:
    """Run an exact Decimal multi-cycle revolving repayment schedule against verified rules."""
    if req.opening_balance_inr < 0:
        return _abstain_sim(
            "opening_balance_inr cannot be negative.",
            contract_version=contract_version,
            version_match_status=version_match_status,
        )
    if req.monthly_payment_inr is not None and req.monthly_payment_inr < 0:
        return _abstain_sim(
            "monthly_payment_inr cannot be negative.",
            contract_version=contract_version,
            version_match_status=version_match_status,
        )

    int_rule, int_err = _select_repayment_interest_rule(report, req.as_of_date)
    if int_rule is None or not isinstance(int_rule.parameters, InterestRateParams):
        return _abstain_sim(
            int_err or "Exactly one verified interest_rate rule is required for repayment simulation.",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["interest_rate_rule"],
        )
    int_params = int_rule.parameters
    assert isinstance(int_params, InterestRateParams)

    if int_params.methodology == InterestMethod.UNSPECIFIED:
        return _abstain_sim(
            (
                "Interest calculation methodology is unspecified in the verified contract; "
                "refusing to assume a billing method for multi-cycle repayment simulation."
            ),
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["interest_methodology"],
        )

    if int_params.annual_apr_percent is not None:
        annual_apr = int_params.annual_apr_percent
    elif int_params.monthly_rate_percent is not None:
        annual_apr = round_inr(int_params.monthly_rate_percent * MONTHS_IN_YEAR)
    else:
        return _abstain_sim(
            "Verified interest_rate rule lacks both annual_apr_percent and monthly_rate_percent.",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["annual_apr_percent"],
        )

    gst_rate = req.gst_rate_percent
    tax_rule: FinancialRule | None = None
    if gst_rate is None:
        gst_rate, tax_rule = find_verified_gst_rate(report, req.as_of_date)
    if gst_rate is None:
        return _abstain_sim(
            "No verified tax_rule exists in this contract and gst_rate_percent was not supplied.",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["gst_rate_percent"],
        )

    mad_rules, _ = select_verified_rules(report, RuleType.MINIMUM_AMOUNT_DUE, req.as_of_date)
    mad_rule = (
        mad_rules[0]
        if len(mad_rules) == 1 and isinstance(mad_rules[0].parameters, MinimumAmountDueParams)
        else None
    )
    if req.pay_minimum_only and mad_rule is None:
        return _abstain_sim(
            "pay_minimum_only=True requires a verified minimum_amount_due rule in this contract.",
            contract_version=contract_version,
            version_match_status=version_match_status,
            missing_fields=["minimum_amount_due_rule"],
        )

    late_rules, _ = select_verified_rules(report, RuleType.LATE_FEE_SLAB, req.as_of_date)
    late_rule = (
        late_rules[0]
        if len(late_rules) == 1 and isinstance(late_rules[0].parameters, LateFeeSlabParams)
        else None
    )

    used_rules = [r for r in (int_rule, tax_rule, mad_rule, late_rule) if r is not None]
    evidence_refs = _collect_evidence_refs(
        used_rules, document_title=document_title, source_url=source_url
    )

    principal = round_inr(req.opening_balance_inr)
    unpaid_charges_and_tax = ZERO
    total_interest = ZERO
    total_late_fees = ZERO
    total_gst = ZERO
    total_paid = ZERO
    schedule: list[RepaymentCycleBreakdown] = []
    notes: list[str] = [
        (
            f"Interest calculated on principal only ({int_params.methodology.value}, "
            f"{annual_apr}% APR, {req.days_per_cycle} days/cycle) without capitalizing unpaid fees or GST."
        ),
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
            interest = (
                round_inr(opening_principal * daily_rate * cycle_days)
                if opening_principal > ZERO
                else ZERO
            )
            gst_on_interest = round_inr(interest * gst_rate / HUNDRED)

            mad_due: Decimal | None = None
            if mad_rule is not None and isinstance(mad_rule.parameters, MinimumAmountDueParams):
                mad_ctx: dict[str, str | int | bool | None] = {
                    "fees_and_charges_inr": str(interest),
                    "gst_due_inr": str(gst_on_interest),
                }
                mad_due, _ = compute_mad_from_params(mad_rule.parameters, opening_principal, mad_ctx)
                max_due_before_late = round_inr(
                    opening_principal + unpaid_charges_and_tax + interest + gst_on_interest
                )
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
                lf, _, lf_err = match_late_fee_slab(late_rule.parameters, adjusted_out)
                if lf_err is None and lf is not None:
                    late_fee = lf
                    if late_rule.parameters.gst_applicable:
                        gst_on_late = round_inr(late_fee * gst_rate / HUNDRED)

            cycle_gst = round_inr(gst_on_interest + gst_on_late)
            cycle_charges_total = round_inr(unpaid_charges_and_tax + interest + late_fee + cycle_gst)
            total_due = round_inr(opening_principal + cycle_charges_total)
            actual_payment = min(planned_payment, total_due)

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
