"""Evidence citation building, conflict lookup, clarification templates, and Carbon wrapper.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
"""

from __future__ import annotations

from decimal import Decimal

from backend.acquisition.cropper import (
    build_crop_image_url,
    locate_evidence_region,
    locate_matched_slab_or_table_region,
)
from backend.compiler.charge_schemas import CHARGE_TYPE_FINANCIAL_DIRECTION
from backend.compiler.conflict_helpers import conflict_applies_to_query
from backend.compiler.decimal_context import ZERO
from backend.compiler.normalization import load_pdf_bytes_if_available
from backend.compiler.slab_matcher import extract_matched_slab_hint
from backend.config import Settings
from backend.gemini.carbon_synthesizer import GeminiCarbonSynthesizer
from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError
from backend.schemas.charge_verification import (
    CalculationStep,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ContractVersionSummary,
    EvidenceReference,
    FinancialImpact,
    FindingStatus,
)
from backend.schemas.evidence import DocumentRecord
from backend.schemas.rules import FinancialRule, RuleType
from backend.schemas.verification import (
    CompilationReport,
    ConflictingClauseFinding,
    EvaluationResult,
    EvaluationTraceStep,
    VerifiedRuleResult,
)


def classify_financial_impact(diff_inr: Decimal | None) -> FinancialImpact:
    """Classify the absolute monetary discrepancy into NONE / LOW / MEDIUM / HIGH."""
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


def trace_to_calculation_steps(trace: list[EvaluationTraceStep]) -> list[CalculationStep]:
    """Convert interpreter trace steps into public CalculationStep models."""
    return [
        CalculationStep(
            step=t.step,
            description=t.step.replace("_", " ").title(),
            formula=t.formula,
            value=t.value,
            rule_id=t.rule_id,
            evidence_ids=t.evidence_ids,
        )
        for t in trace
    ]


def collect_trace_rule_ids(eval_res: EvaluationResult) -> list[str]:
    """Return deduplicated rule_ids referenced in an EvaluationResult and its trace."""
    return list(
        dict.fromkeys(
            ([eval_res.rule_id] if eval_res.rule_id else [])
            + [t.rule_id for t in eval_res.trace if t.rule_id]
        )
    )


def find_verified_result_by_id(
    report: CompilationReport, rule_id: str | None
) -> VerifiedRuleResult | None:
    """Return the VerifiedRuleResult matching `rule_id`, if present."""
    if not rule_id:
        return None
    for vr in report.rules:
        if vr.rule is not None and vr.rule.rule_id == rule_id:
            return vr
    return None


def find_rule_by_id(report: CompilationReport, rule_id: str | None) -> FinancialRule | None:
    """Return the compiled FinancialRule matching `rule_id`, if present."""
    vr = find_verified_result_by_id(report, rule_id)
    return vr.rule if vr is not None else None


def build_evidence_refs(
    report: CompilationReport,
    rule_ids: list[str],
    doc: DocumentRecord | None,
    *,
    eval_res: EvaluationResult | None = None,
) -> list[EvidenceReference]:
    """Collect deduplicated EvidenceReferences with exact slab-row or clause PyMuPDF crop URLs."""
    pdf_bytes = load_pdf_bytes_if_available(doc)
    refs: list[EvidenceReference] = []
    seen: set[tuple[str, str]] = set()
    id_set = set(rule_ids)

    for vr in report.rules:
        if vr.rule is None or vr.rule.rule_id not in id_set:
            continue
        slab_hint = extract_matched_slab_hint(vr.rule, eval_res)
        for c in vr.rule.citations:
            key = (c.evidence_id, vr.rule.rule_id)
            if key in seen:
                continue
            seen.add(key)
            q_bbox, c_url, m_strat, is_approx = (
                vr.quote_bbox, vr.crop_image_url, vr.match_strategy, vr.is_approximate_match
            )
            if pdf_bytes is not None and doc is not None and (slab_hint is not None or q_bbox is None or c_url is None):
                try:
                    loc = (
                        locate_matched_slab_or_table_region(
                            pdf_bytes, c.page_number, quote=c.source_quote, **slab_hint
                        )
                        if slab_hint is not None
                        else locate_evidence_region(pdf_bytes, c.page_number, quote=c.source_quote)
                    )
                    if loc.found and loc.bbox is not None:
                        q_bbox, m_strat, is_approx = loc.bbox, loc.match_strategy, loc.is_approximate_match
                        c_url = build_crop_image_url(
                            doc.document_id, c.page_number, bbox=loc.bbox, approximate=loc.is_approximate_match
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


def relevant_conflicts_for_rule_type(
    report: CompilationReport,
    rule_type: RuleType,
    transaction_category: str | None = None,
    *,
    variant: str | None = None,
    atm_network_scope: str | None = None,
    location_tier: str | None = None,
) -> tuple[list[ConflictingClauseFinding], list[ConflictingClauseFinding]]:
    """Return `(blocking_conflicts_for_query, all_relevant_conflicts)` scoped to query dimensions."""
    same_type = [c for c in report.conflicting_clauses if c.rule_type == rule_type.value]
    blocking = [
        c
        for c in same_type
        if c.is_blocking
        and c.conflict_severity == "blocking_rule_conflict"
        and conflict_applies_to_query(
            find_rule_by_id(report, c.rule_a_id),
            find_rule_by_id(report, c.rule_b_id),
            rule_type,
            transaction_category=transaction_category,
            variant=variant,
            atm_network_scope=atm_network_scope,
            location_tier=location_tier,
            finding_value_a=c.value_a,
            finding_value_b=c.value_b,
            finding_summary=c.summary,
        )
    ]
    non_blocking_same = [c for c in same_type if not c.is_blocking]
    doc_level = [
        c
        for c in report.conflicting_clauses
        if c.rule_type == RuleType.DOCUMENT_APPLICABILITY.value
        or c.conflict_severity == "document_metadata_warning"
    ]
    seen_ids: set[tuple[str, str, str]] = set()
    all_rel: list[ConflictingClauseFinding] = []
    for item in [*blocking, *non_blocking_same, *doc_level]:
        key = (item.rule_a_id, item.rule_b_id, item.conflict_dimension)
        if key not in seen_ids:
            seen_ids.add(key)
            all_rel.append(item)
    return blocking, all_rel


def build_clarification_template(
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
    """Render a neutral, evidence-cited consumer clarification request template."""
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
    eff_txt = version.effective_from.isoformat() if version and version.effective_from else "as published"
    charge_label = req.charge_type.value.replace("_", " ")

    cite_lines = [
        f'- Document "{ref.document_title or ref.document_id}" (Page {ref.page_number}): "{ref.source_quote}"'
        for ref in evidence_refs[:3]
    ]
    cite_block = (
        "\n".join(cite_lines) if cite_lines else "- No verified contractual excerpt was available to cite."
    )

    if finding_status == FindingStatus.POTENTIAL_DISCREPANCY:
        if is_benefit:
            return (
                f"Subject: Request for Clarification on Cashback / Reward Benefit "
                f"({product}{variant_txt})\n\n"
                f"Dear {issuer} Customer Support,\n\n"
                f"I am writing to politely request an itemized clarification regarding the cashback / "
                f"reward benefit credited for the statement cycle around {date_txt} on my {product}{variant_txt} "
                f"(please refer to my registered account records; full card number omitted for security).\n\n"
                f"Based on the applicable published terms effective {eff_txt}:\n"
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
            f"Subject: Request for Clarification on {charge_label.title()} ({product}{variant_txt})\n\n"
            f"Dear {issuer} Customer Support,\n\n"
            f"I am writing to politely request an itemized clarification regarding a "
            f"{charge_label} billed on {date_txt} for my {product}{variant_txt} "
            f"(please refer to my registered account records; full card number omitted for security).\n\n"
            f"Based on the applicable published schedule effective {eff_txt}:\n"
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
            f"Subject: Record of Verification — {charge_label.title()} ({product}{variant_txt})\n\n"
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
        f"Subject: Request for Schedule & Charge Breakdown — {charge_label.title()} ({product}{variant_txt})\n\n"
        f"Dear {issuer} Customer Support,\n\n"
        f"I would appreciate your assistance clarifying the {charge_label} "
        f"applicable on {date_txt} for {product}{variant_txt}. "
        f"At present, the following details could not be confirmed from available documents: {missing_txt} "
        f"({reason}).\n\n"
        f"Could you please share the governing Schedule of Charges / MITC version effective on {date_txt} "
        f"and the itemized charge calculation?\n\n"
        f"Regards,\n[Cardholder Name — Do not include full card number, CVV, or PIN]"
    )


def maybe_attach_carbon(
    resp: ChargeVerificationResponse,
    req: ChargeVerificationRequest,
    settings: Settings | None,
    carbon_synthesizer: GeminiCarbonSynthesizer | None,
) -> ChargeVerificationResponse:
    """Attach optional Gemini 4 Carbon prose ONLY when `include_carbon_synthesis=True`."""
    if not req.include_carbon_synthesis:
        return resp
    synth = carbon_synthesizer
    if synth is None and settings is not None:
        synth = GeminiCarbonSynthesizer(settings)
    if synth is None:
        return resp.model_copy(
            update={"carbon_synthesis_error": "Carbon synthesizer unavailable (missing settings)."}
        )
    try:
        carbon_out = synth.synthesize(resp)
        return resp.model_copy(
            update={
                "carbon_synthesis": carbon_out,
                "consumer_clarification_template": carbon_out.consumer_clarification_request_text,
            }
        )
    except (GeminiNotConfiguredError, GeminiInvocationError, Exception) as exc:
        return resp.model_copy(
            update={"carbon_synthesis": None, "carbon_synthesis_error": str(exc)}
        )
