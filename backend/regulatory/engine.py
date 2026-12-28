"""Deterministic evidence-based RBI regulatory assessment engine.

Strict compliance principles:
- Uses ONLY curated rules from backend.regulatory.rbi_registry (never invents rules).
- Missing clauses or missing scenario evidence MUST yield `insufficient_evidence` or
  `not_applicable` — NEVER automatic violations.
- Separates `status` (`consistent`, `potential_inconsistency`, `not_applicable`,
  `insufficient_evidence`), `severity`, and `certainty`.
- Uses qualified consumer-friendly language; never alleges definitive legal violations.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.regulatory.rbi_registry import RBI_REGULATORY_RULES, REGISTRY_VERSION
from backend.schemas.charge_verification import (
    RbiRegulatoryRule,
    RegulatoryAssessmentRequest,
    RegulatoryAssessmentResponse,
    RegulatoryCertainty,
    RegulatoryFinding,
    RegulatoryFindingStatus,
    RegulatorySeverity,
)
from backend.schemas.common import VerificationStatus, utc_now
from backend.schemas.rules import RuleType
from backend.schemas.verification import CompilationReport

ZERO = Decimal("0")


def _mk_finding(
    rule: RbiRegulatoryRule,
    *,
    status: RegulatoryFindingStatus,
    severity: RegulatorySeverity,
    certainty: RegulatoryCertainty,
    rationale: str,
    evidence_checked: list[str] | None = None,
    missing_evidence: list[str] | None = None,
) -> RegulatoryFinding:
    return RegulatoryFinding(
        rbi_rule_id=rule.rbi_rule_id,
        title=rule.title,
        paragraph_reference=rule.paragraph_reference,
        circular_reference=rule.circular_reference,
        official_source_url=rule.official_source_url,
        effective_date=rule.effective_date,
        status=status,
        severity=severity,
        certainty=certainty,
        rationale=rationale,
        evidence_checked=evidence_checked or [],
        missing_evidence=missing_evidence or [],
        relevant_exceptions=list(rule.exceptions),
    )


def _evaluate_single_rule(
    rule: RbiRegulatoryRule,
    req: RegulatoryAssessmentRequest,
    report: CompilationReport | None,
    effective_eval_date: date | None,
) -> RegulatoryFinding:
    # 1. Product applicability check
    prod_cat = req.product_category.strip().lower()
    if prod_cat not in rule.applicable_products:
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.NOT_APPLICABLE,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=(
                f"Provision applies to {', '.join(rule.applicable_products)}, "
                f"not product category {req.product_category!r}."
            ),
            evidence_checked=[f"product_category={req.product_category}"],
        )

    # 2. Issuer category applicability check
    issuer_cat = req.issuer_category.strip().lower()
    if issuer_cat in rule.excluded_issuer_categories or (
        issuer_cat not in rule.applicable_issuer_categories
    ):
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.NOT_APPLICABLE,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=(
                f"RBI Master Direction credit card provision does not apply to issuer category "
                f"{req.issuer_category!r}."
            ),
            evidence_checked=[f"issuer_category={req.issuer_category}"],
        )

    # 3. Effective date check
    if effective_eval_date is not None and effective_eval_date < rule.effective_date:
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.NOT_APPLICABLE,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=(
                f"Assessment date {effective_eval_date.isoformat()} predates this RBI provision's "
                f"effective date ({rule.effective_date.isoformat()})."
            ),
            evidence_checked=[f"assessment_date={effective_eval_date.isoformat()}"],
        )

    # 4. Charge-type relevance check (when caller scopes to a specific charge type)
    if req.charge_type is not None and req.charge_type not in rule.applicable_charge_types:
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.NOT_APPLICABLE,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=(
                f"Provision is not directly triggered by charge type {req.charge_type.value!r}."
            ),
            evidence_checked=[f"charge_type={req.charge_type.value}"],
        )

    rid = rule.rbi_rule_id

    # --- Para 6(a)(vi) & 6(b): KFS/MITC disclosure & unactivated card closure ---
    if rid == "rbi_md_2022_para_6a_kfs_mitc":
        checked: list[str] = []
        missing: list[str] = []
        if req.prior_kfs_or_mitc_disclosed is not None:
            checked.append(f"prior_kfs_or_mitc_disclosed={req.prior_kfs_or_mitc_disclosed}")
        else:
            missing.append("prior_kfs_or_mitc_disclosed")
        if req.card_activated_by_customer is not None:
            checked.append(f"card_activated_by_customer={req.card_activated_by_customer}")
        else:
            missing.append("card_activated_by_customer")

        if req.prior_kfs_or_mitc_disclosed is False:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    "Reported absence of prior Key Fact Statement (KFS) / MITC fee disclosure "
                    "appears potentially inconsistent with RBI Para 6(a)(vi). Request written "
                    "confirmation of the KFS/MITC provided at application."
                ),
                evidence_checked=checked,
                missing_evidence=missing,
            )
        if (
            req.card_activated_by_customer is False
            and req.days_since_card_issuance is not None
            and req.days_since_card_issuance > 30
            and (req.reported_charge_inr is None or req.reported_charge_inr > ZERO)
        ):
            checked.append(f"days_since_card_issuance={req.days_since_card_issuance}")
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    f"Card appears unactivated after {req.days_since_card_issuance} days (>30 days) "
                    "yet a fee was reported; under RBI Para 6(b), unactivated cards without OTP consent "
                    "should be closed within 7 working days at no cost."
                ),
                evidence_checked=checked,
            )
        if not checked:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale=(
                    "KFS/MITC disclosure status and card activation evidence were not provided; "
                    "cannot evaluate Para 6(a)(vi) & 6(b)."
                ),
                missing_evidence=["prior_kfs_or_mitc_disclosed", "card_activated_by_customer"],
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.MEDIUM if missing else RegulatoryCertainty.HIGH,
            rationale="Provided KFS/MITC and card activation details appear consistent with RBI Para 6(a)(vi) & 6(b).",
            evidence_checked=checked,
            missing_evidence=missing,
        )

    # --- Para 8(a): Closure within 7 working days ---
    if rid == "rbi_md_2022_para_8a_closure":
        if req.closure_request_days_elapsed is None or req.dues_cleared_for_closure is None:
            miss = []
            if req.closure_request_days_elapsed is None:
                miss.append("closure_request_days_elapsed")
            if req.dues_cleared_for_closure is None:
                miss.append("dues_cleared_for_closure")
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="Card closure request timeline and dues-cleared status were not supplied.",
                missing_evidence=miss,
            )
        checked = [
            f"closure_request_days_elapsed={req.closure_request_days_elapsed}",
            f"dues_cleared_for_closure={req.dues_cleared_for_closure}",
        ]
        if not req.dues_cleared_for_closure:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.NOT_APPLICABLE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    "The 7-working-day closure penalty provision is subject to clearance of all "
                    "outstanding dues; dues are reported as not yet cleared."
                ),
                evidence_checked=checked,
            )
        if req.closure_request_days_elapsed > 7:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    f"Closure delay of {req.closure_request_days_elapsed} days after clearing dues "
                    "may exceed the 7-working-day limit under Para 8(a) (which provides ₹500/calendar day "
                    "compensation; confirm exact working-day count excluding bank holidays)."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale="Closure turnaround is within the 7-working-day guideline under Para 8(a).",
            evidence_checked=checked,
        )

    # --- Para 9(b)(ii): No capitalization of unpaid taxes/charges ---
    if rid == "rbi_md_2022_para_9b_ii_no_capitalization":
        if req.interest_charged_on_unpaid_taxes_or_penalties is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale=(
                    "Statement-level interest base breakdown (whether interest was charged on unpaid "
                    "taxes/penalties) was not provided; cannot assess Para 9(b)(ii)."
                ),
                missing_evidence=["interest_charged_on_unpaid_taxes_or_penalties"],
            )
        checked = [
            f"interest_charged_on_unpaid_taxes_or_penalties={req.interest_charged_on_unpaid_taxes_or_penalties}"
        ]
        if req.interest_charged_on_unpaid_taxes_or_penalties:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    "Charging or compounding interest on unpaid taxes, levies, or penal charges "
                    "appears potentially inconsistent with RBI Para 9(b)(ii); request an itemized "
                    "daily interest calculation from the issuer."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale="No capitalization of unpaid taxes or charges reported under Para 9(b)(ii).",
            evidence_checked=checked,
        )

    # --- Para 9(b)(iii): MAD disclosure & interest-free period explanation ---
    if rid == "rbi_md_2022_para_9b_iii_mad_warning":
        if report is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale=(
                    "No verified contract report was attached to inspect Minimum Amount Due "
                    "and interest-free period disclosures."
                ),
                missing_evidence=["verified_compilation_report"],
            )
        verified_types = {
            vr.rule.rule_type
            for vr in report.rules
            if vr.rule is not None
            and vr.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        }
        has_mad = RuleType.MINIMUM_AMOUNT_DUE in verified_types
        has_int = RuleType.INTEREST_RATE in verified_types
        checked = [
            f"report_id={report.report_id}",
            f"has_verified_mad_clause={has_mad}",
            f"has_verified_interest_clause={has_int}",
        ]
        if has_mad and has_int:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.CONSISTENT,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    "Verified contract includes both Minimum Amount Due and interest rate clauses; "
                    "verify that monthly statements also carry the prescribed MAD compounding legend."
                ),
                evidence_checked=checked,
                missing_evidence=["monthly_statement_mad_warning_text"],
            )
        missing_clauses = []
        if not has_mad:
            missing_clauses.append("verified_minimum_amount_due_clause")
        if not has_int:
            missing_clauses.append("verified_interest_rate_clause")
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.ABSTAIN,
            rationale=(
                "Attached contract report does not contain all verified MAD/interest clauses needed "
                "to assess Para 9(b)(iii) disclosure completeness (absence in extracted excerpt is "
                "not automatically a regulatory violation)."
            ),
            evidence_checked=checked,
            missing_evidence=missing_clauses,
        )

    # --- Para 9(b)(v): 3-day past-due cushion before late fee / CIC reporting ---
    if rid == "rbi_md_2022_para_9b_v_grace_3days":
        ref_date = req.payment_credit_date or req.fee_assessment_date
        if req.payment_due_date is None or ref_date is None or req.reported_charge_inr is None:
            miss = []
            if req.payment_due_date is None:
                miss.append("payment_due_date")
            if ref_date is None:
                miss.append("payment_credit_date_or_fee_assessment_date")
            if req.reported_charge_inr is None:
                miss.append("reported_charge_inr")
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale=(
                    "Cannot check the 3-day past-due cushion without payment_due_date, "
                    "payment_credit_date (or fee_assessment_date), and reported_charge_inr."
                ),
                missing_evidence=miss,
            )
        days_past_due = (ref_date - req.payment_due_date).days
        checked = [
            f"payment_due_date={req.payment_due_date.isoformat()}",
            f"comparison_date={ref_date.isoformat()}",
            f"days_past_due={days_past_due}",
            f"reported_charge_inr={req.reported_charge_inr}",
        ]
        if req.reported_charge_inr > ZERO and days_past_due <= 3:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    f"A late payment fee of ₹{req.reported_charge_inr} was reported with "
                    f"{days_past_due} day(s) past due (<= 3 days). Under RBI Para 9(b)(v), late "
                    "payment charges should only be levied if the account remains past due for "
                    "more than three days; ask the issuer to confirm payment credit timestamp."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=(
                f"Timing ({days_past_due} day(s) past due, reported charge ₹{req.reported_charge_inr}) "
                "does not indicate an inconsistency with the 3-day cushion under RBI Para 9(b)(v)."
            ),
            evidence_checked=checked,
        )

    # --- Para 9(b)(vi): Late fee & interest only on adjusted outstanding balance ---
    if rid == "rbi_md_2022_para_9b_vi_adjusted_outstanding":
        if (
            req.outstanding_balance_inr is None
            or req.payment_amount_inr is None
            or req.reported_charge_inr is None
            or req.expected_charge_inr is None
        ):
            miss = []
            if req.outstanding_balance_inr is None:
                miss.append("outstanding_balance_inr")
            if req.payment_amount_inr is None:
                miss.append("payment_amount_inr")
            if req.reported_charge_inr is None:
                miss.append("reported_charge_inr")
            if req.expected_charge_inr is None:
                miss.append("expected_charge_inr")
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale=(
                    "Checking adjusted-outstanding fee compliance requires statement balance, "
                    "partial payment amount, reported charge, and deterministic expected charge."
                ),
                missing_evidence=miss,
            )
        checked = [
            f"outstanding_balance_inr={req.outstanding_balance_inr}",
            f"payment_amount_inr={req.payment_amount_inr}",
            f"reported_charge_inr={req.reported_charge_inr}",
            f"expected_charge_inr={req.expected_charge_inr}",
        ]
        if req.payment_amount_inr <= ZERO:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.NOT_APPLICABLE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.HIGH,
                rationale="No partial payment or refund adjustment was reported for this cycle.",
                evidence_checked=checked,
            )
        if (
            ZERO < req.payment_amount_inr < req.outstanding_balance_inr
            and req.reported_charge_inr > req.expected_charge_inr
        ):
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    f"Partial payment of ₹{req.payment_amount_inr} was reported against ₹{req.outstanding_balance_inr}, "
                    f"yet reported charge (₹{req.reported_charge_inr}) exceeds the expected charge on adjusted "
                    f"outstanding (₹{req.expected_charge_inr}). This may be inconsistent with RBI Para 9(b)(vi) "
                    "if the payment cleared before cutoff; request issuer confirmation."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale="Reported charge does not exceed expected charge on adjusted outstanding balance.",
            evidence_checked=checked,
        )

    # --- Para 9(d): 30-day prior notice for upward fee change ---
    if rid == "rbi_md_2022_para_9d_change_notice":
        if req.notice_days_given is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="Prior notice duration (notice_days_given) for fee revision was not provided.",
                missing_evidence=["notice_days_given"],
            )
        checked = [f"notice_days_given={req.notice_days_given}"]
        if req.notice_days_given < 30:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.MEDIUM,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    f"Reported advance notice of {req.notice_days_given} day(s) is shorter than "
                    "the one-month (30-day) prior notice specified in RBI Para 9(d) for prospective "
                    "upward fee changes (excluding statutory tax rate changes)."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=f"Advance notice of {req.notice_days_given} day(s) meets the 30-day threshold under Para 9(d).",
            evidence_checked=checked,
        )

    # --- Para 10(a): 14-day payment period between statement and due date ---
    if rid == "rbi_md_2022_para_10a_fortnight_notice":
        if req.statement_date is None or req.payment_due_date is None:
            miss = []
            if req.statement_date is None:
                miss.append("statement_date")
            if req.payment_due_date is None:
                miss.append("payment_due_date")
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="Both statement_date and payment_due_date are needed to check the 14-day window.",
                missing_evidence=miss,
            )
        window_days = (req.payment_due_date - req.statement_date).days
        checked = [
            f"statement_date={req.statement_date.isoformat()}",
            f"payment_due_date={req.payment_due_date.isoformat()}",
            f"payment_window_days={window_days}",
        ]
        if window_days < 14:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.MEDIUM,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    f"Interval between statement date and payment due date is {window_days} day(s) "
                    "(< 14 days), which appears potentially inconsistent with RBI Para 10(a) "
                    "unless caused by a customer-requested billing cycle transition."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale=f"Payment window of {window_days} day(s) meets the minimum fortnight (14 days) under Para 10(a).",
            evidence_checked=checked,
        )

    # --- Para 10(d): Billing cycle modification option ---
    if rid == "rbi_md_2022_para_10d_billing_cycle":
        if req.billing_cycle_modification_requested is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="No billing cycle modification request details were provided.",
                missing_evidence=["billing_cycle_modification_requested"],
            )
        if not req.billing_cycle_modification_requested:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.NOT_APPLICABLE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.HIGH,
                rationale="Cardholder did not request a billing cycle modification in this scenario.",
                evidence_checked=["billing_cycle_modification_requested=False"],
            )
        if req.billing_cycle_modification_honored is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="Outcome of the billing cycle modification request was not supplied.",
                evidence_checked=["billing_cycle_modification_requested=True"],
                missing_evidence=["billing_cycle_modification_honored"],
            )
        checked = [
            "billing_cycle_modification_requested=True",
            f"billing_cycle_modification_honored={req.billing_cycle_modification_honored}",
        ]
        if not req.billing_cycle_modification_honored:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.LOW,
                certainty=RegulatoryCertainty.MEDIUM,
                rationale=(
                    "Declining a first-time billing cycle modification request may be inconsistent "
                    "with RBI Para 10(d) unless the one-time option was previously used or dues were pending."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale="Billing cycle modification request was honored in line with Para 10(d).",
            evidence_checked=checked,
        )

    # --- Para 12(b): Prior CIC intimation before reporting default ---
    if rid == "rbi_md_2022_para_12b_cic_intimation":
        if req.past_due_days_reported_to_cic is None and req.prior_cic_intimation_sent is None:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
                severity=RegulatorySeverity.INFORMATIONAL,
                certainty=RegulatoryCertainty.ABSTAIN,
                rationale="No Credit Information Company (CIC) default reporting details were provided.",
                missing_evidence=["past_due_days_reported_to_cic", "prior_cic_intimation_sent"],
            )
        checked = []
        if req.past_due_days_reported_to_cic is not None:
            checked.append(f"past_due_days_reported_to_cic={req.past_due_days_reported_to_cic}")
        if req.prior_cic_intimation_sent is not None:
            checked.append(f"prior_cic_intimation_sent={req.prior_cic_intimation_sent}")
        if (
            req.past_due_days_reported_to_cic is not None
            and req.past_due_days_reported_to_cic <= 3
        ) or req.prior_cic_intimation_sent is False:
            return _mk_finding(
                rule,
                status=RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
                severity=RegulatorySeverity.HIGH,
                certainty=RegulatoryCertainty.HIGH,
                rationale=(
                    "Reporting past-due/default status to a CIC within 3 days of due date or "
                    "without prior customer intimation appears potentially inconsistent with "
                    "RBI Para 9(b)(v) and Para 12(b)."
                ),
                evidence_checked=checked,
            )
        return _mk_finding(
            rule,
            status=RegulatoryFindingStatus.CONSISTENT,
            severity=RegulatorySeverity.INFORMATIONAL,
            certainty=RegulatoryCertainty.HIGH,
            rationale="Provided CIC intimation and timing details appear consistent with Para 12(b).",
            evidence_checked=checked,
        )

    return _mk_finding(
        rule,
        status=RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE,
        severity=RegulatorySeverity.INFORMATIONAL,
        certainty=RegulatoryCertainty.ABSTAIN,
        rationale="No deterministic evaluator matched this rule.",
        missing_evidence=list(rule.required_evidence_fields),
    )


def assess_regulatory_rules(
    req: RegulatoryAssessmentRequest,
    *,
    report: CompilationReport | None = None,
    only_relevant_to_charge_type: bool = False,
) -> RegulatoryAssessmentResponse:
    """Assess scenario and/or verified contract report against curated RBI rules."""
    eval_date = (
        req.assessment_date
        or req.fee_assessment_date
        or req.payment_due_date
        or req.statement_date
    )
    rules = list(RBI_REGULATORY_RULES)
    if only_relevant_to_charge_type and req.charge_type is not None:
        rules = [r for r in rules if req.charge_type in r.applicable_charge_types]

    findings = [_evaluate_single_rule(rule, req, report, eval_date) for rule in rules]
    summary_counts = {
        "total": len(findings),
        "consistent": sum(1 for f in findings if f.status == RegulatoryFindingStatus.CONSISTENT),
        "potential_inconsistency": sum(
            1 for f in findings if f.status == RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY
        ),
        "not_applicable": sum(
            1 for f in findings if f.status == RegulatoryFindingStatus.NOT_APPLICABLE
        ),
        "insufficient_evidence": sum(
            1 for f in findings if f.status == RegulatoryFindingStatus.INSUFFICIENT_EVIDENCE
        ),
    }

    return RegulatoryAssessmentResponse(
        assessed_at=utc_now(),
        registry_version=REGISTRY_VERSION,
        assessment_date=eval_date,
        findings=findings,
        summary_counts=summary_counts,
    )
