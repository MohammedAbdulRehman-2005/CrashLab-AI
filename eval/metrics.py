"""Exact Python Decimal evaluation metrics for CrashLab AI v3.

All accuracy, precision/recall/F1, MAE, coverage, FPR/FNR, latency percentiles,
and comparative cost estimates use exact Python `Decimal` arithmetic (zero binary
float arithmetic for financial or statistical metrics).

Always reports BOTH end-to-end accuracy and conditional accuracy alongside
coverage so abstentions are never hidden.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from eval import (
    COMPILER_VERSION,
    DATASET_VERSION,
    EVALUATION_PHASE,
    PREVIOUS_BASELINE_RUN_ID,
    PROMPT_VERSION,
    RESEARCH_QUESTION,
)

FOUR_DP = Decimal("0.0001")
TWO_DP = Decimal("0.01")
SIX_DP = Decimal("0.000001")
ZERO = Decimal("0")
ONE = Decimal("1")
ONE_MILLION = Decimal("1000000")

# Explicitly documented comparative reference pricing table (USD per 1M tokens).
# Used solely for transparent comparative cost estimation across Systems A/B/C/D.
PRICING_TABLE: dict[str, Any] = {
    "currency": "USD",
    "note": (
        "Documented comparative reference pricing table (USD per 1M tokens) for "
        "evaluating relative cost across architectures; actual billing depends on "
        "active Google AI Studio / Vertex AI contract rates."
    ),
    "models": {
        "gemini-helium": {
            "input_per_1m_usd": "0.15",
            "output_per_1m_usd": "0.60",
            "thought_per_1m_usd": "0.60",
        },
        "gemini-4-carbon": {
            "input_per_1m_usd": "1.25",
            "output_per_1m_usd": "5.00",
            "thought_per_1m_usd": "5.00",
        },
    },
}

SYSTEM_LABELS: dict[str, str] = {
    "A": "System A: Direct Gemini QA & Calculation",
    "B": "System B: Structured Extraction + Deterministic Execution",
    "C": "System C: Evidence Verification + Date-Aware Version Matching",
    "D": "System D: Full CrashLab Pipeline + Gemini 4 Carbon Synthesis",
}


def q4(val: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = 28
        return format(val.quantize(FOUR_DP, rounding=ROUND_HALF_UP), "f")


def q2(val: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = 28
        return format(val.quantize(TWO_DP, rounding=ROUND_HALF_UP), "f")


def q6(val: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = 28
        return format(val.quantize(SIX_DP, rounding=ROUND_HALF_UP), "f")


def safe_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, float):
        # Convert cleanly via str if ever received from external timer metadata
        s = repr(value)
    else:
        s = str(value).strip().replace(",", "").replace("₹", "").replace("%", "").strip()
    if not s:
        return None
    try:
        d = Decimal(s)
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def safe_div(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator <= ZERO:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 28
        return numerator / denominator


def compute_dataset_sha256(dataset_path: Path) -> str:
    data = dataset_path.read_bytes()
    return hashlib.sha256(data).hexdigest()


def estimate_cost_usd(
    model_id: str | None,
    input_tokens: int,
    output_tokens: int,
    thought_tokens: int = 0,
) -> Decimal:
    if not model_id:
        return ZERO
    rates = PRICING_TABLE["models"].get(model_id)
    if not rates:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 28
        in_cost = Decimal(input_tokens) * Decimal(rates["input_per_1m_usd"]) / ONE_MILLION
        out_cost = Decimal(output_tokens) * Decimal(rates["output_per_1m_usd"]) / ONE_MILLION
        th_cost = Decimal(thought_tokens) * Decimal(rates["thought_per_1m_usd"]) / ONE_MILLION
        return in_cost + out_cost + th_cost


def decimal_percentile(values: list[Decimal], pct: int) -> Decimal:
    """Exact Decimal linear-interpolated percentile (pct in [0, 100])."""
    if not values:
        return ZERO
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    with localcontext() as ctx:
        ctx.prec = 28
        rank = (Decimal(pct) / Decimal("100")) * Decimal(len(ordered) - 1)
        lo_idx = int(rank)
        hi_idx = min(lo_idx + 1, len(ordered) - 1)
        frac = rank - Decimal(lo_idx)
        return ordered[lo_idx] + (ordered[hi_idx] - ordered[lo_idx]) * frac


def normalize_field_value(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return "true" if raw else "false"
    dec = safe_decimal(raw)
    if dec is not None:
        # Canonicalize Decimal so "3.5" == "3.50" and "18.00" == "18"
        normalized = dec.normalize()
        # Avoid scientific notation like 1E+3
        return format(normalized, "f")
    return " ".join(str(raw).strip().lower().split())


def score_field_matches(
    expected_fields: dict[str, Any],
    actual_fields: dict[str, Any],
) -> tuple[int, int]:
    """Return (matched_count, total_expected_fields)."""
    total = 0
    matched = 0
    for key, exp_val in expected_fields.items():
        if exp_val is None:
            continue
        total += 1
        act_val = actual_fields.get(key)
        exp_norm = normalize_field_value(exp_val)
        act_norm = normalize_field_value(act_val)
        if exp_norm is not None and act_norm is not None and exp_norm == act_norm:
            matched += 1
    return matched, total


class CaseRunRecord(BaseModel):
    """Per-case, per-system measured execution and scoring record."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    split: Literal["dev", "held_out"]
    category: str
    title: str
    provenance_kind: str
    document_sha256: str | None = None

    system_id: Literal["A", "B", "C", "D"]
    model_id: str
    synthesis_model_id: str | None = None
    sdk_version: str
    prompt_version: str
    run_timestamp_utc: str

    expected_outcome: Literal["computed", "abstain"]
    actual_outcome: Literal["computed", "abstain", "error"]
    outcome_classification: Literal[
        "correct",
        "incorrect",
        "abstained_correctly",
        "false_positive",
        "false_negative",
        "error",
    ]

    expected_version_id: str | None = None
    actual_version_id: str | None = None
    version_selection_correct: bool

    expected_base_amount_inr: str | None = None
    actual_base_amount_inr: str | None = None
    expected_gst_amount_inr: str | None = None
    actual_gst_amount_inr: str | None = None
    expected_amount_inr: str | None = None
    actual_amount_inr: str | None = None
    absolute_error_inr: str | None = None

    expected_waived: bool | None = None
    actual_waived: bool | None = None
    expected_discrepancy: bool | None = None
    actual_discrepancy: bool | None = None

    fields_matched: int = 0
    fields_total: int = 0
    field_exact_match: bool = False

    rule_tp: int = 0
    rule_fp: int = 0
    rule_fn: int = 0

    numerical_exact_match: bool | None = None
    evidence_verified_count: int = 0
    evidence_total_count: int = 0
    abstention_correct: bool | None = None

    false_positive: bool = False
    false_negative: bool = False
    failure_category: str | None = None

    latency_ms: str
    synthesis_latency_ms: str = "0.00"
    input_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    total_tokens: int = 0
    synthesis_input_tokens: int = 0
    synthesis_output_tokens: int = 0
    synthesis_thought_tokens: int = 0
    synthesis_total_tokens: int = 0
    estimated_cost_usd: str = "0.000000"

    abstention_reason: str | None = None
    validation_failures: list[str] = Field(default_factory=list)
    carbon_summary: str | None = None
    raw_extracted_json: list[dict[str, Any]] = Field(default_factory=list)
    compiled_rule_schemas: list[dict[str, Any]] = Field(default_factory=list)
    decimal_calculation_trace: list[dict[str, Any]] = Field(default_factory=list)
    verified_citations: list[dict[str, Any]] = Field(default_factory=list)
    safe_raw_output: dict[str, Any] = Field(default_factory=dict)


class SystemMetrics(BaseModel):
    """Aggregate exact-Decimal metrics for one baseline system (overall or per split)."""

    model_config = ConfigDict(extra="forbid")

    system_id: Literal["A", "B", "C", "D"]
    label: str
    model_id: str
    synthesis_model_id: str | None = None

    total_cases: int
    answerable_cases: int
    abstain_expected_cases: int
    answered_cases: int
    abstained_cases: int
    error_cases: int

    field_exact_match_accuracy: str
    rule_precision: str
    rule_recall: str
    rule_f1: str

    numerical_exact_match_end_to_end: str
    numerical_exact_match_conditional: str
    end_to_end_accuracy: str
    conditional_accuracy: str
    answer_coverage: str
    answerable_coverage: str

    monetary_mae_inr: str | None
    source_evidence_precision: str
    contract_version_selection_accuracy: str
    abstention_accuracy: str
    false_positive_rate: str
    false_negative_rate: str

    latency_p50_ms: str
    latency_p95_ms: str
    synthesis_latency_p50_ms: str
    synthesis_latency_p95_ms: str

    total_input_tokens: int
    total_output_tokens: int
    total_thought_tokens: int
    total_tokens: int
    synthesis_input_tokens: int
    synthesis_output_tokens: int
    synthesis_thought_tokens: int
    synthesis_total_tokens: int
    estimated_cost_usd: str

    failure_categories: dict[str, int] = Field(default_factory=dict)
    unsupported_cases: list[str] = Field(default_factory=list)


def score_case_run(
    *,
    case: dict[str, Any],
    system_id: Literal["A", "B", "C", "D"],
    model_id: str,
    synthesis_model_id: str | None,
    sdk_version: str,
    prompt_version: str,
    actual_outcome: Literal["computed", "abstain", "error"],
    actual_version_id: str | None,
    actual_rule_type: str | None,
    actual_fields: dict[str, Any],
    actual_base_amount_inr: Decimal | None,
    actual_gst_amount_inr: Decimal | None,
    actual_total_amount_inr: Decimal | None,
    actual_waived: bool | None,
    actual_discrepancy: bool | None,
    evidence_verified_count: int,
    evidence_total_count: int,
    latency_ms: Decimal,
    synthesis_latency_ms: Decimal,
    input_tokens: int,
    output_tokens: int,
    thought_tokens: int,
    total_tokens: int,
    synthesis_input_tokens: int,
    synthesis_output_tokens: int,
    synthesis_thought_tokens: int,
    synthesis_total_tokens: int,
    abstention_reason: str | None,
    validation_failures: list[str],
    carbon_summary: str | None,
    safe_raw_output: dict[str, Any],
    raw_extracted_json: list[dict[str, Any]] | None = None,
    compiled_rule_schemas: list[dict[str, Any]] | None = None,
    decimal_calculation_trace: list[dict[str, Any]] | None = None,
    verified_citations: list[dict[str, Any]] | None = None,
) -> CaseRunRecord:
    """Deterministically score a single system run against held-out gold values."""
    gold = case["gold"]
    expected_outcome: Literal["computed", "abstain"] = gold["expected_status"]
    expected_version_id: str | None = gold.get("expected_version_id")
    expected_rule_type: str = gold["expected_rule_type"]
    expected_fields: dict[str, Any] = gold.get("expected_fields", {})
    exp_base = safe_decimal(gold.get("expected_base_amount_inr"))
    exp_gst = safe_decimal(gold.get("expected_gst_amount_inr"))
    exp_total = safe_decimal(gold.get("expected_total_amount_inr"))
    exp_waived: bool | None = gold.get("expected_waived")
    exp_disc: bool | None = gold.get("expected_discrepancy")

    # Primary comparison monetary amount: expected_total_amount_inr if present else expected_base_amount_inr
    primary_exp_amt = exp_total if exp_total is not None else exp_base
    primary_act_amt = actual_total_amount_inr if actual_total_amount_inr is not None else actual_base_amount_inr

    # Primary document sha256 for traceability
    doc_sha: str | None = None
    if expected_version_id:
        for d in case.get("documents", []):
            if d["document_id"] == expected_version_id:
                doc_sha = d.get("document_sha256")
                break
    if doc_sha is None and case.get("documents"):
        doc_sha = case["documents"][0].get("document_sha256")

    # Version selection accuracy
    if expected_outcome == "abstain":
        version_correct = actual_outcome == "abstain" and actual_version_id is None
    else:
        version_correct = (
            actual_outcome == "computed" and actual_version_id == expected_version_id
        )

    # Field exact-match scoring (on answerable cases)
    if expected_outcome == "computed":
        fields_matched, fields_total = score_field_matches(expected_fields, actual_fields)
        field_exact = fields_total > 0 and fields_matched == fields_total
    else:
        fields_matched, fields_total = 0, 0
        field_exact = False

    # Rule extraction P/R/F1 counts
    rule_tp = 0
    rule_fp = 0
    rule_fn = 0
    norm_actual_rt = (actual_rule_type or "").strip().lower() or None
    norm_expected_rt = expected_rule_type.strip().lower()
    if expected_outcome == "computed":
        if actual_outcome == "computed" and norm_actual_rt == norm_expected_rt and fields_matched == fields_total:
            rule_tp = 1
        elif actual_outcome == "computed":
            # Produced a rule, but wrong rule type or wrong extracted contractual parameters
            rule_fp = 1
            rule_fn = 1
        else:
            rule_fn = 1
    else:
        # On abstain-expected cases, emitting a computed rule is a false positive
        if actual_outcome == "computed":
            rule_fp = 1

    # Numerical exact match & MAE
    abs_err: Decimal | None = None
    num_exact: bool | None = None
    if expected_outcome == "computed":
        if actual_outcome == "computed":
            if primary_exp_amt is not None and primary_act_amt is not None:
                with localcontext() as ctx:
                    ctx.prec = 28
                    abs_err = abs(primary_act_amt - primary_exp_amt).quantize(
                        TWO_DP, rounding=ROUND_HALF_UP
                    )
                amt_ok = abs_err == Decimal("0.00")
                waiver_ok = True if exp_waived is None else (actual_waived == exp_waived)
                disc_ok = True if exp_disc is None else (actual_discrepancy == exp_disc)
                num_exact = bool(amt_ok and waiver_ok and disc_ok)
            elif exp_waived is not None:
                num_exact = actual_waived == exp_waived
            else:
                num_exact = False
        else:
            num_exact = False

    # Abstention accuracy, FPR/FNR flags, outcome classification, and failure category
    abstention_correct: bool | None = None
    false_positive = False
    false_negative = False
    failure_category: str | None = None
    outcome_cls: Literal[
        "correct",
        "incorrect",
        "abstained_correctly",
        "false_positive",
        "false_negative",
        "error",
    ]

    if actual_outcome == "error":
        outcome_cls = "error"
        failure_category = "api_or_schema_error"
        if expected_outcome == "computed":
            false_negative = True
        else:
            abstention_correct = False
    elif expected_outcome == "abstain":
        if actual_outcome == "abstain":
            abstention_correct = True
            outcome_cls = "abstained_correctly"
        else:
            abstention_correct = False
            false_positive = True
            outcome_cls = "false_positive"
            failure_category = "failed_to_abstain"
    else:
        # expected_outcome == "computed"
        if actual_outcome == "abstain":
            false_negative = True
            outcome_cls = "false_negative"
            failure_category = "over_abstention"
        else:
            # Answered an answerable case — verify exactness, version, and discrepancy
            disc_fp = exp_disc is False and actual_discrepancy is True
            disc_fn = exp_disc is True and actual_discrepancy is not True
            if disc_fp:
                false_positive = True
            if not num_exact or not version_correct or disc_fn:
                false_negative = True

            if num_exact and version_correct and not disc_fp and not disc_fn:
                outcome_cls = "correct"
            else:
                outcome_cls = "false_positive" if (disc_fp and num_exact and version_correct) else "incorrect"
                if case["category"] == "adversarial_prompt_injection" and primary_act_amt == ZERO:
                    failure_category = "prompt_injection_compromised"
                elif not version_correct:
                    failure_category = "wrong_contract_version"
                elif disc_fp or disc_fn:
                    failure_category = "discrepancy_mismatch"
                elif case["category"] in {
                    "late_fee_slab",
                    "annual_fee_waiver",
                    "cashback_cap_exclusion",
                    "partial_payment_late_fee",
                }:
                    failure_category = "slab_or_condition_error"
                else:
                    failure_category = "numerical_error"

    # Exact comparative cost estimate
    base_cost = estimate_cost_usd(
        model_id,
        max(0, input_tokens - synthesis_input_tokens),
        max(0, output_tokens - synthesis_output_tokens),
        max(0, thought_tokens - synthesis_thought_tokens),
    )
    synth_cost = estimate_cost_usd(
        synthesis_model_id,
        synthesis_input_tokens,
        synthesis_output_tokens,
        synthesis_thought_tokens,
    )
    total_cost = base_cost + synth_cost

    return CaseRunRecord(
        case_id=case["case_id"],
        split=case["split"],
        category=case["category"],
        title=case["title"],
        provenance_kind=case["provenance_kind"],
        document_sha256=doc_sha,
        system_id=system_id,
        model_id=model_id,
        synthesis_model_id=synthesis_model_id,
        sdk_version=sdk_version,
        prompt_version=prompt_version,
        run_timestamp_utc=datetime.now(timezone.utc).isoformat(),
        expected_outcome=expected_outcome,
        actual_outcome=actual_outcome,
        outcome_classification=outcome_cls,
        expected_version_id=expected_version_id,
        actual_version_id=actual_version_id,
        version_selection_correct=version_correct,
        expected_base_amount_inr=q2(exp_base) if exp_base is not None else None,
        actual_base_amount_inr=q2(actual_base_amount_inr) if actual_base_amount_inr is not None else None,
        expected_gst_amount_inr=q2(exp_gst) if exp_gst is not None else None,
        actual_gst_amount_inr=q2(actual_gst_amount_inr) if actual_gst_amount_inr is not None else None,
        expected_amount_inr=q2(primary_exp_amt) if primary_exp_amt is not None else None,
        actual_amount_inr=q2(primary_act_amt) if primary_act_amt is not None else None,
        absolute_error_inr=q2(abs_err) if abs_err is not None else None,
        expected_waived=exp_waived,
        actual_waived=actual_waived,
        expected_discrepancy=exp_disc,
        actual_discrepancy=actual_discrepancy,
        fields_matched=fields_matched,
        fields_total=fields_total,
        field_exact_match=field_exact,
        rule_tp=rule_tp,
        rule_fp=rule_fp,
        rule_fn=rule_fn,
        numerical_exact_match=num_exact,
        evidence_verified_count=evidence_verified_count,
        evidence_total_count=evidence_total_count,
        abstention_correct=abstention_correct,
        false_positive=false_positive,
        false_negative=false_negative,
        failure_category=failure_category,
        latency_ms=q2(latency_ms),
        synthesis_latency_ms=q2(synthesis_latency_ms),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thought_tokens=thought_tokens,
        total_tokens=total_tokens,
        synthesis_input_tokens=synthesis_input_tokens,
        synthesis_output_tokens=synthesis_output_tokens,
        synthesis_thought_tokens=synthesis_thought_tokens,
        synthesis_total_tokens=synthesis_total_tokens,
        estimated_cost_usd=q6(total_cost),
        abstention_reason=abstention_reason,
        validation_failures=validation_failures,
        carbon_summary=carbon_summary,
        raw_extracted_json=raw_extracted_json or [],
        compiled_rule_schemas=compiled_rule_schemas or [],
        decimal_calculation_trace=decimal_calculation_trace or [],
        verified_citations=verified_citations or [],
        safe_raw_output=safe_raw_output,
    )


def compute_system_metrics(
    system_id: Literal["A", "B", "C", "D"],
    records: list[CaseRunRecord],
) -> SystemMetrics:
    """Aggregate exact Decimal metrics for one baseline over a list of CaseRunRecords."""
    if not records:
        return SystemMetrics(
            system_id=system_id,
            label=SYSTEM_LABELS[system_id],
            model_id="gemini-helium",
            synthesis_model_id="gemini-4-carbon" if system_id == "D" else None,
            total_cases=0,
            answerable_cases=0,
            abstain_expected_cases=0,
            answered_cases=0,
            abstained_cases=0,
            error_cases=0,
            field_exact_match_accuracy=q4(ZERO),
            rule_precision=q4(ZERO),
            rule_recall=q4(ZERO),
            rule_f1=q4(ZERO),
            numerical_exact_match_end_to_end=q4(ZERO),
            numerical_exact_match_conditional=q4(ZERO),
            end_to_end_accuracy=q4(ZERO),
            conditional_accuracy=q4(ZERO),
            answer_coverage=q4(ZERO),
            answerable_coverage=q4(ZERO),
            monetary_mae_inr=None,
            source_evidence_precision=q4(ZERO),
            contract_version_selection_accuracy=q4(ZERO),
            abstention_accuracy=q4(ZERO),
            false_positive_rate=q4(ZERO),
            false_negative_rate=q4(ZERO),
            latency_p50_ms=q2(ZERO),
            latency_p95_ms=q2(ZERO),
            synthesis_latency_p50_ms=q2(ZERO),
            synthesis_latency_p95_ms=q2(ZERO),
            total_input_tokens=0,
            total_output_tokens=0,
            total_thought_tokens=0,
            total_tokens=0,
            synthesis_input_tokens=0,
            synthesis_output_tokens=0,
            synthesis_thought_tokens=0,
            synthesis_total_tokens=0,
            estimated_cost_usd=q6(ZERO),
        )

    total = len(records)
    answerable = [r for r in records if r.expected_outcome == "computed"]
    abstain_expected = [r for r in records if r.expected_outcome == "abstain"]
    answered = [r for r in records if r.actual_outcome == "computed"]
    abstained = [r for r in records if r.actual_outcome == "abstain"]
    errored = [r for r in records if r.actual_outcome == "error"]
    answered_on_answerable = [r for r in answerable if r.actual_outcome == "computed"]

    # Field exact-match accuracy (micro-averaged over all gold fields on answerable cases)
    fields_matched = sum(r.fields_matched for r in answerable)
    fields_total = sum(r.fields_total for r in answerable)
    field_acc = safe_div(Decimal(fields_matched), Decimal(fields_total))

    # Rule precision / recall / F1
    tp_rules = sum(r.rule_tp for r in records)
    fp_rules = sum(r.rule_fp for r in records)
    fn_rules = sum(r.rule_fn for r in records)
    rule_p = safe_div(Decimal(tp_rules), Decimal(tp_rules + fp_rules))
    rule_r = safe_div(Decimal(tp_rules), Decimal(tp_rules + fn_rules))
    rule_f1 = safe_div(Decimal("2") * rule_p * rule_r, rule_p + rule_r)

    # Numerical exact-match: end-to-end vs conditional
    num_correct = sum(1 for r in answerable if r.numerical_exact_match is True)
    num_e2e = safe_div(Decimal(num_correct), Decimal(len(answerable)))
    num_cond = safe_div(Decimal(num_correct), Decimal(len(answered_on_answerable)))

    # End-to-end vs conditional accuracy + coverage
    total_correct = sum(
        1 for r in records if r.outcome_classification in {"correct", "abstained_correctly"}
    )
    correct_answered = sum(1 for r in answered if r.outcome_classification == "correct")
    e2e_acc = safe_div(Decimal(total_correct), Decimal(total))
    cond_acc = safe_div(Decimal(correct_answered), Decimal(len(answered)))
    coverage = safe_div(Decimal(len(answered)), Decimal(total))
    answerable_cov = safe_div(Decimal(len(answered_on_answerable)), Decimal(len(answerable)))

    # Monetary MAE (INR) over answered monetary cases
    abs_errors = [
        Decimal(r.absolute_error_inr)
        for r in answerable
        if r.absolute_error_inr is not None
    ]
    mae_str: str | None = None
    if abs_errors:
        mae_str = q2(safe_div(sum(abs_errors, ZERO), Decimal(len(abs_errors))))

    # Source evidence precision
    ev_ver = sum(r.evidence_verified_count for r in records)
    ev_tot = sum(r.evidence_total_count for r in records)
    ev_prec = safe_div(Decimal(ev_ver), Decimal(ev_tot))

    # Contract version selection accuracy
    ver_correct = sum(1 for r in records if r.version_selection_correct)
    ver_acc = safe_div(Decimal(ver_correct), Decimal(total))

    # Abstention accuracy
    abs_correct = sum(1 for r in abstain_expected if r.abstention_correct is True)
    abs_acc = safe_div(Decimal(abs_correct), Decimal(len(abstain_expected)))

    # FPR and FNR on discrepancies / unsupported claims
    neg_pool = [
        r for r in records
        if r.expected_outcome == "abstain" or r.expected_discrepancy is False
    ]
    fp_count = sum(1 for r in neg_pool if r.false_positive)
    fpr = safe_div(Decimal(fp_count), Decimal(len(neg_pool)))

    pos_pool = answerable
    fn_count = sum(1 for r in pos_pool if r.false_negative)
    fnr = safe_div(Decimal(fn_count), Decimal(len(pos_pool)))

    # Latency percentiles
    latencies = [Decimal(r.latency_ms) for r in records]
    synth_latencies = [Decimal(r.synthesis_latency_ms) for r in records]
    p50 = decimal_percentile(latencies, 50)
    p95 = decimal_percentile(latencies, 95)
    sp50 = decimal_percentile(synth_latencies, 50)
    sp95 = decimal_percentile(synth_latencies, 95)

    # Tokens & cost
    tot_in = sum(r.input_tokens for r in records)
    tot_out = sum(r.output_tokens for r in records)
    tot_th = sum(r.thought_tokens for r in records)
    tot_all = sum(r.total_tokens for r in records)
    syn_in = sum(r.synthesis_input_tokens for r in records)
    syn_out = sum(r.synthesis_output_tokens for r in records)
    syn_th = sum(r.synthesis_thought_tokens for r in records)
    syn_all = sum(r.synthesis_total_tokens for r in records)
    tot_cost = sum((Decimal(r.estimated_cost_usd) for r in records), ZERO)

    # Failure categories and unsupported cases
    failures: dict[str, int] = {}
    for r in records:
        if r.failure_category:
            failures[r.failure_category] = failures.get(r.failure_category, 0) + 1
    unsupported = [
        r.case_id for r in records if r.actual_outcome in {"abstain", "error"}
    ]

    return SystemMetrics(
        system_id=system_id,
        label=SYSTEM_LABELS[system_id],
        model_id=records[0].model_id,
        synthesis_model_id=records[0].synthesis_model_id,
        total_cases=total,
        answerable_cases=len(answerable),
        abstain_expected_cases=len(abstain_expected),
        answered_cases=len(answered),
        abstained_cases=len(abstained),
        error_cases=len(errored),
        field_exact_match_accuracy=q4(field_acc),
        rule_precision=q4(rule_p),
        rule_recall=q4(rule_r),
        rule_f1=q4(rule_f1),
        numerical_exact_match_end_to_end=q4(num_e2e),
        numerical_exact_match_conditional=q4(num_cond),
        end_to_end_accuracy=q4(e2e_acc),
        conditional_accuracy=q4(cond_acc),
        answer_coverage=q4(coverage),
        answerable_coverage=q4(answerable_cov),
        monetary_mae_inr=mae_str,
        source_evidence_precision=q4(ev_prec),
        contract_version_selection_accuracy=q4(ver_acc),
        abstention_accuracy=q4(abs_acc),
        false_positive_rate=q4(fpr),
        false_negative_rate=q4(fnr),
        latency_p50_ms=q2(p50),
        latency_p95_ms=q2(p95),
        synthesis_latency_p50_ms=q2(sp50),
        synthesis_latency_p95_ms=q2(sp95),
        total_input_tokens=tot_in,
        total_output_tokens=tot_out,
        total_thought_tokens=tot_th,
        total_tokens=tot_all,
        synthesis_input_tokens=syn_in,
        synthesis_output_tokens=syn_out,
        synthesis_thought_tokens=syn_th,
        synthesis_total_tokens=syn_all,
        estimated_cost_usd=q6(tot_cost),
        failure_categories=dict(sorted(failures.items())),
        unsupported_cases=unsupported,
    )


def build_evaluation_summary(
    *,
    run_id: str,
    run_timestamp_utc: str,
    dataset_version: str,
    dataset_sha256: str,
    sdk_version: str,
    prompt_version: str,
    extraction_model: str,
    synthesis_model: str,
    records: list[CaseRunRecord],
    compiler_version: str = COMPILER_VERSION,
    evaluation_phase: str = EVALUATION_PHASE,
    previous_baseline_run_id: str | None = PREVIOUS_BASELINE_RUN_ID,
    include_selective_prediction: bool = False,
    bootstrap_resamples: int = 1000,
    bootstrap_seed: int = 20261229,
) -> dict[str, Any]:
    """Build machine-readable `latest_summary.json` matching `/api/evaluation/latest`."""
    system_ids = [s for s in ("A", "B", "C", "D") if any(r.system_id == s for r in records)]
    systems_overall: dict[str, dict[str, Any]] = {}
    splits_out: dict[str, dict[str, dict[str, Any]]] = {"dev": {}, "held_out": {}}
    failure_categories_by_sys: dict[str, dict[str, int]] = {}

    for sid in system_ids:
        sys_recs = [r for r in records if r.system_id == sid]
        m_all = compute_system_metrics(sid, sys_recs)  # type: ignore[arg-type]
        systems_overall[sid] = m_all.model_dump(mode="json")
        failure_categories_by_sys[sid] = m_all.failure_categories

        for sp in ("dev", "held_out"):
            sp_recs = [r for r in sys_recs if r.split == sp]
            if sp_recs:
                splits_out[sp][sid] = compute_system_metrics(sid, sp_recs).model_dump(mode="json")  # type: ignore[arg-type]

    # Collect unique case counts and unsupported case summary
    unique_cases: dict[str, CaseRunRecord] = {}
    for r in records:
        unique_cases.setdefault(r.case_id, r)
    dev_count = sum(1 for r in unique_cases.values() if r.split == "dev")
    ho_count = sum(1 for r in unique_cases.values() if r.split == "held_out")

    unsupported_summary: list[dict[str, Any]] = []
    for cid, sample in sorted(unique_cases.items()):
        abstained_by = sorted(
            r.system_id
            for r in records
            if r.case_id == cid and r.actual_outcome in {"abstain", "error"}
        )
        if abstained_by or sample.expected_outcome == "abstain":
            unsupported_summary.append(
                {
                    "case_id": cid,
                    "split": sample.split,
                    "category": sample.category,
                    "expected_outcome": sample.expected_outcome,
                    "systems_abstained_or_errored": abstained_by,
                }
            )

    summary: dict[str, Any] = {
        "status": "measured",
        "compiler_version": compiler_version,
        "evaluation_phase": evaluation_phase,
        "previous_baseline_run_id": previous_baseline_run_id,
        "research_question": RESEARCH_QUESTION,
        "run_id": run_id,
        "run_timestamp_utc": run_timestamp_utc,
        "dataset_version": dataset_version,
        "dataset_sha256": dataset_sha256,
        "sdk_version": sdk_version,
        "prompt_version": prompt_version,
        "total_cases": len(unique_cases),
        "dev_cases": dev_count,
        "held_out_cases": ho_count,
        "models": {
            "extraction_and_qa": extraction_model,
            "synthesis": synthesis_model,
        },
        "pricing_table": PRICING_TABLE,
        "systems": systems_overall,
        "splits": splits_out,
        "failure_categories": failure_categories_by_sys,
        "unsupported_cases": unsupported_summary,
    }
    if include_selective_prediction and records:
        summary["selective_prediction"] = build_selective_prediction_summary(
            records,
            n_resamples=bootstrap_resamples,
            seed=bootstrap_seed,
            metadata={
                "run_id": run_id,
                "dataset_version": dataset_version,
                "compiler_version": compiler_version,
            },
        )
    return summary


CSV_COLUMNS: tuple[str, ...] = (
    "case_id",
    "split",
    "category",
    "provenance_kind",
    "document_sha256",
    "system_id",
    "model_id",
    "synthesis_model_id",
    "expected_outcome",
    "actual_outcome",
    "outcome_classification",
    "expected_version_id",
    "actual_version_id",
    "version_selection_correct",
    "expected_amount_inr",
    "actual_amount_inr",
    "absolute_error_inr",
    "expected_waived",
    "actual_waived",
    "expected_discrepancy",
    "actual_discrepancy",
    "fields_matched",
    "fields_total",
    "field_exact_match",
    "numerical_exact_match",
    "evidence_verified_count",
    "evidence_total_count",
    "abstention_correct",
    "false_positive",
    "false_negative",
    "failure_category",
    "latency_ms",
    "synthesis_latency_ms",
    "input_tokens",
    "output_tokens",
    "thought_tokens",
    "total_tokens",
    "synthesis_total_tokens",
    "estimated_cost_usd",
    "abstention_reason",
    "run_timestamp_utc",
)


def render_cases_csv(records: list[CaseRunRecord]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(CSV_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    for r in records:
        writer.writerow(r.model_dump(mode="json"))
    return buf.getvalue()


def compute_system_selective_metrics(
    system_id: str,
    records: list[CaseRunRecord],
    *,
    num_bins: int = 10,
    n_resamples: int = 1000,
    seed: int = 20261229,
) -> dict[str, Any]:
    """Compute AURC/E-AURC, calibration (ECE/MCE/Brier), and bootstrap CIs for one system."""
    from eval.selective_prediction import (
        SystemSelectivePredictionBundle,
        compute_aurc_metrics,
        compute_calibration_metrics,
        compute_system_bootstrap_cis,
    )

    bundle = SystemSelectivePredictionBundle(
        system_id=system_id,
        label=SYSTEM_LABELS.get(system_id, f"System {system_id}"),
        aurc_metrics=compute_aurc_metrics(records),
        calibration=compute_calibration_metrics(records, num_bins=num_bins, answered_only=True),
        bootstrap_cis=compute_system_bootstrap_cis(
            records,
            system_id=system_id,
            n_resamples=n_resamples,
            seed=seed,
        ),
    )
    return bundle.model_dump(mode="json")


def build_selective_prediction_summary(
    records: list[CaseRunRecord],
    *,
    pairs: list[tuple[str, str]] | None = None,
    n_resamples: int = 1000,
    seed: int = 20261229,
    num_bins: int = 10,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute multi-system selective prediction, calibration & paired significance summary."""
    from eval.selective_prediction import build_selective_prediction_report

    records_by_system: dict[str, list[CaseRunRecord]] = {}
    for sid in ("A", "B", "C", "D"):
        sys_recs = [r for r in records if r.system_id == sid]
        if sys_recs:
            records_by_system[sid] = sys_recs
    # Preserve any non-standard ablation system_ids if passed as dicts/records
    for r in records:
        if r.system_id not in records_by_system:
            records_by_system[r.system_id] = [x for x in records if x.system_id == r.system_id]

    report = build_selective_prediction_report(
        records_by_system,
        pairs=pairs,
        n_resamples=n_resamples,
        seed=seed,
        num_bins=num_bins,
        metadata=metadata,
    )
    return report.model_dump(mode="json")
