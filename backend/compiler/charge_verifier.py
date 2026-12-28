"""Charge Verifier & Financial Simulator orchestration engine.

Coordinates:
1. Dynamic per-charge-type input validation & schema discovery
2. Strict Contract Time Machine version matching (no silent historical substitution)
3. Pure Python Decimal rule execution (zero eval/exec, zero binary floats)
4. Tax-included vs tax-excluded exact comparison
5. Curated RBI Master Direction evidence-based regulatory assessment
6. Optional on-demand Gemini 4 Carbon plain-language synthesis:
   - Default `include_carbon_synthesis=False` ("Fast Deterministic Audit"):
     completes purely deterministically with zero LLM wait.
   - Opt-in `include_carbon_synthesis=True` ("Full Carbon Synthesis"):
     invokes `gemini-4-carbon` on-demand (~12-14s measured P50 synthesis latency overhead)
     while strictly preserving all deterministic INR figures.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from backend.acquisition.cropper import build_crop_image_url, locate_evidence_region
from backend.acquisition.registry import ContractRegistry
from backend.compiler.contract_compiler import build_compiled_rule_schema
from backend.compiler.interpreter import (
    evaluate_rule,
    round_inr,
    simulate_revolving_repayment,
)
from backend.compiler.version_matcher import (
    build_version_summary,
    match_contract_version,
)
from backend.config import Settings
from backend.gemini.carbon_synthesizer import GeminiCarbonSynthesizer
from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError
from backend.regulatory.engine import assess_regulatory_rules
from backend.schemas.charge_verification import (
    AssessmentConfidence,
    CalculationStep,
    ChargeFieldDescriptor,
    ChargeType,
    ChargeTypeSchemaResponse,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionMatchRequest,
    ContractVersionSummary,
    CostHorizon,
    EvidenceQuality,
    EvidenceReference,
    FinancialImpact,
    FindingStatus,
    RegulatoryAssessmentRequest,
    RepaymentSimulationRequest,
    RepaymentSimulationResponse,
    SimulatorRequest,
    SimulatorResponse,
    VersionMatchStatus,
)
from backend.schemas.common import VerificationStatus, utc_now
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import FinancialRule, RuleType
from backend.schemas.verification import (
    CompilationReport,
    ConflictingClauseFinding,
    EvaluationRequest,
    EvaluationStatus,
    VerifiedRuleResult,
)

ZERO = Decimal("0.00")

CHARGE_TYPE_TO_RULE_TYPE: dict[ChargeType, RuleType] = {
    ChargeType.JOINING_FEE: RuleType.JOINING_FEE,
    ChargeType.RENEWAL_FEE: RuleType.RENEWAL_FEE,
    ChargeType.ANNUAL_FEE_WAIVER: RuleType.ANNUAL_FEE_WAIVER,
    ChargeType.LATE_PAYMENT_FEE: RuleType.LATE_FEE_SLAB,
    ChargeType.FOREX_DCC_FEE: RuleType.FOREIGN_TRANSACTION_FEE,
    ChargeType.CASH_ADVANCE_FEE: RuleType.CASH_ADVANCE_CHARGE,
    ChargeType.CASHBACK_CAP_EXCLUSION: RuleType.CASHBACK_LIMIT,
    ChargeType.INTEREST_REVOLVING_CHARGE: RuleType.INTEREST_RATE,
}

CHARGE_TYPE_COST_HORIZON: dict[ChargeType, CostHorizon] = {
    ChargeType.JOINING_FEE: CostHorizon.FIRST_YEAR,
    ChargeType.RENEWAL_FEE: CostHorizon.SUBSEQUENT_YEAR,
    ChargeType.ANNUAL_FEE_WAIVER: CostHorizon.ANNUAL,
    ChargeType.LATE_PAYMENT_FEE: CostHorizon.ONE_TIME,
    ChargeType.FOREX_DCC_FEE: CostHorizon.ONE_TIME,
    ChargeType.CASH_ADVANCE_FEE: CostHorizon.ONE_TIME,
    ChargeType.CASHBACK_CAP_EXCLUSION: CostHorizon.MONTHLY_RECURRING,
    ChargeType.INTEREST_REVOLVING_CHARGE: CostHorizon.MONTHLY_RECURRING,
}

CHARGE_TYPE_FINANCIAL_DIRECTION: dict[ChargeType, Literal["charge", "benefit"]] = {
    ChargeType.JOINING_FEE: "charge",
    ChargeType.RENEWAL_FEE: "charge",
    ChargeType.ANNUAL_FEE_WAIVER: "charge",
    ChargeType.LATE_PAYMENT_FEE: "charge",
    ChargeType.FOREX_DCC_FEE: "charge",
    ChargeType.CASH_ADVANCE_FEE: "charge",
    ChargeType.CASHBACK_CAP_EXCLUSION: "benefit",
    ChargeType.INTEREST_REVOLVING_CHARGE: "charge",
}


def get_charge_type_schema(charge_type: ChargeType) -> ChargeTypeSchemaResponse:
    """Return dynamic, non-identifying input field metadata for a charge_type."""
    common_reported = ChargeFieldDescriptor(
        field_name="reported_amount_inr",
        label="Reported Charge / Credited Amount (INR)",
        field_type="decimal_inr",
        required=True,
        help_text="Exact INR amount billed (or cashback credited) on your statement.",
        unit="INR",
        placeholder="1003.00",
    )
    common_tax = ChargeFieldDescriptor(
        field_name="tax_included",
        label="Reported Amount Includes GST",
        field_type="boolean",
        required=True,
        help_text="Toggle off if comparing the pre-GST base charge shown on the statement.",
    )
    common_date = ChargeFieldDescriptor(
        field_name="fee_assessment_date",
        label="Charge / Transaction Date",
        field_type="date",
        required=True,
        help_text="Date the charge was levied or transaction posted; used for historical contract version matching.",
        placeholder="2025-06-15",
    )

    schemas: dict[ChargeType, ChargeTypeSchemaResponse] = {
        ChargeType.JOINING_FEE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.JOINING_FEE,
            title="Joining Fee (First Year)",
            description="Verify one-time / first-year joining fee including applicable GST and any spend-based reversal.",
            cost_horizon=CostHorizon.FIRST_YEAR,
            mapped_rule_type=RuleType.JOINING_FEE,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="card_membership_year",
                    label="Card Membership Year",
                    field_type="integer",
                    required=False,
                    help_text="1 for first-year joining fee; >=2 should be checked as Renewal Fee.",
                    placeholder="1",
                ),
                ChargeFieldDescriptor(
                    field_name="credit_limit_inr",
                    label="Sanctioned Credit Limit (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Only needed if the card contract specifies joining fee as a percentage of credit limit.",
                    unit="INR",
                ),
                ChargeFieldDescriptor(
                    field_name="spend_within_window_inr",
                    label="Eligible Spend in Reversal Window (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Optional spend made within the contractual joining-fee reversal window.",
                    unit="INR",
                ),
                ChargeFieldDescriptor(
                    field_name="days_since_issuance",
                    label="Days Since Card Issuance",
                    field_type="integer",
                    required=False,
                    help_text="Optional days elapsed since issuance for reversal window / activation checks.",
                    unit="days",
                ),
            ],
        ),
        ChargeType.RENEWAL_FEE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.RENEWAL_FEE,
            title="Renewal Fee (Subsequent Years)",
            description="Verify annual renewal membership fee, GST, and whether your preceding-year retail spend qualified for a waiver.",
            cost_horizon=CostHorizon.SUBSEQUENT_YEAR,
            mapped_rule_type=RuleType.RENEWAL_FEE,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="annual_spend_inr",
                    label="Preceding-Year Total Spend (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Provide to automatically check verified annual fee waiver thresholds.",
                    unit="INR",
                    placeholder="165000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="excluded_spend_inr",
                    label="Excluded Spend (Rent/Wallet/Fuel/etc.) (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Spend in categories excluded from waiver eligibility.",
                    unit="INR",
                    placeholder="0.00",
                ),
                ChargeFieldDescriptor(
                    field_name="notice_days_given",
                    label="Advance Notice Days for Fee Revision",
                    field_type="integer",
                    required=False,
                    help_text="Optional: days of advance notice received if the renewal fee increased (RBI Para 9(d) check).",
                    unit="days",
                ),
            ],
        ),
        ChargeType.ANNUAL_FEE_WAIVER: ChargeTypeSchemaResponse(
            charge_type=ChargeType.ANNUAL_FEE_WAIVER,
            title="Annual Fee Waiver Eligibility",
            description="Verify whether annual eligible spend met the contractual waiver threshold and whether a billed fee should have been waived.",
            cost_horizon=CostHorizon.ANNUAL,
            mapped_rule_type=RuleType.ANNUAL_FEE_WAIVER,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="annual_spend_inr",
                    label="Preceding-Year Spend (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Total card spend in the qualifying membership year.",
                    unit="INR",
                    placeholder="160000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="excluded_spend_inr",
                    label="Excluded Category Spend (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Portion of spend in excluded categories (e.g., rent, wallet load, fuel).",
                    unit="INR",
                    placeholder="0.00",
                ),
                ChargeFieldDescriptor(
                    field_name="transaction_category",
                    label="Primary Spend Category (Optional)",
                    field_type="string",
                    required=False,
                    help_text="Check if a specific spend category is excluded from waiver calculation.",
                    placeholder="retail",
                ),
            ],
        ),
        ChargeType.LATE_PAYMENT_FEE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.LATE_PAYMENT_FEE,
            title="Late Payment Fee",
            description="Verify late payment fee slab boundaries, RBI 3-day past-due cushion, partial payments on adjusted outstanding, and GST.",
            cost_horizon=CostHorizon.ONE_TIME,
            mapped_rule_type=RuleType.LATE_FEE_SLAB,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="outstanding_balance_inr",
                    label="Statement Total Amount Due (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Statement balance used to determine the applicable late payment slab.",
                    unit="INR",
                    placeholder="8000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="statement_date",
                    label="Statement Date",
                    field_type="date",
                    required=False,
                    help_text="Billing statement date (used for RBI Para 10(a) 14-day payment window check).",
                    placeholder="2025-05-20",
                ),
                ChargeFieldDescriptor(
                    field_name="payment_due_date",
                    label="Payment Due Date",
                    field_type="date",
                    required=False,
                    help_text="Due date shown on statement (used for contractual grace days & RBI Para 9(b)(v) 3-day check).",
                    placeholder="2025-06-09",
                ),
                ChargeFieldDescriptor(
                    field_name="payment_amount_inr",
                    label="Payment Credited Amount (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Any partial or full payment credited; checks MAD and adjusted outstanding (RBI Para 9(b)(vi)).",
                    unit="INR",
                    placeholder="2000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="payment_credit_date",
                    label="Payment Credit Date",
                    field_type="date",
                    required=False,
                    help_text="Date payment credited to the card account.",
                    placeholder="2025-06-14",
                ),
                ChargeFieldDescriptor(
                    field_name="minimum_amount_due_inr",
                    label="Minimum Amount Due (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Statement MAD (auto-computed if verified MAD rule exists in the contract).",
                    unit="INR",
                ),
                ChargeFieldDescriptor(
                    field_name="missed_payment_cycles",
                    label="Consecutive Missed Cycles",
                    field_type="integer",
                    required=False,
                    help_text="Leave 1 for single cycle; >1 requires per-cycle balances in cycle_balances_inr.",
                    placeholder="1",
                ),
            ],
        ),
        ChargeType.FOREX_DCC_FEE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.FOREX_DCC_FEE,
            title="Foreign Currency / DCC Markup Fee",
            description="Verify international foreign currency markup or Dynamic Currency Conversion (DCC) fee plus GST.",
            cost_horizon=CostHorizon.ONE_TIME,
            mapped_rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="transaction_amount_inr",
                    label="Foreign / Cross-Border Transaction Amount (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="INR billed value of the international transaction before markup fee.",
                    unit="INR",
                    placeholder="25000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="is_dcc_transaction",
                    label="Dynamic Currency Conversion (DCC) in INR",
                    field_type="boolean",
                    required=False,
                    help_text="Enable if an overseas merchant billed the transaction in INR via DCC.",
                ),
            ],
        ),
        ChargeType.CASH_ADVANCE_FEE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.CASH_ADVANCE_FEE,
            title="Cash Advance / ATM Withdrawal Fee",
            description="Verify ATM cash withdrawal percentage fee, contractual minimum/maximum floor/cap, and GST.",
            cost_horizon=CostHorizon.ONE_TIME,
            mapped_rule_type=RuleType.CASH_ADVANCE_CHARGE,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="transaction_amount_inr",
                    label="Cash Withdrawal Amount (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Principal amount withdrawn at ATM.",
                    unit="INR",
                    placeholder="10000.00",
                ),
            ],
        ),
        ChargeType.CASHBACK_CAP_EXCLUSION: ChargeTypeSchemaResponse(
            charge_type=ChargeType.CASHBACK_CAP_EXCLUSION,
            financial_direction="benefit",
            title="Cashback Cap & Category Exclusion",
            description="Verify expected cashback credit against verified rate, monthly/cycle cap, prior-period cashback, and excluded categories.",
            cost_horizon=CostHorizon.MONTHLY_RECURRING,
            mapped_rule_type=RuleType.CASHBACK_LIMIT,
            fields=[
                ChargeFieldDescriptor(
                    field_name="reported_amount_inr",
                    label="Actual Cashback Credited (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Cashback amount actually credited on your statement for this spend.",
                    unit="INR",
                    placeholder="500.00",
                ),
                common_date,
                ChargeFieldDescriptor(
                    field_name="transaction_amount_inr",
                    label="Spend Amount (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Transaction or category spend amount being verified.",
                    unit="INR",
                    placeholder="20000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="transaction_category",
                    label="Merchant / Spend Category",
                    field_type="string",
                    required=False,
                    help_text="e.g., online, general, rent, wallet, fuel, government (checks exclusions).",
                    placeholder="online",
                ),
                ChargeFieldDescriptor(
                    field_name="prior_period_cashback_inr",
                    label="Cashback Already Earned Earlier in Cycle (INR)",
                    field_type="decimal_inr",
                    required=False,
                    help_text="Optional cashback already credited earlier in the same billing period.",
                    unit="INR",
                    placeholder="0.00",
                ),
            ],
        ),
        ChargeType.INTEREST_REVOLVING_CHARGE: ChargeTypeSchemaResponse(
            charge_type=ChargeType.INTEREST_REVOLVING_CHARGE,
            title="Revolving Finance / Interest Charge",
            description="Verify daily reducing balance finance charges, GST, interest-free grace eligibility, and RBI Para 9(b)(ii) non-capitalization.",
            cost_horizon=CostHorizon.MONTHLY_RECURRING,
            mapped_rule_type=RuleType.INTEREST_RATE,
            fields=[
                common_reported,
                common_tax,
                common_date,
                ChargeFieldDescriptor(
                    field_name="outstanding_balance_inr",
                    label="Revolved Principal Balance (INR)",
                    field_type="decimal_inr",
                    required=True,
                    help_text="Unpaid principal balance subject to finance charges.",
                    unit="INR",
                    placeholder="20000.00",
                ),
                ChargeFieldDescriptor(
                    field_name="revolving_days",
                    label="Days Balance Revolved",
                    field_type="integer",
                    required=True,
                    help_text="Exact number of calendar days finance charge accrued.",
                    unit="days",
                    placeholder="30",
                ),
                ChargeFieldDescriptor(
                    field_name="previous_cycle_paid_in_full",
                    label="Previous Statement Paid in Full",
                    field_type="boolean",
                    required=False,
                    help_text="True if prior cycle balance was paid in full on time (checks interest-free grace period).",
                ),
                ChargeFieldDescriptor(
                    field_name="interest_charged_on_unpaid_taxes_or_penalties",
                    label="Interest Levied on Unpaid GST/Penalties?",
                    field_type="boolean",
                    required=False,
                    help_text="Optional: indicate if statement shows interest compounded on unpaid tax/fees (RBI Para 9(b)(ii)).",
                ),
            ],
        ),
    }
    return schemas[charge_type]


def list_charge_type_schemas() -> list[ChargeTypeSchemaResponse]:
    return [get_charge_type_schema(ct) for ct in ChargeType]


def _classify_financial_impact(diff_inr: Decimal | None) -> FinancialImpact:
    if diff_inr is None:
        return FinancialImpact.NONE
    abs_diff = abs(diff_inr)
    if abs_diff == ZERO:
        return FinancialImpact.NONE
    if abs_diff <= Decimal("250.00"):
        return FinancialImpact.LOW
    if abs_diff <= Decimal("1500.00"):
        return FinancialImpact.MEDIUM
    return FinancialImpact.HIGH


def _build_evidence_refs(
    report: CompilationReport,
    rule_ids: list[str],
    doc: DocumentRecord | None,
) -> list[EvidenceReference]:
    from pathlib import Path

    pdf_bytes: bytes | None = None
    if doc is not None:
        try:
            fp = Path(doc.file_path)
            if fp.is_file():
                pdf_bytes = fp.read_bytes()
        except OSError:
            pdf_bytes = None

    refs: list[EvidenceReference] = []
    seen: set[tuple[str, str]] = set()
    id_set = set(rule_ids)
    for vr in report.rules:
        if vr.rule is None or vr.rule.rule_id not in id_set:
            continue
        for c in vr.rule.citations:
            key = (c.evidence_id, vr.rule.rule_id)
            if key in seen:
                continue
            seen.add(key)
            q_bbox = vr.quote_bbox
            c_url = vr.crop_image_url
            m_strat = vr.match_strategy
            is_approx = vr.is_approximate_match
            if (q_bbox is None or c_url is None) and pdf_bytes is not None and doc is not None:
                try:
                    loc = locate_evidence_region(
                        pdf_bytes, c.page_number, quote=c.source_quote
                    )
                    if loc.found and loc.bbox is not None:
                        q_bbox = loc.bbox
                        m_strat = loc.match_strategy
                        is_approx = loc.is_approximate_match
                        c_url = build_crop_image_url(
                            doc.document_id,
                            c.page_number,
                            bbox=loc.bbox,
                            approximate=loc.is_approximate_match,
                        )
                except Exception:
                    pass
            refs.append(
                EvidenceReference(
                    evidence_id=c.evidence_id,
                    document_id=c.document_id,
                    document_sha256=c.document_sha256,
                    page_number=c.page_number,
                    source_quote=c.source_quote,
                    document_title=doc.title if doc else None,
                    source_url=doc.source_url if doc else None,
                    rule_id=vr.rule.rule_id,
                    table_ref=c.table_ref,
                    quote_bbox=q_bbox,
                    crop_image_url=c_url,
                    match_strategy=m_strat,
                    is_approximate_match=is_approx,
                )
            )
    return refs


def _find_verified_result_by_id(
    report: CompilationReport, rule_id: str | None
) -> VerifiedRuleResult | None:
    if not rule_id:
        return None
    for vr in report.rules:
        if vr.rule is not None and vr.rule.rule_id == rule_id:
            return vr
    return None


def _relevant_conflicts_for_rule_type(
    report: CompilationReport,
    rule_type: RuleType,
    transaction_category: str | None = None,
) -> tuple[list[ConflictingClauseFinding], list[ConflictingClauseFinding]]:
    """Return (blocking_conflicts_for_rule_type, all_relevant_conflicts).

    Only findings with `is_blocking=True` and `conflict_severity == 'blocking_rule_conflict'`
    force hard abstention; `document_metadata_warning` findings attach as non-blocking warnings.
    """
    same_type = [c for c in report.conflicting_clauses if c.rule_type == rule_type.value]
    blocking_candidates = [
        c
        for c in same_type
        if c.is_blocking and c.conflict_severity == "blocking_rule_conflict"
    ]
    if rule_type == RuleType.CASHBACK_LIMIT and transaction_category and blocking_candidates:
        req_cat = transaction_category.strip().lower()
        blocking = [
            c
            for c in blocking_candidates
            if req_cat in c.value_a.lower()
            or req_cat in c.value_b.lower()
            or req_cat in c.summary.lower()
        ]
    else:
        blocking = blocking_candidates
    doc_level = [
        c
        for c in report.conflicting_clauses
        if c.rule_type == RuleType.DOCUMENT_APPLICABILITY.value
        or c.conflict_severity == "document_metadata_warning"
    ]
    seen_ids: set[tuple[str, str, str]] = set()
    all_rel: list[ConflictingClauseFinding] = []
    for item in [*same_type, *doc_level]:
        key = (item.rule_a_id, item.rule_b_id, item.conflict_dimension)
        if key not in seen_ids:
            seen_ids.add(key)
            all_rel.append(item)
    return blocking, all_rel


def _find_rule_by_id(report: CompilationReport, rule_id: str | None) -> FinancialRule | None:
    if not rule_id:
        return None
    for vr in report.rules:
        if vr.rule is not None and vr.rule.rule_id == rule_id:
            return vr.rule
    return None


def _build_clarification_template(
    *,
    req: ChargeVerificationRequest,
    version: ContractVersionSummary | None,
    finding_status: FindingStatus,
    expected_compared: Decimal | None,
    reported: Decimal | None,
    diff: Decimal | None,
    evidence_refs: list[EvidenceReference],
    missing_info: list[str],
    reason: str,
) -> str:
    issuer = version.issuer if version else (req.issuer or "Card Issuer")
    product = version.product_name if version else (req.product_name or req.product_id)
    variant_txt = f" ({version.variant})" if version and version.variant else ""
    date_txt = (
        req.fee_assessment_date.isoformat()
        if req.fee_assessment_date
        else (req.statement_date.isoformat() if req.statement_date else "the relevant statement cycle")
    )
    tax_txt = "inclusive of GST" if req.tax_included else "excluding GST"
    is_benefit = CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type] == "benefit"

    cite_lines: list[str] = []
    for ref in evidence_refs[:3]:
        cite_lines.append(
            f'- Document "{ref.document_title or ref.document_id}" (Page {ref.page_number}): "{ref.source_quote}"'
        )
    cite_block = "\n".join(cite_lines) if cite_lines else "- No verified contractual excerpt was available to cite."

    if finding_status == FindingStatus.POTENTIAL_DISCREPANCY:
        if is_benefit:
            return (
                f"Subject: Request for Clarification on Cashback / Reward Benefit "
                f"({product}{variant_txt})\n\n"
                f"Dear {issuer} Customer Support,\n\n"
                f"I am writing to politely request an itemized clarification regarding the cashback / "
                f"reward benefit credited for the statement cycle around {date_txt} on my {product}{variant_txt} "
                f"(please refer to my registered account records; full card number omitted for security).\n\n"
                f"Based on the applicable published terms effective "
                f"{version.effective_from.isoformat() if version and version.effective_from else 'as published'}:\n"
                f"- Reported cashback credited: INR {reported}\n"
                f"- Expected contractual cashback / benefit: INR {expected_compared}\n"
                f"- Observed benefit difference: INR {diff}\n\n"
                f"Relevant contractual reference(s):\n{cite_block}\n\n"
                f"Could you please share the cashback/points calculation breakdown (including merchant MCC, "
                f"monthly cap utilization, or category exclusion rules) and arrange a benefit credit adjustment "
                f"if additional cashback is eligible under the applicable terms?\n\n"
                f"Thank you for your assistance.\n"
                f"Regards,\n[Cardholder Name — Do not include full card number, CVV, or PIN]"
            )
        return (
            f"Subject: Request for Clarification on {req.charge_type.value.replace('_', ' ').title()} "
            f"({product}{variant_txt})\n\n"
            f"Dear {issuer} Customer Support,\n\n"
            f"I am writing to politely request an itemized clarification regarding a "
            f"{req.charge_type.value.replace('_', ' ')} billed on {date_txt} for my {product}{variant_txt} "
            f"(please refer to my registered account records; full card number omitted for security).\n\n"
            f"Based on the applicable published schedule effective "
            f"{version.effective_from.isoformat() if version and version.effective_from else 'as published'}:\n"
            f"- Reported amount ({tax_txt}): INR {reported}\n"
            f"- Expected contractual amount ({tax_txt}): INR {expected_compared}\n"
            f"- Observed difference: INR {diff}\n\n"
            f"Relevant contractual reference(s):\n{cite_block}\n\n"
            f"Could you please share the calculation breakdown (including any applicable slab, waiver "
            f"exclusion, payment credit timestamp, or revision notice) and arrange a reversal/adjustment "
            f"if the charge was levied in excess of the applicable schedule?\n\n"
            f"Thank you for your assistance.\n"
            f"Regards,\n[Cardholder Name — Do not include full card number, CVV, or PIN]"
        )

    if finding_status == FindingStatus.CONSISTENT:
        if is_benefit:
            return (
                f"Subject: Record of Verification — Cashback / Reward Benefit ({product}{variant_txt})\n\n"
                f"The reported cashback credit of INR {reported} on {date_txt} is consistent with "
                f"the expected contractual cashback / benefit of INR {expected_compared} under the matched terms.\n"
                f"Reference(s):\n{cite_block}"
            )
        return (
            f"Subject: Record of Verification — {req.charge_type.value.replace('_', ' ').title()} ({product}{variant_txt})\n\n"
            f"The reported amount of INR {reported} ({tax_txt}) on {date_txt} is consistent with "
            f"the expected contractual amount of INR {expected_compared} under the matched schedule.\n"
            f"Reference(s):\n{cite_block}"
        )

    missing_txt = ", ".join(missing_info) if missing_info else "additional contract/statement details"
    if is_benefit:
        return (
            f"Subject: Request for Cashback / Reward Benefit Breakdown ({product}{variant_txt})\n\n"
            f"Dear {issuer} Customer Support,\n\n"
            f"I would appreciate your assistance clarifying the cashback / reward benefit "
            f"applicable on {date_txt} for {product}{variant_txt}. "
            f"At present, the following details could not be confirmed from available documents: {missing_txt} "
            f"({reason}).\n\n"
            f"Could you please share the governing cashback terms effective on {date_txt} "
            f"and the itemized benefit calculation?\n\n"
            f"Regards,\n[Cardholder Name — Do not include full card number, CVV, or PIN]"
        )
    return (
        f"Subject: Request for Schedule & Charge Breakdown — {req.charge_type.value.replace('_', ' ').title()} ({product}{variant_txt})\n\n"
        f"Dear {issuer} Customer Support,\n\n"
        f"I would appreciate your assistance clarifying the {req.charge_type.value.replace('_', ' ')} "
        f"applicable on {date_txt} for {product}{variant_txt}. "
        f"At present, the following details could not be confirmed from available documents: {missing_txt} "
        f"({reason}).\n\n"
        f"Could you please share the governing Schedule of Charges / MITC version effective on {date_txt} "
        f"and the itemized charge calculation?\n\n"
        f"Regards,\n[Cardholder Name — Do not include full card number, CVV, or PIN]"
    )


def _resolve_assessment_date(req: ChargeVerificationRequest) -> date | None:
    return (
        req.fee_assessment_date
        or req.payment_credit_date
        or req.payment_due_date
        or req.statement_date
    )


def _build_interpreter_context(
    req: ChargeVerificationRequest,
) -> tuple[dict[str, str | int | bool | None], list[str]]:
    """Map ChargeVerificationRequest fields into exact Decimal interpreter context."""
    ctx: dict[str, str | int | bool | None] = {}
    missing: list[str] = []
    if req.variant:
        ctx["variant"] = req.variant

    if req.charge_type == ChargeType.JOINING_FEE:
        if req.credit_limit_inr is not None:
            ctx["credit_limit_inr"] = str(req.credit_limit_inr)
        if req.spend_within_window_inr is not None:
            ctx["spend_within_window_inr"] = str(req.spend_within_window_inr)
        if req.days_since_issuance is not None:
            ctx["days_since_issuance"] = req.days_since_issuance

    elif req.charge_type == ChargeType.RENEWAL_FEE:
        if req.annual_spend_inr is not None:
            ctx["annual_spend_inr"] = str(req.annual_spend_inr)
        if req.excluded_spend_inr is not None:
            ctx["excluded_spend_inr"] = str(req.excluded_spend_inr)
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category

    elif req.charge_type == ChargeType.ANNUAL_FEE_WAIVER:
        if req.annual_spend_inr is not None:
            ctx["annual_spend_inr"] = str(req.annual_spend_inr)
        else:
            missing.append("annual_spend_inr")
        if req.excluded_spend_inr is not None:
            ctx["excluded_spend_inr"] = str(req.excluded_spend_inr)
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category

    elif req.charge_type == ChargeType.LATE_PAYMENT_FEE:
        if req.outstanding_balance_inr is not None:
            ctx["statement_balance_inr"] = str(req.outstanding_balance_inr)
        else:
            missing.append("outstanding_balance_inr")
        if req.payment_amount_inr is not None:
            ctx["payment_amount_inr"] = str(req.payment_amount_inr)
        if req.minimum_amount_due_inr is not None:
            ctx["minimum_amount_due_inr"] = str(req.minimum_amount_due_inr)
        if req.missed_payment_cycles is not None:
            ctx["missed_payment_cycles"] = req.missed_payment_cycles
        if req.cycle_balances_inr is not None:
            ctx["cycle_balances_inr"] = ",".join(str(x) for x in req.cycle_balances_inr)
        # Derive exact overdue_days when due date and payment credit / fee date exist
        if req.payment_due_date is not None:
            comp_date = req.payment_credit_date or req.fee_assessment_date
            if comp_date is not None:
                overdue = max(0, (comp_date - req.payment_due_date).days)
                ctx["overdue_days"] = overdue

    elif req.charge_type == ChargeType.FOREX_DCC_FEE:
        if req.transaction_amount_inr is not None:
            ctx["foreign_tx_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")
        ctx["is_dcc_transaction"] = req.is_dcc_transaction

    elif req.charge_type == ChargeType.CASH_ADVANCE_FEE:
        if req.transaction_amount_inr is not None:
            ctx["cash_withdrawal_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")

    elif req.charge_type == ChargeType.CASHBACK_CAP_EXCLUSION:
        if req.transaction_amount_inr is not None:
            ctx["cashback_spend_inr"] = str(req.transaction_amount_inr)
        else:
            missing.append("transaction_amount_inr")
        if req.transaction_category is not None:
            ctx["transaction_category"] = req.transaction_category
        if req.prior_period_cashback_inr is not None:
            ctx["prior_period_cashback_inr"] = str(req.prior_period_cashback_inr)

    elif req.charge_type == ChargeType.INTEREST_REVOLVING_CHARGE:
        if req.outstanding_balance_inr is not None:
            ctx["revolved_balance_inr"] = str(req.outstanding_balance_inr)
        else:
            missing.append("outstanding_balance_inr")
        if req.revolving_days is not None:
            ctx["days"] = req.revolving_days
        else:
            missing.append("revolving_days")
        if req.previous_cycle_paid_in_full is not None:
            ctx["previous_cycle_paid_in_full"] = req.previous_cycle_paid_in_full

    return ctx, missing


def verify_charge(
    registry: ContractRegistry,
    req: ChargeVerificationRequest,
    *,
    settings: Settings | None = None,
    carbon_synthesizer: GeminiCarbonSynthesizer | None = None,
) -> ChargeVerificationResponse:
    """Execute full deterministic charge verification with optional Carbon synthesis."""
    ver_id = f"ver_{uuid.uuid4().hex[:12]}"
    cost_horizon = CHARGE_TYPE_COST_HORIZON[req.charge_type]
    financial_direction = CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type]
    rule_type = CHARGE_TYPE_TO_RULE_TYPE[req.charge_type]
    as_of = _resolve_assessment_date(req)

    # Check membership year mismatch (not_applicable: joining fee queried for year >= 2)
    if (
        req.charge_type == ChargeType.JOINING_FEE
        and req.card_membership_year is not None
        and req.card_membership_year >= 2
    ):
        reason = (
            f"Joining fee is a first-year charge and is not applicable to membership year "
            f"{req.card_membership_year}; evaluate under renewal_fee instead."
        )
        tmpl = _build_clarification_template(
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
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=FindingStatus.NOT_APPLICABLE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.HIGH,
            evidence_quality=EvidenceQuality.MISSING,
            version_match_status=VersionMatchStatus.MATCHED,
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            abstention_or_status_reason=reason,
            consumer_clarification_template=tmpl,
        )

    # Reject negative reported_amount_inr cleanly as unsupported_scenario
    if req.reported_amount_inr is not None and req.reported_amount_inr < ZERO:
        reason = (
            f"Reported amount ({req.reported_amount_inr} INR) is negative; negative charges "
            "(credits/reversals) are not supported for fee overcharge verification."
        )
        return ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=FindingStatus.UNSUPPORTED_SCENARIO,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.MISSING,
            version_match_status=VersionMatchStatus.ABSTAIN_MISSING_DATE
            if as_of is None
            else VersionMatchStatus.MATCHED,
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            abstention_or_status_reason=reason,
            consumer_clarification_template=reason,
        )

    # Step 1: Match governing contract version via Contract Time Machine
    pinned_report: CompilationReport | None = None
    pinned_doc: DocumentRecord | None = None
    if req.report_id:
        pinned_report = registry.get_report(req.report_id)
        if pinned_report is not None:
            pinned_doc = registry.get_document(pinned_report.document_id)

    match_req = ContractVersionMatchRequest(
        product_id=req.product_id if not pinned_doc else None,
        document_id=pinned_doc.document_id if pinned_doc else req.document_id,
        issuer=req.issuer,
        product_name=req.product_name,
        variant=req.variant,
        as_of_date=as_of,
        rule_type=rule_type,
    )
    vm_result = match_contract_version(registry, match_req)

    # Helper to attach regulatory findings even when contract version abstains
    def _run_reg(
        report_obj: CompilationReport | None,
        expected_compared_val: Decimal | None,
    ) -> list:
        if not req.include_regulatory_assessment:
            return []
        reg_req = RegulatoryAssessmentRequest(
            product_id=vm_result.product_id or req.product_id,
            document_id=vm_result.matched_version.document_id if vm_result.matched_version else None,
            report_id=report_obj.report_id if report_obj else None,
            charge_type=req.charge_type,
            assessment_date=as_of,
            statement_date=req.statement_date,
            payment_due_date=req.payment_due_date,
            payment_credit_date=req.payment_credit_date,
            fee_assessment_date=req.fee_assessment_date,
            outstanding_balance_inr=req.outstanding_balance_inr,
            payment_amount_inr=req.payment_amount_inr,
            minimum_amount_due_inr=req.minimum_amount_due_inr,
            reported_charge_inr=req.reported_amount_inr,
            expected_charge_inr=expected_compared_val,
            notice_days_given=req.notice_days_given,
            days_since_card_issuance=req.days_since_issuance,
            interest_charged_on_unpaid_taxes_or_penalties=req.interest_charged_on_unpaid_taxes_or_penalties,
        )
        return assess_regulatory_rules(
            reg_req, report=report_obj, only_relevant_to_charge_type=True
        ).findings

    if vm_result.status != VersionMatchStatus.MATCHED or vm_result.matched_version is None:
        ev_quality = (
            EvidenceQuality.UNVERIFIED
            if vm_result.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT
            else EvidenceQuality.MISSING
        )
        missing_list: list[str] = []
        if vm_result.status == VersionMatchStatus.ABSTAIN_MISSING_DATE:
            missing_list.append("fee_assessment_date")
        elif vm_result.status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL:
            missing_list.append(
                f"verified_contract_version_for_{as_of.isoformat() if as_of else 'date'}"
            )
        elif vm_result.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT:
            missing_list.append("verified_compilation_report")
        elif vm_result.status == VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH:
            missing_list.append("exact_matching_product_contract")
        elif vm_result.status == VersionMatchStatus.ABSTAIN_AMBIGUOUS_VERSIONS:
            missing_list.append("unambiguous_supersession_linkage")

        reason = vm_result.abstention_reason or "Could not establish governing contract version."
        # Even when a matched report has 0 verified rules because of CONFLICTING_CLAUSES,
        # surface those explicit CONFLICTING_CLAUSES findings & evidence crops!
        unver_conflicts: list[ConflictingClauseFinding] = []
        unver_ev_refs: list[EvidenceReference] = []
        unver_raw_json: dict[str, object] | None = None
        unver_compiled_schema: dict[str, object] | None = None
        if (
            vm_result.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT
            and vm_result.matched_version is not None
            and vm_result.matched_version.report_id
        ):
            unver_rep = registry.get_report(vm_result.matched_version.report_id)
            unver_doc = registry.get_document(vm_result.matched_version.document_id)
            if unver_rep is not None and unver_rep.conflicting_clauses:
                blocking_c, all_c = _relevant_conflicts_for_rule_type(
                    unver_rep, rule_type, req.transaction_category
                )
                unver_conflicts = all_c
                if blocking_c:
                    c_rule_ids = list(
                        dict.fromkeys(
                            [c.rule_a_id for c in blocking_c] + [c.rule_b_id for c in blocking_c]
                        )
                    )
                    unver_ev_refs = _build_evidence_refs(unver_rep, c_rule_ids, unver_doc)
                    first_vr = _find_verified_result_by_id(unver_rep, blocking_c[0].rule_a_id)
                    if first_vr is not None:
                        unver_raw_json = first_vr.raw_extracted_rule_json
                        unver_compiled_schema = (
                            first_vr.compiled_rule_schema
                            or build_compiled_rule_schema(first_vr.rule)
                        )
                    pages_cited = sorted(
                        {p for c in blocking_c for p in (c.page_a, c.page_b)}
                    )
                    reason = (
                        f"CONFLICTING_CLAUSES detected for {rule_type.value} across page(s) "
                        f"{', '.join(str(p) for p in pages_cited)}; strictly abstaining instead of guessing."
                    )
                    missing_list.append("issuer_clarification_on_conflicting_clauses")

        reg_findings = _run_reg(None, None)
        tmpl = _build_clarification_template(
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
        resp = ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.PARTIAL if unver_ev_refs else ev_quality,
            applicable_contract_version=vm_result.matched_version,
            version_match_status=vm_result.status,
            raw_extracted_rule_json=unver_raw_json,
            compiled_rule_schema=unver_compiled_schema,
            conflicting_clauses=unver_conflicts,
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            evidence_references=unver_ev_refs,
            missing_information=missing_list,
            abstention_or_status_reason=reason,
            regulatory_findings=reg_findings,
            consumer_clarification_template=tmpl,
        )
        return _maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    # Matched contract version & report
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
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.MISSING,
            applicable_contract_version=matched_summary,
            version_match_status=VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT,
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            missing_information=["verified_compilation_report"],
            abstention_or_status_reason=reason,
            consumer_clarification_template=reason,
        )

    # Step 2: Check explicit compiler CONFLICTING_CLAUSES before rule execution
    blocking_conflicts, relevant_conflicts = _relevant_conflicts_for_rule_type(
        report, rule_type, req.transaction_category
    )
    if blocking_conflicts:
        conflict_rule_ids = list(
            dict.fromkeys(
                [c.rule_a_id for c in blocking_conflicts] + [c.rule_b_id for c in blocking_conflicts]
            )
        )
        conflict_ev_refs = _build_evidence_refs(report, conflict_rule_ids, doc)
        pages_cited = sorted(
            {p for c in blocking_conflicts for p in (c.page_a, c.page_b)}
        )
        reason = (
            f"CONFLICTING_CLAUSES detected for {rule_type.value} across page(s) "
            f"{', '.join(str(p) for p in pages_cited)} of the matched contract; "
            "strictly abstaining instead of guessing between contradictory clauses."
        )
        first_vr = _find_verified_result_by_id(report, blocking_conflicts[0].rule_a_id)
        reg_findings = _run_reg(report, None)
        tmpl = _build_clarification_template(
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
        resp = ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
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
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            evidence_references=conflict_ev_refs,
            missing_information=["issuer_clarification_on_conflicting_clauses"],
            abstention_or_status_reason=reason,
            regulatory_findings=reg_findings,
            consumer_clarification_template=tmpl,
        )
        return _maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    # Step 3: Map inputs and execute pure Python Decimal interpreter
    ctx, initial_missing = _build_interpreter_context(req)
    eval_req = EvaluationRequest(
        report_id=report.report_id,
        rule_type=rule_type,
        as_of_date=as_of,
        context=ctx,
        gst_rate_percent=req.gst_rate_percent,
    )
    eval_res = evaluate_rule(report, eval_req)

    # Collect calculation steps & evidence references
    calc_steps = [
        CalculationStep(
            step=t.step,
            description=f"{t.step.replace('_', ' ').title()}",
            formula=t.formula,
            value=t.value,
            rule_id=t.rule_id,
            evidence_ids=t.evidence_ids,
        )
        for t in eval_res.trace
    ]
    used_rule_ids = list(
        dict.fromkeys(
            ([eval_res.rule_id] if eval_res.rule_id else [])
            + [t.rule_id for t in eval_res.trace if t.rule_id]
        )
    )
    ev_refs = _build_evidence_refs(report, used_rule_ids, doc)
    primary_rule = _find_rule_by_id(report, eval_res.rule_id)
    primary_vr = _find_verified_result_by_id(report, eval_res.rule_id)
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
        all_missing = list(dict.fromkeys([*initial_missing, *eval_res.missing_fields]))
        reason = eval_res.abstention_reason or "Deterministic rule interpreter abstained."
        is_invalid_negative = "cannot be negative" in reason.lower() or "non-negative" in reason.lower()
        finding = (
            FindingStatus.UNSUPPORTED_SCENARIO
            if is_invalid_negative
            else FindingStatus.INSUFFICIENT_EVIDENCE
        )
        ev_qual = (
            EvidenceQuality.PARTIAL if ev_refs else EvidenceQuality.UNVERIFIED
        )
        reg_findings = _run_reg(report, None)
        tmpl = _build_clarification_template(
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
        resp = ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=finding,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=ev_qual,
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
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            calculation_steps=calc_steps,
            evidence_references=ev_refs,
            relevant_exceptions=exceptions,
            missing_information=all_missing,
            abstention_or_status_reason=reason,
            regulatory_findings=reg_findings,
            consumer_clarification_template=tmpl,
        )
        return _maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    # For ANNUAL_FEE_WAIVER when NOT waived, look up verified RENEWAL_FEE to compute expected charge
    expected_base = eval_res.base_amount_inr
    expected_gst = eval_res.gst_amount_inr
    expected_total = eval_res.total_amount_inr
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
            expected_base = ren_res.base_amount_inr
            expected_gst = ren_res.gst_amount_inr
            expected_total = ren_res.total_amount_inr
            for t in ren_res.trace:
                calc_steps.append(
                    CalculationStep(
                        step=t.step,
                        description=f"{t.step.replace('_', ' ').title()}",
                        formula=t.formula,
                        value=t.value,
                        rule_id=t.rule_id,
                        evidence_ids=t.evidence_ids,
                    )
                )
            if ren_res.rule_id:
                used_rule_ids.append(ren_res.rule_id)
                ev_refs = _build_evidence_refs(report, used_rule_ids, doc)

    # Step 3: Select expected charge matching tax_included policy
    if req.charge_type == ChargeType.CASHBACK_CAP_EXCLUSION:
        expected_compared = expected_base
    elif req.tax_included:
        expected_compared = expected_total
    else:
        expected_compared = expected_base

    # Step 4: Compare against reported_amount_inr
    if req.reported_amount_inr is None:
        missing_info = ["reported_amount_inr"]
        reason = (
            f"Expected contractual amount computed as INR {expected_compared}, "
            "but reported_amount_inr was not provided to check for a discrepancy."
        )
        reg_findings = _run_reg(report, expected_compared)
        tmpl = _build_clarification_template(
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
        resp = ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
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
            reported_charge_inr=None,
            tax_included_in_reported=req.tax_included,
            waived_expected=eval_res.waived,
            calculation_steps=calc_steps,
            evidence_references=ev_refs,
            relevant_exceptions=exceptions,
            missing_information=missing_info,
            abstention_or_status_reason=reason,
            regulatory_findings=reg_findings,
            consumer_clarification_template=tmpl,
        )
        return _maybe_attach_carbon(resp, req, settings, carbon_synthesizer)

    if expected_compared is None:
        reason = "Expected contractual amount could not be determined from the verified rule."
        reg_findings = _run_reg(report, None)
        return ChargeVerificationResponse(
            verification_id=ver_id,
            verified_at=utc_now(),
            charge_type=req.charge_type,
            financial_direction=financial_direction,
            cost_horizon=cost_horizon,
            is_hypothetical_simulation=req.is_hypothetical_simulation,
            finding_status=FindingStatus.INSUFFICIENT_EVIDENCE,
            financial_impact=FinancialImpact.NONE,
            confidence=AssessmentConfidence.ABSTAIN,
            evidence_quality=EvidenceQuality.PARTIAL,
            applicable_contract_version=matched_summary,
            version_match_status=vm_result.status,
            applicable_rule_id=eval_res.rule_id,
            reported_charge_inr=req.reported_amount_inr,
            tax_included_in_reported=req.tax_included,
            waived_expected=eval_res.waived,
            calculation_steps=calc_steps,
            evidence_references=ev_refs,
            missing_information=["expected_charge_amount"],
            abstention_or_status_reason=reason,
            regulatory_findings=reg_findings,
            consumer_clarification_template=reason,
        )

    reported_rounded = round_inr(req.reported_amount_inr)
    expected_rounded = round_inr(expected_compared)
    diff = round_inr(reported_rounded - expected_rounded)

    if financial_direction == "benefit":
        comp_step = "benefit_comparison"
        comp_desc = "Compare credited cashback / reward benefit against expected contractual benefit"
    else:
        comp_step = "charge_comparison"
        comp_desc = (
            "Compare reported charge against expected "
            + ("total (GST included)" if req.tax_included else "base (GST excluded)")
        )

    calc_steps.append(
        CalculationStep(
            step=comp_step,
            description=comp_desc,
            formula=f"reported({reported_rounded}) - expected({expected_rounded})",
            value=str(diff),
            rule_id=eval_res.rule_id,
            evidence_ids=eval_res.evidence_ids,
        )
    )

    if diff == ZERO:
        finding_status = FindingStatus.CONSISTENT
        if financial_direction == "benefit":
            reason = (
                f"Actual cashback credited (INR {reported_rounded}) matches the verified "
                f"contractual cashback / benefit (INR {expected_rounded}) exactly."
            )
        else:
            reason = (
                f"Reported charge (INR {reported_rounded}) matches the verified contractual "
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

    reg_findings = _run_reg(report, expected_rounded)
    ev_quality = (
        EvidenceQuality.VERIFIED_PRIMARY
        if (ev_refs and not matched_summary.is_hypothetical_demo)
        else (EvidenceQuality.VERIFIED_PRIMARY if ev_refs else EvidenceQuality.PARTIAL)
    )
    confidence = (
        AssessmentConfidence.HIGH
        if not exceptions
        else AssessmentConfidence.MEDIUM
    )
    impact = _classify_financial_impact(diff)

    tmpl = _build_clarification_template(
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

    resp = ChargeVerificationResponse(
        verification_id=ver_id,
        verified_at=utc_now(),
        charge_type=req.charge_type,
        financial_direction=financial_direction,
        cost_horizon=cost_horizon,
        is_hypothetical_simulation=req.is_hypothetical_simulation,
        finding_status=finding_status,
        financial_impact=impact,
        confidence=confidence,
        evidence_quality=ev_quality,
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
        reported_charge_inr=reported_rounded,
        tax_included_in_reported=req.tax_included,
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
    return _maybe_attach_carbon(resp, req, settings, carbon_synthesizer)


def _maybe_attach_carbon(
    resp: ChargeVerificationResponse,
    req: ChargeVerificationRequest,
    settings: Settings | None,
    carbon_synthesizer: GeminiCarbonSynthesizer | None,
) -> ChargeVerificationResponse:
    """Attach optional Gemini 4 Carbon prose ONLY when `include_carbon_synthesis=True`.

    Default mode (`include_carbon_synthesis=False`, "Fast Deterministic Audit") returns
    immediately with zero LLM latency. Full Carbon Synthesis (`True`) adds ~12-14s measured
    P50 synthesis latency while strictly preserving every deterministic INR figure.
    """
    if not req.include_carbon_synthesis:
        return resp
    synth = carbon_synthesizer
    if synth is None and settings is not None:
        synth = GeminiCarbonSynthesizer(settings)
    if synth is None:
        return resp.model_copy(
            update={
                "carbon_synthesis_error": "Carbon synthesizer unavailable (missing settings)."
            }
        )
    try:
        carbon_out = synth.synthesize(resp)
        # Strictly preserve deterministic numbers: only attach Carbon prose & clarification text
        return resp.model_copy(
            update={
                "carbon_synthesis": carbon_out,
                "consumer_clarification_template": carbon_out.consumer_clarification_request_text,
            }
        )
    except (GeminiNotConfiguredError, GeminiInvocationError, Exception) as exc:
        return resp.model_copy(
            update={
                "carbon_synthesis": None,
                "carbon_synthesis_error": str(exc),
            }
        )


def _resolve_simulator_report(
    registry: ContractRegistry,
    *,
    product_id: str | None,
    document_id: str | None,
    report_id: str | None,
    as_of_date: date | None,
    rule_type: RuleType | None,
) -> tuple[CompilationReport | None, DocumentRecord | None, ContractVersionSummary | None, VersionMatchStatus, str | None]:
    if report_id:
        rep = registry.get_report(report_id)
        if rep is None:
            return None, None, None, VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH, f"Report {report_id!r} not found."
        doc = registry.get_document(rep.document_id)
        if doc is None:
            return None, None, None, VersionMatchStatus.ABSTAIN_PRODUCT_MISMATCH, "Document for report not found."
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

    eff_date = as_of_date
    vm = match_contract_version(
        registry,
        ContractVersionMatchRequest(
            product_id=product_id,
            document_id=document_id,
            as_of_date=eff_date,
            rule_type=rule_type,
        ),
    )
    if vm.status != VersionMatchStatus.MATCHED or vm.matched_version is None or not vm.matched_version.report_id:
        return None, None, vm.matched_version, vm.status, vm.abstention_reason
    rep = registry.get_report(vm.matched_version.report_id)
    doc = registry.get_document(vm.matched_version.document_id)
    return rep, doc, vm.matched_version, vm.status, None


def run_simulator(registry: ContractRegistry, req: SimulatorRequest) -> SimulatorResponse:
    """Fast deterministic simulation endpoint without any LLM invocation."""
    rule_type = CHARGE_TYPE_TO_RULE_TYPE[req.charge_type]
    cost_horizon = CHARGE_TYPE_COST_HORIZON[req.charge_type]
    financial_direction = CHARGE_TYPE_FINANCIAL_DIRECTION[req.charge_type]

    rep, doc, summary, vm_status, err = _resolve_simulator_report(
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

    ctx: dict[str, str | int | bool | None] = {}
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
        ctx["foreign_tx_inr"] = str(req.transaction_amount_inr)
        ctx["cash_withdrawal_inr"] = str(req.transaction_amount_inr)
        ctx["cashback_spend_inr"] = str(req.transaction_amount_inr)
    if req.transaction_category is not None:
        ctx["transaction_category"] = req.transaction_category
    ctx["is_dcc_transaction"] = req.is_dcc_transaction
    if req.revolving_days is not None:
        ctx["days"] = req.revolving_days
    if req.prior_period_cashback_inr is not None:
        ctx["prior_period_cashback_inr"] = str(req.prior_period_cashback_inr)
    if req.credit_limit_inr is not None:
        ctx["credit_limit_inr"] = str(req.credit_limit_inr)
    if req.previous_cycle_paid_in_full is not None:
        ctx["previous_cycle_paid_in_full"] = req.previous_cycle_paid_in_full

    eval_res = evaluate_rule(
        rep,
        EvaluationRequest(
            report_id=rep.report_id,
            rule_type=rule_type,
            as_of_date=req.as_of_date,
            context=ctx,
            gst_rate_percent=req.gst_rate_percent,
        ),
    )

    calc_steps = [
        CalculationStep(
            step=t.step,
            description=t.step.replace("_", " ").title(),
            formula=t.formula,
            value=t.value,
            rule_id=t.rule_id,
            evidence_ids=t.evidence_ids,
        )
        for t in eval_res.trace
    ]
    used_ids = list(
        dict.fromkeys(
            ([eval_res.rule_id] if eval_res.rule_id else [])
            + [t.rule_id for t in eval_res.trace if t.rule_id]
        )
    )
    ev_refs = _build_evidence_refs(rep, used_ids, doc)
    primary = _find_rule_by_id(rep, eval_res.rule_id)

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

    # Explicit cost horizon breakdown (never mixes first-year vs subsequent-year vs monthly)
    breakdown: dict[str, str] = {}
    shown_amount = (
        eval_res.total_amount_inr if req.tax_included else eval_res.base_amount_inr
    )
    if shown_amount is not None:
        breakdown[cost_horizon.value] = str(shown_amount)
        if cost_horizon == CostHorizon.MONTHLY_RECURRING:
            breakdown["annualized_12_cycles_illustrative"] = str(round_inr(shown_amount * Decimal("12")))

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
    rep, doc, summary, vm_status, err = _resolve_simulator_report(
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
