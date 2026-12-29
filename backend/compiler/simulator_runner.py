"""Deterministic single-charge and multi-cycle repayment simulator orchestration.

PURE PYTHON — ZERO eval(), exec(), LLM calls, or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.acquisition.registry import ContractRegistry
from backend.compiler.charge_reporting import (
    build_evidence_refs,
    collect_trace_rule_ids,
    find_rule_by_id,
    trace_to_calculation_steps,
)
from backend.compiler.charge_schemas import (
    CHARGE_TYPE_COST_HORIZON,
    CHARGE_TYPE_FINANCIAL_DIRECTION,
    CHARGE_TYPE_TO_RULE_TYPE,
)
from backend.compiler.decimal_context import EvalContext, round_inr
from backend.compiler.interpreter import evaluate_rule, simulate_revolving_repayment
from backend.compiler.version_matcher import build_version_summary, match_contract_version
from backend.schemas.charge_verification import (
    ContractVersionMatchRequest,
    ContractVersionSummary,
    CostHorizon,
    RepaymentSimulationRequest,
    RepaymentSimulationResponse,
    SimulatorRequest,
    SimulatorResponse,
    VersionMatchStatus,
)
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import RuleType
from backend.schemas.verification import CompilationReport, EvaluationRequest, EvaluationStatus


def resolve_simulator_report(
    registry: ContractRegistry,
    *,
    product_id: str | None,
    document_id: str | None,
    report_id: str | None,
    as_of_date: date | None,
    rule_type: RuleType | None,
) -> tuple[
    CompilationReport | None,
    DocumentRecord | None,
    ContractVersionSummary | None,
    VersionMatchStatus,
    str | None,
]:
    """Resolve the verified CompilationReport governing a simulation request."""
    if report_id:
        rep = registry.get_report(report_id)
        if rep is None:
            return (
                None,
                None,
                None,
                VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                f"Report {report_id!r} not found.",
            )
        doc = registry.get_document(rep.document_id)
        if doc is None:
            return (
                None,
                None,
                None,
                VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH,
                "Document for report not found.",
            )
        summary = build_version_summary(doc, rep)
        if as_of_date is not None:
            vm = match_contract_version(
                registry,
                ContractVersionMatchRequest(
                    document_id=doc.document_id,
                    as_of_date=as_of_date,
                    rule_type=rule_type,
                ),
            )
            if vm.status != VersionMatchStatus.MATCHED:
                return None, doc, vm.matched_version, vm.status, vm.abstention_reason
            return rep, doc, vm.matched_version, vm.status, None
        return rep, doc, summary, VersionMatchStatus.MATCHED, None

    vm = match_contract_version(
        registry,
        ContractVersionMatchRequest(
            product_id=product_id,
            document_id=document_id,
            as_of_date=as_of_date,
            rule_type=rule_type,
        ),
    )
    if (
        vm.status != VersionMatchStatus.MATCHED
        or vm.matched_version is None
        or not vm.matched_version.report_id
    ):
        return None, None, vm.matched_version, vm.status, vm.abstention_reason
    rep = registry.get_report(vm.matched_version.report_id)
    doc = registry.get_document(vm.matched_version.document_id)
    return rep, doc, vm.matched_version, vm.status, None


def _build_simulator_context(req: SimulatorRequest) -> EvalContext:
    ctx: EvalContext = {"is_dcc_transaction": req.is_dcc_transaction}
    if req.statement_balance_inr is not None:
        ctx["statement_balance_inr"] = str(req.statement_balance_inr)
        ctx["revolved_balance_inr"] = str(req.statement_balance_inr)
    if req.payment_amount_inr is not None:
        ctx["payment_amount_inr"] = str(req.payment_amount_inr)
    if req.minimum_amount_due_inr is not None:
        ctx["minimum_amount_due_inr"] = str(req.minimum_amount_due_inr)
    if req.overdue_days is not None:
        ctx["overdue_days"] = req.overdue_days
    if req.missed_payment_cycles is not None:
        ctx["missed_payment_cycles"] = req.missed_payment_cycles
    if req.cycle_balances_inr is not None:
        ctx["cycle_balances_inr"] = ",".join(str(x) for x in req.cycle_balances_inr)
    if req.annual_spend_inr is not None:
        ctx["annual_spend_inr"] = str(req.annual_spend_inr)
    if req.excluded_spend_inr is not None:
        ctx["excluded_spend_inr"] = str(req.excluded_spend_inr)
    if req.transaction_amount_inr is not None:
        amt_str = str(req.transaction_amount_inr)
        ctx["transaction_amount_inr"] = amt_str
        ctx["foreign_tx_inr"] = amt_str
        ctx["cash_withdrawal_inr"] = amt_str
        ctx["cashback_spend_inr"] = amt_str
    if req.monthly_atm_tx_count is not None:
        ctx["monthly_atm_tx_count"] = req.monthly_atm_tx_count
    if req.atm_network_scope is not None:
        ctx["atm_network_scope"] = req.atm_network_scope
    if req.location_tier is not None:
        ctx["location_tier"] = req.location_tier
    if req.monthly_average_balance_inr is not None:
        ctx["monthly_average_balance_inr"] = str(req.monthly_average_balance_inr)
    if req.transaction_category is not None:
        ctx["transaction_category"] = req.transaction_category
    if req.revolving_days is not None:
        ctx["days"] = req.revolving_days
    if req.prior_period_cashback_inr is not None:
        ctx["prior_period_cashback_inr"] = str(req.prior_period_cashback_inr)
    if req.credit_limit_inr is not None:
        ctx["credit_limit_inr"] = str(req.credit_limit_inr)
    if req.previous_cycle_paid_in_full is not None:
        ctx["previous_cycle_paid_in_full"] = req.previous_cycle_paid_in_full
    return ctx


def run_simulator(registry: ContractRegistry, req: SimulatorRequest) -> SimulatorResponse:
    """Fast deterministic simulation endpoint without any LLM invocation."""
    rule_type = CHARGE_TYPE_TO_RULE_TYPE[req.charge_type]
    cost_horizon = CHARGE_TYPE_COST_HORIZON[req.charge_type]
    financial_direction = CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type]

    rep, doc, summary, vm_status, err = resolve_simulator_report(
        registry,
        product_id=req.product_id,
        document_id=req.document_id,
        report_id=req.report_id,
        as_of_date=req.as_of_date,
        rule_type=rule_type,
    )
    if rep is None or err is not None:
        return SimulatorResponse(
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            status="abstain",
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            contract_version=summary,
            version_match_status=vm_status,
            abstention_reason=err or "Could not resolve verified contract for simulation.",
        )

    eval_res = evaluate_rule(
        rep,
        EvaluationRequest(
            report_id=rep.report_id,
            rule_type=rule_type,
            as_of_date=req.as_of_date,
            context=_build_simulator_context(req),
            gst_rate_percent=req.gst_rate_percent,
        ),
    )
    calc_steps = trace_to_calculation_steps(eval_res.trace)
    ev_refs = build_evidence_refs(rep, collect_trace_rule_ids(eval_res), doc, eval_res=eval_res)
    primary = find_rule_by_id(rep, eval_res.rule_id)

    if eval_res.status == EvaluationStatus.ABSTAIN:
        return SimulatorResponse(
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            status="abstain",
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            contract_version=summary,
            version_match_status=vm_status,
            rule_id=eval_res.rule_id,
            rule_summary=primary.summary if primary else None,
            calculation_steps=calc_steps,
            evidence_references=ev_refs,
            missing_fields=eval_res.missing_fields,
            abstention_reason=eval_res.abstention_reason,
        )

    breakdown: dict[str, str] = {}
    shown_amount = eval_res.total_amount_inr if req.tax_included else eval_res.base_amount_inr
    if shown_amount is not None:
        breakdown[cost_horizon.value] = str(shown_amount)
        if cost_horizon == CostHorizon.MONTHLY_RECURRING:
            breakdown["annualized_12_cycles_illustrative"] = str(
                round_inr(shown_amount * Decimal("12"))
            )

    return SimulatorResponse(
        is_hypothetical_simulation=req.is_hypothetical_simulation,
        status="computed",
        charge_type=req.charge_type,
        financial_direction=financial_direction,
        cost_horizon=cost_horizon,
        contract_version=summary,
        version_match_status=vm_status,
        rule_id=eval_res.rule_id,
        rule_summary=primary.summary if primary else None,
        base_amount_inr=eval_res.base_amount_inr,
        gst_amount_inr=eval_res.gst_amount_inr,
        total_amount_inr=eval_res.total_amount_inr,
        rate_percent=eval_res.rate_percent,
        waived=eval_res.waived,
        cost_breakdown_by_horizon=breakdown,
        calculation_steps=calc_steps,
        evidence_references=ev_refs,
    )


def run_repayment_simulator(
    registry: ContractRegistry, req: RepaymentSimulationRequest
) -> RepaymentSimulationResponse:
    """Multi-cycle deterministic revolving balance repayment simulator."""
    rep, doc, summary, vm_status, err = resolve_simulator_report(
        registry,
        product_id=req.product_id,
        document_id=req.document_id,
        report_id=req.report_id,
        as_of_date=req.as_of_date,
        rule_type=RuleType.INTEREST_RATE,
    )
    if rep is None or err is not None:
        return RepaymentSimulationResponse(
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            status="abstain",
            contract_version=summary,
            version_match_status=vm_status,
            abstention_reason=err or "Could not resolve verified contract for repayment simulation.",
        )

    return simulate_revolving_repayment(
        rep,
        req,
        contract_version=summary,
        version_match_status=vm_status,
        document_title=doc.title if doc else None,
        source_url=doc.source_url if doc else None,
    )
