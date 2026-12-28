"""Charge Verifier & Financial Simulator orchestration engine facade.

Coordinates:
1. Dynamic per-charge-type input validation & schema discovery (`charge_schemas.py`)
2. Strict Contract Time Machine version matching (`version_matcher.py`)
3. Pure Python Decimal rule execution (`interpreter.py`)
4. Tax-included vs tax-excluded exact comparison (`charge_responses.py`)
5. Curated RBI Master Direction evidence-based regulatory assessment (`charge_context.py`)
6. Optional on-demand Gemini 4 Carbon plain-language synthesis (`charge_reporting.py`)

Re-exports all public charge-verifier and simulator APIs for full backward compatibility.
"""

from __future__ import annotations

import uuid

from backend.acquisition.registry import ContractRegistry
from backend.compiler.charge_abstain import (
    build_interpreter_abstain_response,
    build_missing_reported_response,
    check_early_guards,
)
from backend.compiler.charge_context import (
    build_interpreter_context,
    resolve_assessment_date,
    run_regulatory_assessment,
)
from backend.compiler.charge_reporting import (
    build_evidence_refs,
    collect_trace_rule_ids,
    find_rule_by_id,
    find_verified_result_by_id,
    maybe_attach_carbon,
    relevant_conflicts_for_rule_type,
    trace_to_calculation_steps,
)
from backend.compiler.charge_responses import (
    base_response_kwargs,
    build_blocking_conflict_response,
    build_comparison_response,
    build_unmatched_version_response,
)
from backend.compiler.charge_schemas import (
    CHARGE_TYPE_COST_HORIZON,
    CHARGE_TYPE_FINANCIAL_DIRECTION,
    CHARGE_TYPE_TO_RULE_TYPE,
    get_charge_type_schema,
    list_charge_type_schemas,
)
from backend.compiler.conflict_detector import build_compiled_rule_schema
from backend.compiler.decimal_context import ZERO
from backend.compiler.interpreter import evaluate_rule
from backend.compiler.simulator_runner import run_repayment_simulator, run_simulator
from backend.compiler.version_matcher import match_contract_version
from backend.config import Settings
from backend.gemini.carbon_synthesizer import GeminiCarbonSynthesizer
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    ChargeType,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionMatchRequest,
    EvidenceQuality,
    FinancialImpact,
    FindingStatus,
    VersionMatchStatus,
)
from backend.schemas.rules import RuleType
from backend.schemas.verification import EvaluationRequest, EvaluationStatus

__all__ = [
    "CHARGE_TYPE_COST_HORIZON",
    "CHARGE_TYPE_FINANCIAL_DIRECTION",
    "CHARGE_TYPE_TO_RULE_TYPE",
    "ZERO",
    "get_charge_type_schema",
    "list_charge_type_schemas",
    "run_repayment_simulator",
    "run_simulator",
    "verify_charge",
]


def verify_charge(
    registry: ContractRegistry,
    req: ChargeVerificationRequest,
    *,
    settings: Settings | None = None,
    carbon_synthesizer: GeminiCarbonSynthesizer | None = None,
) -> ChargeVerificationResponse:
    """Execute full deterministic charge verification with optional Carbon synthesis."""
    ver_id = f"ver_{uuid.uuid4().hex[:12]}"
    rule_type = CHARGE_TYPE_TO_RULE_TYPE[req.charge_type]
    as_of = resolve_assessment_date(req)

    early = check_early_guards(ver_id, req, as_of)
    if early is not None:
        return early

    pinned_report = registry.get_report(req.report_id) if req.report_id else None
    pinned_doc = registry.get_document(pinned_report.document_id) if pinned_report else None
    vm_result = match_contract_version(
        registry,
        ContractVersionMatchRequest(
            product_id=req.product_id if not pinned_doc else None,
            document_id=pinned_doc.document_id if pinned_doc else req.document_id,
            issuer=req.issuer,
            product_name=req.product_name,
            variant=req.variant,
            as_of_date=as_of,
            rule_type=rule_type,
        ),
    )

    if vm_result.status != VersionMatchStatus.MATCHED or vm_result.matched_version is None:
        resp = build_unmatched_version_response(ver_id, registry, req, vm_result, as_of, rule_type)
        return maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    matched_summary = vm_result.matched_version
    report = (
        pinned_report
        if pinned_report and pinned_report.report_id == matched_summary.report_id
        else (registry.get_report(matched_summary.report_id) if matched_summary.report_id else None)
    )
    doc = registry.get_document(matched_summary.document_id)
    if report is None:
        reason = "Matched contract summary references a report that could not be loaded."
        return ChargeVerificationResponse(
            **base_response_kwargs(ver_id, req),
            finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.MISSING,
            applicable_contract_version=matched_summary,
            version_match_status=VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT,
            missing_information=["verified_compilation_report"],
            abstention_or_status_reason=reason,
            consumer_clarification_template=reason,
        )

    blocking_conflicts, relevant_conflicts = relevant_conflicts_for_rule_type(
        report, rule_type, req.transaction_category
    )
    if blocking_conflicts:
        resp = build_blocking_conflict_response(
            ver_id, req, vm_result, matched_summary, report, doc, as_of, rule_type,
            blocking_conflicts, relevant_conflicts,
        )
        return maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    ctx, initial_missing = build_interpreter_context(req)
    eval_res = evaluate_rule(
        report,
        EvaluationRequest(
            report_id=report.report_id,
            rule_type=rule_type,
            as_of_date=as_of,
            context=ctx,
            gst_rate_percent=req.gst_rate_percent,
        ),
    )

    calc_steps = trace_to_calculation_steps(eval_res.trace)
    used_rule_ids = collect_trace_rule_ids(eval_res)
    ev_refs = build_evidence_refs(report, used_rule_ids, doc)
    primary_rule = find_rule_by_id(report, eval_res.rule_id)
    primary_vr = find_verified_result_by_id(report, eval_res.rule_id)
    primary_raw_json = primary_vr.raw_extracted_rule_json if primary_vr else None
    primary_compiled_schema = (
        primary_vr.compiled_rule_schema
        if primary_vr and primary_vr.compiled_rule_schema is not None
        else build_compiled_rule_schema(primary_rule)
    )
    exceptions = list(
        dict.fromkeys(
            (primary_rule.exceptions if primary_rule else [])
            + (primary_rule.prerequisites if primary_rule else [])
            + vm_result.product_exceptions_noted
        )
    )

    if eval_res.status == EvaluationStatus.ABSTAIN:
        resp = build_interpreter_abstain_response(
            ver_id, req, vm_result, matched_summary, report, as_of, eval_res, initial_missing,
            primary_rule, primary_raw_json, primary_compiled_schema, relevant_conflicts,
            calc_steps, ev_refs, exceptions,
        )
        return maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    expected_base, expected_gst, expected_total = (
        eval_res.base_amount_inr,
        eval_res.gst_amount_inr,
        eval_res.total_amount_inr,
    )
    if req.charge_type == ChargeType.ANNUAL_FEE_WAIVER and eval_res.waived is False:
        ren_res = evaluate_rule(
            report,
            EvaluationRequest(
                report_id=report.report_id,
                rule_type=RuleType.RENEWAL_FEE,
                as_of_date=as_of,
                context={},
                gst_rate_percent=req.gst_rate_percent,
            ),
        )
        if ren_res.status == EvaluationStatus.COMPUTED:
            expected_base, expected_gst, expected_total = (
                ren_res.base_amount_inr, ren_res.gst_amount_inr, ren_res.total_amount_inr
            )
            calc_steps.extend(trace_to_calculation_steps(ren_res.trace))
            if ren_res.rule_id:
                used_rule_ids.append(ren_res.rule_id)
                ev_refs = build_evidence_refs(report, used_rule_ids, doc)

    expected_compared = (
        expected_base
        if req.charge_type == ChargeType.CASHBACK_CAP_EXCLUSION or not req.tax_included
        else expected_total
    )

    if req.reported_amount_inr is None:
        resp = build_missing_reported_response(
            ver_id, req, vm_result, matched_summary, report, as_of, eval_res,
            primary_rule, primary_raw_json, primary_compiled_schema, relevant_conflicts,
            expected_base, expected_gst, expected_total, expected_compared,
            calc_steps, ev_refs, exceptions,
        )
        return maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    if expected_compared is None:
        reason = "Expected contractual amount could not be determined from the verified rule."
        return ChargeVerificationResponse(
            **base_response_kwargs(ver_id, req),
            finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.PARTIAL,
            applicable_contract_version=matched_summary,
            version_match_status=vm_result.status,
            applicable_rule_id=eval_res.rule_id,
            waived_expected=eval_res.waived,
            calculation_steps=calc_steps,
            evidence_references=ev_refs,
            missing_information=["expected_charge_amount"],
            abstention_or_status_reason=reason,
            regulatory_findings=run_regulatory_assessment(req, vm_result, as_of, report, None),
            consumer_clarification_template=reason,
        )

    resp = build_comparison_response(
        ver_id, req, vm_result, matched_summary, report, as_of, eval_res,
        primary_rule, primary_raw_json, primary_compiled_schema, relevant_conflicts,
        expected_base, expected_gst, expected_total, expected_compared,
        calc_steps, ev_refs, exceptions,
    )
    return maybe_attach_carbon(resp, req, settings, carbon_synthesizer)
