"""Guardrail and abstention ChargeVerificationResponse builders.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from backend.compiler.charge_context import run_regulatory_assessment
from backend.compiler.charge_reporting import build_clarification_template
from backend.compiler.charge_responses import base_response_kwargs
from backend.compiler.decimal_context import ZERO
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    CalculationStep,
    ChargeType,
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
from backend.schemas.rules import FinancialRule
from backend.schemas.verification import (
    CompilationReport,
    ConflictingClauseFinding,
    EvaluationResult,
)


def check_early_guards(
    ver_id: str, req: ChargeVerificationRequest, as_of: date | None
) -> ChargeVerificationResponse | None:
    """Reject membership-year mismatches and negative reported amounts before version lookup."""
    if (
        req.charge_type == ChargeType.JOINING_FEE
        and req.card_membership_year is not None
        and req.card_membership_year >= 2
    ):
        reason = (
            f"Joining fee is a first-year charge and is not applicable to membership year "
            f"{req.card_membership_year}; evaluate under renewal_fee instead."
        )
        tmpl = build_clarification_template(
            req=req,
            version=None,
            finding_status=FindingStatus.NOT_APPLICABLE,
            expected_compared=None,
            reported=req.reported_amount_inr,
            diff=None,
            evidence_refs=[],
            missing_info=[],
            reason=reason,
        )
        return ChargeVerificationResponse(
            **base_response_kwargs(ver_id, req),
            finding_status=FindingStatus.NOT_APPLICABLE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.HIGH,
            evidence_quality=EvidenceQuality.MISSING,
            version_match_status=VersionMatchStatus.MATCHED,
            abstention_or_status_reason=reason,
            consumer_clarification_template=tmpl,
        )

    if req.reported_amount_inr is not None and req.reported_amount_inr < ZERO:
        reason = (
            f"Reported amount ({req.reported_amount_inr} INR) is negative; negative charges "
            "(credits/reversals) are not supported for fee overcharge verification."
        )
        return ChargeVerificationResponse(
            **base_response_kwargs(ver_id, req),
            finding_status=FindingStatus.UNSUPPORTED_SCENARIO,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.MISSING,
            version_match_status=(
                VersionMatchStatus.ABSTAIN_MISSING_DATE
                if as_of is None
                else VersionMatchStatus.MATCHED
            ),
            abstention_or_status_reason=reason,
            consumer_clarification_template=reason,
        )
    return None


def build_interpreter_abstain_response(
    ver_id: str,
    req: ChargeVerificationRequest,
    vm_result: ContractVersionMatchResult,
    matched_summary: ContractVersionSummary,
    report: CompilationReport,
    as_of: date | None,
    eval_res: EvaluationResult,
    initial_missing: list[str],
    primary_rule: FinancialRule | None,
    primary_raw_json: dict[str, Any] | None,
    primary_compiled_schema: dict[str, Any] | None,
    relevant_conflicts: list[ConflictingClauseFinding],
    calc_steps: list[CalculationStep],
    ev_refs: list[EvidenceReference],
    exceptions: list[str],
) -> ChargeVerificationResponse:
    """Build a structured abstention response when the Decimal interpreter abstains."""
    all_missing = list(dict.fromkeys([*initial_missing, *eval_res.missing_fields]))
    reason = eval_res.abstention_reason or "Deterministic rule interpreter abstained."
    finding = (
        FindingStatus.UNSUPPORTED_SCENARIO
        if ("cannot be negative" in reason.lower() or "non-negative" in reason.lower())
        else FindingStatus.INSUFFICIENT_EVIDENCE
    )
    tmpl = build_clarification_template(
        req=req,
        version=matched_summary,
        finding_status=finding,
        expected_compared=None,
        reported=req.reported_amount_inr,
        diff=None,
        evidence_refs=ev_refs,
        missing_info=all_missing,
        reason=reason,
    )
    return ChargeVerificationResponse(
        **base_response_kwargs(ver_id, req),
        finding_status=finding,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.ABSTAIN,
        evidence_quality=EvidenceQuality.PARTIAL if ev_refs else EvidenceQuality.UNVERIFIED,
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
        expected_base_charge_inr=eval_res.base_amount_inr,
        calculation_steps=calc_steps,
        evidence_references=ev_refs,
        relevant_exceptions=exceptions,
        missing_information=all_missing,
        abstention_or_status_reason=reason,
        regulatory_findings=run_regulatory_assessment(req, vm_result, as_of, report, None),
        consumer_clarification_template=tmpl,
    )


def build_missing_reported_response(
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
    expected_compared: Decimal | None,
    calc_steps: list[CalculationStep],
    ev_refs: list[EvidenceReference],
    exceptions: list[str],
) -> ChargeVerificationResponse:
    """Build an insufficient-evidence response when expected charge is computed without reported_amount_inr."""
    missing_info = ["reported_amount_inr"]
    reason = (
        f"Expected contractual amount computed as INR {expected_compared}, "
        "but reported_amount_inr was not provided to check for a discrepancy."
    )
    tmpl = build_clarification_template(
        req=req,
        version=matched_summary,
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        expected_compared=expected_compared,
        reported=None,
        diff=None,
        evidence_refs=ev_refs,
        missing_info=missing_info,
        reason=reason,
    )
    return ChargeVerificationResponse(
        **base_response_kwargs(ver_id, req),
        finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
        financial_impact=FinancialImpact.NONE,
        confidence=AssessmentConfidence.MEDIUM,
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
        expected_charge_compared_inr=expected_compared,
        waived_expected=eval_res.waived,
        calculation_steps=calc_steps,
        evidence_references=ev_refs,
        relevant_exceptions=exceptions,
        missing_information=missing_info,
        abstention_or_status_reason=reason,
        regulatory_findings=run_regulatory_assessment(req, vm_result, as_of, report, expected_compared),
        consumer_clarification_template=tmpl,
    )
