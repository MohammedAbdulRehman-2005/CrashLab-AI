"""Structured ChargeVerificationResponse builders for each verification outcome phase.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from backend.acquisition.registry import ContractRegistry
from backend.compiler.charge_context import run_regulatory_assessment
from backend.compiler.charge_reporting import (
    build_clarification_template,
    build_evidence_refs,
    classify_financial_impact,
    find_verified_result_by_id,
    relevant_conflicts_for_rule_type,
)
from backend.compiler.charge_schemas import (
    CHARGE_TYPE_COST_HORIZON,
    CHARGE_TYPE_FINANCIAL_DIRECTION,
)
from backend.compiler.conflict_detector import build_compiled_rule_schema
from backend.compiler.decimal_context import ZERO, round_inr
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    CalculationStep,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionMatchResult,
    ContractVersionSummary,
    EvidenceQuality,
    EvidenceReference,
    FinancialImpact,
    FindingStatus,
    VersionMatchStatus,
)
from backend.schemas.common import utc_now
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import FinancialRule, RuleType
from backend.schemas.verification import (
    CompilationReport,
    ConflictingClauseFinding,
    EvaluationResult,
)

_MISSING_BY_VM_STATUS: dict[VersionMatchStatus, str] = {
    VersionMatchStatus.ABSTAIN_MISSING_DATE: "fee_assessment_date",
    VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT: "verified_compilation_report",
    VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH: "exact_matching_product_contract",
    VersionMatchStatus.ABSTAIN_AMBIGUOUS_VERSIONS: "unambiguous_supersession_linkage",
}


def base_response_kwargs(
    ver_id: str,
    req: ChargeVerificationRequest,
    *,
    reported_override: Decimal | None = None,
) -> dict[str, Any]:
    """Return common header fields shared by every ChargeVerificationResponse."""
    return {
        "verification_id": ver_id,
        "verified_at": utc_now(),
        "charge_type": req.charge_type,
        "financial_direction": CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type],
        "cost_horizon": CHARGE_TYPE_COST_HORIZON[req.charge_type],
        "is_hypothetical_simulation": req.is_hypothetical_simulation,
        "reported_charge_inr": (
            reported_override if reported_override is not None else req.reported_amount_inr
        ),
        "tax_included_in_reported": req.tax_included,
    }


def build_unmatched_version_response(
    ver_id: str,
    registry: ContractRegistry,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    as_of: date | None,
    rule_type: RuleType,
) -> ChargeVerificationResponse:
    """Build an abstention response when Contract Time Machine cannot establish a verified version."""
    ev_quality = (
        EvidenceQuality.UNVERIFIED
        if vm_result.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT
        else EvidenceQuality.MISSING
    )
    missing_list: list[str] = []
    if vm_result.status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL:
        missing_list.append(f"verified_contract_version_for_{as_of.isoformat() if as_of else 'date'}")
    elif vm_result.status in _MISSING_BY_VM_STATUS:
        missing_list.append(_MISSING_BY_VM_STATUS[vm_result.status])

    reason = vm_result.abstention_reason or "Could not establish governing contract version."
    unver_conflicts: list[ConflictingClauseFinding] = []
    unver_ev_refs: list[EvidenceReference] = []
    unver_raw_json: dict[str, Any] | None = None
    unver_compiled_schema: dict[str, Any] | None = None

    if (
        vm_result.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT
        and vm_result.matched_version is not None
        and vm_result.matched_version.report_id
    ):
        unver_rep = registry.get_report(vm_result.matched_version.report_id)
        unver_doc = registry.get_document(vm_result.matched_version.document_id)
        if unver_rep is not None and unver_rep.conflicting_clauses:
            blocking_c, all_c = relevant_conflicts_for_rule_type(
                unver_rep, rule_type, req.transaction_category
            )
            unver_conflicts = all_c
            if blocking_c:
                c_rule_ids = list(
                    dict.fromkeys(
                        [c.rule_a_id for c in blocking_c] + [c.rule_b_id for c in blocking_c]
                    )
                )
                unver_ev_refs = build_evidence_refs(unver_rep, c_rule_ids, unver_doc)
                first_vr = find_verified_result_by_id(unver_rep, blocking_c[0].rule_a_id)
                if first_vr is not None:
                    unver_raw_json = first_vr.raw_extracted_rule_json
                    unver_compiled_schema = (
                        first_vr.compiled_rule_schema or build_compiled_rule_schema(first_vr.rule)
                    )
                pages_cited = sorted({p for c in blocking_c for p in (c.page_a, c.page_b)})
                reason = (
                    f"CONFLICTING_CLAUSES detected for {rule_type.value} across page(s) "
                    f"{', '.join(str(p) for p in pages_cited)}; strictly abstaining instead of guessing."
                )
                missing_list.append("issuer_clarification_on_conflicting_clauses")

    reg_findings = run_regulatory_assessment(req, vm_result, as_of, None, None)
    tmpl = build_clarification_template(
        req=req,
        version=vm_result.matched_version,
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        expected_compared=None,
        reported=req.reported_amount_inr,
        diff=None,
        evidence_refs=unver_ev_refs,
        missing_info=missing_list,
        reason=reason,
    )
    return ChargeVerificationResponse(
        **base_response_kwargs(ver_id, req),
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.ABSTAIN,
        evidence_quality=EvidenceQuality.PARTIAL if unver_ev_refs else ev_quality,
        applicable_contract_version=vm_result.matched_version,
        version_match_status=vm_result.status,
        raw_extracted_rule_json=unver_raw_json,
        compiled_rule_schema=unver_compiled_schema,
        conflicting_clauses=unver_conflicts,
        evidence_references=unver_ev_refs,
        missing_information=missing_list,
        abstention_or_status_reason=reason,
        regulatory_findings=reg_findings,
        consumer_clarification_template=tmpl,
    )


def build_blocking_conflict_response(
    ver_id: str,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    matched_summary: ContractVersionSummary,
    report: CompilationReport,
    doc: DocumentRecord | None,
    as_of: date | None,
    rule_type: RuleType,
    blocking_conflicts: list[ConflictingClauseFinding],
    relevant_conflicts: list[ConflictingClauseFinding],
) -> ChargeVerificationResponse:
    """Build a hard-abstention response surfacing dual-page conflicting clause crops."""
    conflict_rule_ids = list(
        dict.fromkeys(
            [c.rule_a_id for c in blocking_conflicts] + [c.rule_b_id for c in blocking_conflicts]
        )
    )
    conflict_ev_refs = build_evidence_refs(report, conflict_rule_ids, doc)
    pages_cited = sorted({p for c in blocking_conflicts for p in (c.page_a, c.page_b)})
    reason = (
        f"CONFLICTING_CLAUSES detected for {rule_type.value} across page(s) "
        f"{', '.join(str(p) for p in pages_cited)} of the matched contract; "
        "strictly abstaining instead of guessing between contradictory clauses."
    )
    first_vr = find_verified_result_by_id(report, blocking_conflicts[0].rule_a_id)
    reg_findings = run_regulatory_assessment(req, vm_result, as_of, report, None)
    tmpl = build_clarification_template(
        req=req,
        version=matched_summary,
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        expected_compared=None,
        reported=req.reported_amount_inr,
        diff=None,
        evidence_refs=conflict_ev_refs,
        missing_info=["issuer_clarification_on_conflicting_clauses"],
        reason=reason,
    )
    return ChargeVerificationResponse(
        **base_response_kwargs(ver_id, req),
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.ABSTAIN,
        evidence_quality=EvidenceQuality.PARTIAL if conflict_ev_refs else EvidenceQuality.UNVERIFIED,
        applicable_contract_version=matched_summary,
        version_match_status=vm_result.status,
        applicable_rule_id=blocking_conflicts[0].rule_a_id,
        raw_extracted_rule_json=first_vr.raw_extracted_rule_json if first_vr else None,
        compiled_rule_schema=(
            first_vr.compiled_rule_schema
            if first_vr and first_vr.compiled_rule_schema
            else (build_compiled_rule_schema(first_vr.rule) if first_vr else None)
        ),
        conflicting_clauses=relevant_conflicts,
        evidence_references=conflict_ev_refs,
        missing_information=["issuer_clarification_on_conflicting_clauses"],
        abstention_or_status_reason=reason,
        regulatory_findings=reg_findings,
        consumer_clarification_template=tmpl,
    )


def build_comparison_response(
    ver_id: str,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    matched_summary: ContractVersionSummary,
    report: CompilationReport,
    as_of: date | None,
    eval_res: EvaluationResult,
    primary_rule: FinancialRule | None,
    primary_raw_json: dict[str, Any] | None,
    primary_compiled_schema: dict[str, Any] | None,
    relevant_conflicts: list[ConflictingClauseFinding],
    expected_base: Decimal | None,
    expected_gst: Decimal | None,
    expected_total: Decimal | None,
    expected_compared: Decimal,
    calc_steps: list[CalculationStep],
    ev_refs: list[EvidenceReference],
    exceptions: list[str],
) -> ChargeVerificationResponse:
    """Compare reported vs expected exact Decimal INR amounts and build final response."""
    assert req.reported_amount_inr is not None
    financial_direction = CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type]
    reported_rounded = round_inr(req.reported_amount_inr)
    expected_rounded = round_inr(expected_compared)
    diff = round_inr(reported_rounded - expected_rounded)

    calc_steps.append(
        CalculationStep(
            step="benefit_comparison" if financial_direction == "benefit" else "charge_comparison",
            description=(
                "Compare credited cashback / reward benefit against expected contractual benefit"
                if financial_direction == "benefit"
                else "Compare reported charge against expected "
                + ("total (GST included)" if req.tax_included else "base (GST excluded)")
            ),
            formula=f"reported({reported_rounded}) - expected({expected_rounded})",
            value=str(diff),
            rule_id=eval_res.rule_id,
            evidence_ids=eval_res.evidence_ids,
        )
    )

    if diff == ZERO:
        finding_status = FindingStatus.CONSISTENT
        reason = (
            f"Actual cashback credited (INR {reported_rounded}) matches the verified "
            f"contractual cashback / benefit (INR {expected_rounded}) exactly."
            if financial_direction == "benefit"
            else f"Reported charge (INR {reported_rounded}) matches the verified contractual "
            f"expected charge (INR {expected_rounded}) exactly."
        )
    else:
        finding_status = FindingStatus.POTENTIAL_DISCREPANCY
        if financial_direction == "benefit":
            direction = "shortfall" if diff < ZERO else "excess credit"
            reason = (
                f"Actual cashback credited (INR {reported_rounded}) differs from expected "
                f"contractual cashback / benefit (INR {expected_rounded}) by INR {diff} ({direction})."
            )
        else:
            direction = "higher than expected" if diff > ZERO else "lower than expected"
            reason = (
                f"Reported charge (INR {reported_rounded}) is {direction} compared to the "
                f"verified contractual charge (INR {expected_rounded}); difference is INR {diff}."
            )

    reg_findings = run_regulatory_assessment(req, vm_result, as_of, report, expected_rounded)
    tmpl = build_clarification_template(
        req=req,
        version=matched_summary,
        finding_status=finding_status,
        expected_compared=expected_rounded,
        reported=reported_rounded,
        diff=diff,
        evidence_refs=ev_refs,
        missing_info=[],
        reason=reason,
    )
    return ChargeVerificationResponse(
        **base_response_kwargs(ver_id, req, reported_override=reported_rounded),
        finding_status=finding_status,
        financial_impact=classify_financial_impact(diff),
        confidence=AssessmentConfidence.HIGH if not exceptions else AssessmentConfidence.MEDIUM,
        evidence_quality=EvidenceQuality.VERIFIED_PRIMARY if ev_refs else EvidenceQuality.PARTIAL,
        applicable_contract_version=matched_summary,
        version_match_status=vm_result.status,
        applicable_rule_id=eval_res.rule_id,
        applicable_rule_summary=primary_rule.summary if primary_rule else None,
        applicable_rule_parameters=(
            primary_rule.parameters.model_dump(mode="json") if primary_rule else None
        ),
        raw_extracted_rule_json=primary_raw_json,
        compiled_rule_schema=primary_compiled_schema,
        conflicting_clauses=relevant_conflicts,
        expected_base_charge_inr=expected_base,
        expected_gst_inr=expected_gst,
        expected_total_charge_inr=expected_total,
        expected_charge_compared_inr=expected_rounded,
        monetary_difference_inr=diff,
        waived_expected=eval_res.waived,
        calculation_steps=calc_steps,
        evidence_references=ev_refs,
        relevant_exceptions=exceptions,
        missing_information=[],
        abstention_or_status_reason=reason,
        regulatory_findings=reg_findings,
        consumer_clarification_template=tmpl,
    )
