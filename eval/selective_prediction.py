"""Formal Selective Prediction, Calibration & Statistical Significance Metrics.

Publication-grade, exact-Decimal ML research evaluation module for CrashLab AI v3
(Phase 2). Implements:

1. Leakage-free deterministic case confidence derivation (`derive_case_confidence`)
   from observable verification, citation grounding, date provenance, and
   deterministic trace signals (strictly zero gold/label leakage).
2. Risk-Coverage curves, Area Under the Risk-Coverage Curve (AURC), finite-sample
   Oracle AURC, and Excess AURC (E-AURC = AURC - AURC_oracle) following
   Geifman & El-Yaniv (2017) and Geifman, Uziel & El-Yaniv (2019), computed over
   both all cases and answerable cases, with permutation-invariant tied-score
   expected risk handling.
3. Selective Risk at fixed coverage targets (50%, 70%, 80%, 90% — never
   extrapolated beyond `max_coverage`, returning `None` when unreachable) and
   Coverage at fixed risk thresholds (`Coverage@0% Selective Risk`,
   `Coverage@0% FPR`, and `Coverage@<=5% Risk`) evaluated at realizable
   confidence thresholds.
4. Expected Calibration Error (ECE), Maximum Calibration Error (MCE), Brier
   Score, and M-bin reliability tables (`compute_calibration_metrics`).
5. Deterministic paired bootstrap 95% percentile confidence intervals for per-system
   metrics and pairwise differences `Delta(System_X - System_Y)` plus exact
   two-sided binomial McNemar's test with Edwards continuity-corrected chi-square
   (`mcnemar_exact_test`, `compute_paired_significance`).
6. Publication-ready JSON, CSV, and LaTeX `booktabs` ablation table exporters
   (`export_selective_prediction_json`, `export_selective_prediction_csv`,
   `format_latex_ablation_table`).

Uses pure Python standard library (`decimal`, `math`, `random`, `csv`, `json`) +
Pydantic — zero SciPy/NumPy dependency and zero binary float financial math.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas.common import StrictDecimal
from eval.metrics import (
    FOUR_DP,
    ONE,
    SIX_DP,
    SYSTEM_LABELS,
    TWO_DP,
    ZERO,
    CaseRunRecord,
    safe_decimal,
    safe_div,
)

DEFAULT_BOOTSTRAP_RESAMPLES: int = 1000
DEFAULT_BOOTSTRAP_SEED: int = 20261229
DEFAULT_CALIBRATION_BINS: int = 10
DEFAULT_COVERAGE_TARGETS: tuple[Decimal, ...] = (
    Decimal("0.50"),
    Decimal("0.70"),
    Decimal("0.80"),
    Decimal("0.90"),
)
FIVE_PCT = Decimal("0.05")
HUNDRED = Decimal("100")


# ==================== EXACT DECIMAL HELPERS ====================


def _quantize_dec(val: Decimal, quantum: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 28
        return val.quantize(quantum, rounding=ROUND_HALF_UP)


def _q2_dec(val: Decimal) -> Decimal:
    return _quantize_dec(val, TWO_DP)


def _q4_dec(val: Decimal) -> Decimal:
    return _quantize_dec(val, FOUR_DP)


def _q6_dec(val: Decimal) -> Decimal:
    return _quantize_dec(val, SIX_DP)


def _clamp_unit(val: Decimal) -> Decimal:
    if val < ZERO:
        return ZERO
    if val > ONE:
        return ONE
    return val


def _fmt_dec(val: Decimal | None, quantum: Decimal = FOUR_DP) -> str:
    if val is None:
        return ""
    return format(_quantize_dec(val, quantum), "f")


def decimal_quantile(values: Sequence[Decimal], q: Decimal) -> Decimal:
    """Exact Decimal linear-interpolated quantile for q in [0, 1]."""
    if not values:
        return ZERO
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    q_clamped = _clamp_unit(q)
    with localcontext() as ctx:
        ctx.prec = 28
        rank = q_clamped * Decimal(len(ordered) - 1)
        lo_idx = int(rank)
        hi_idx = min(lo_idx + 1, len(ordered) - 1)
        frac = rank - Decimal(lo_idx)
        return ordered[lo_idx] + (ordered[hi_idx] - ordered[lo_idx]) * frac


def _decimal_mean_and_std(values: Sequence[Decimal]) -> tuple[Decimal, Decimal]:
    """Exact Decimal mean and sample standard deviation (ddof=1 when n > 1)."""
    n = len(values)
    if n == 0:
        return ZERO, ZERO
    with localcontext() as ctx:
        ctx.prec = 28
        mean = sum(values, ZERO) / Decimal(n)
        if n == 1:
            return mean, ZERO
        var = sum(((v - mean) * (v - mean) for v in values), ZERO) / Decimal(n - 1)
        return mean, var.sqrt() if var > ZERO else ZERO


# ==================== PYDANTIC DATA MODELS ====================


class SelectiveCaseRecord(BaseModel):
    """Normalized per-case selective prediction record."""

    model_config = ConfigDict(extra="forbid")

    case_id: str | None = None
    system_id: str | None = None
    split: str | None = None
    category: str | None = None
    abstained: bool = False
    is_correct: bool
    e2e_is_correct: bool
    is_false_positive: bool = False
    is_answerable: bool = True
    is_neg_pool: bool = False
    confidence_score: StrictDecimal
    absolute_error_inr: StrictDecimal | None = None


class RiskCoveragePoint(BaseModel):
    """One prefix point on the empirical Risk-Coverage curve."""

    model_config = ConfigDict(extra="forbid")

    prefix_size: int
    confidence_threshold: StrictDecimal
    coverage: StrictDecimal
    selective_risk: StrictDecimal
    fp_risk: StrictDecimal
    is_threshold_boundary: bool = True


class RiskCoverageSubReport(BaseModel):
    """Risk-Coverage curve, AURC, Oracle AURC, E-AURC, and threshold operating points."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["all_cases", "answerable_cases"]
    total_cases: int
    answered_cases: int
    abstained_cases: int
    correct_answered_cases: int
    error_answered_cases: int
    false_positive_answered_cases: int

    max_coverage: StrictDecimal
    operating_coverage: StrictDecimal
    operating_selective_risk: StrictDecimal | None = None
    operating_fp_risk: StrictDecimal | None = None

    aurc: StrictDecimal
    aurc_oracle: StrictDecimal
    e_aurc: StrictDecimal
    aurc_normalized: StrictDecimal | None = None
    aurc_oracle_normalized: StrictDecimal | None = None
    e_aurc_normalized: StrictDecimal | None = None

    risk_at_coverage: dict[str, StrictDecimal | None] = Field(default_factory=dict)
    fp_risk_at_coverage: dict[str, StrictDecimal | None] = Field(default_factory=dict)
    coverage_at_zero_risk: StrictDecimal
    coverage_at_zero_fpr: StrictDecimal
    coverage_at_risk_5pct: StrictDecimal

    curve: list[RiskCoveragePoint] = Field(default_factory=list)

    def curve_tuples(self) -> list[tuple[Decimal, Decimal, Decimal]]:
        """Return empirical curve as `[(coverage, selective_risk, fp_risk), ...]`."""
        return [(p.coverage, p.selective_risk, p.fp_risk) for p in self.curve]


class AURCMetricsReport(BaseModel):
    """Full selective prediction Risk-Coverage report across all & answerable cases."""

    model_config = ConfigDict(extra="forbid")

    # Top-level fields mirror `all_cases` for ergonomic direct access.
    total_cases: int
    answered_cases: int
    abstained_cases: int
    max_coverage: StrictDecimal
    operating_coverage: StrictDecimal
    operating_selective_risk: StrictDecimal | None = None
    operating_fp_risk: StrictDecimal | None = None

    aurc: StrictDecimal
    aurc_oracle: StrictDecimal
    e_aurc: StrictDecimal
    aurc_normalized: StrictDecimal | None = None
    aurc_oracle_normalized: StrictDecimal | None = None
    e_aurc_normalized: StrictDecimal | None = None

    risk_at_coverage: dict[str, StrictDecimal | None] = Field(default_factory=dict)
    fp_risk_at_coverage: dict[str, StrictDecimal | None] = Field(default_factory=dict)
    coverage_at_zero_risk: StrictDecimal
    coverage_at_zero_fpr: StrictDecimal
    coverage_at_risk_5pct: StrictDecimal
    curve: list[RiskCoveragePoint] = Field(default_factory=list)

    all_cases: RiskCoverageSubReport
    answerable_cases: RiskCoverageSubReport

    def curve_tuples(self) -> list[tuple[Decimal, Decimal, Decimal]]:
        """Return all-cases empirical curve as `[(coverage, selective_risk, fp_risk), ...]`."""
        return self.all_cases.curve_tuples()


class ReliabilityBin(BaseModel):
    """One equal-width bin in an M-bin reliability diagram."""

    model_config = ConfigDict(extra="forbid")

    bin_index: int
    bin_lower: StrictDecimal
    bin_upper: StrictDecimal
    count: int
    mean_confidence: StrictDecimal | None = None
    empirical_accuracy: StrictDecimal | None = None
    abs_gap: StrictDecimal | None = None


class CalibrationReport(BaseModel):
    """Calibration metrics (ECE, MCE, Brier Score) and M-bin reliability table."""

    model_config = ConfigDict(extra="forbid")

    answered_only: bool
    num_samples: int
    total_records: int
    num_bins: int
    ece: StrictDecimal
    mce: StrictDecimal
    brier_score: StrictDecimal
    mean_confidence: StrictDecimal | None = None
    empirical_accuracy: StrictDecimal | None = None
    bins: list[ReliabilityBin] = Field(default_factory=list)


class BootstrapMetricCI(BaseModel):
    """Percentile bootstrap confidence interval for a single scalar metric."""

    model_config = ConfigDict(extra="forbid")

    metric_name: str
    point_estimate: StrictDecimal | None = None
    ci_lower: StrictDecimal | None = None
    ci_upper: StrictDecimal | None = None
    bootstrap_mean: StrictDecimal | None = None
    bootstrap_std: StrictDecimal | None = None
    n_resamples: int
    valid_resamples: int
    confidence_level: StrictDecimal
    excludes_zero: bool | None = None


class SystemBootstrapCIs(BaseModel):
    """Bootstrap 95% CIs across the six core evaluation metrics."""

    model_config = ConfigDict(extra="forbid")

    subject: str
    num_cases: int
    n_resamples: int
    seed: int
    confidence_level: StrictDecimal
    end_to_end_accuracy: BootstrapMetricCI
    conditional_accuracy: BootstrapMetricCI
    answerable_coverage: BootstrapMetricCI
    false_positive_rate: BootstrapMetricCI
    aurc: BootstrapMetricCI
    monetary_mae_inr: BootstrapMetricCI


class McNemarTestResult(BaseModel):
    """Exact two-sided binomial McNemar's test + continuity-corrected chi-square."""

    model_config = ConfigDict(extra="forbid")

    total_cases: int
    n11: int
    n10: int
    n01: int
    n00: int
    discordant_pairs: int
    accuracy_a: StrictDecimal
    accuracy_b: StrictDecimal
    accuracy_delta: StrictDecimal
    p_value_exact: StrictDecimal
    chi2_continuity_corrected: StrictDecimal | None = None
    significant_at_0_05: bool
    significant_at_0_01: bool


class PairedSignificanceReport(BaseModel):
    """Paired bootstrap 95% CIs + exact McNemar's test for System X vs System Y."""

    model_config = ConfigDict(extra="forbid")

    system_x_id: str
    system_y_id: str
    num_paired_cases: int
    n_resamples: int
    seed: int
    confidence_level: StrictDecimal
    system_x_cis: SystemBootstrapCIs
    system_y_cis: SystemBootstrapCIs
    delta_cis: SystemBootstrapCIs
    mcnemar_e2e: McNemarTestResult
    mcnemar_answerable: McNemarTestResult


class SystemSelectivePredictionBundle(BaseModel):
    """Complete selective prediction, calibration, and bootstrap CI bundle for one system."""

    model_config = ConfigDict(extra="forbid")

    system_id: str
    label: str
    aurc_metrics: AURCMetricsReport
    calibration: CalibrationReport
    bootstrap_cis: SystemBootstrapCIs


class SelectivePredictionReport(BaseModel):
    """Multi-system publication-ready selective prediction & significance report."""

    model_config = ConfigDict(extra="forbid")

    n_resamples: int
    seed: int
    num_bins: int
    confidence_level: StrictDecimal
    metadata: dict[str, Any] = Field(default_factory=dict)
    systems: dict[str, SystemSelectivePredictionBundle] = Field(default_factory=dict)
    pairwise_significance: dict[str, PairedSignificanceReport] = Field(default_factory=dict)


# ==================== 1. LEAKAGE-FREE CONFIDENCE DERIVATION ====================


def _extract_attr_or_key(record: Any, name: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def _find_eval_result_payload(safe_raw_output: Any) -> Mapping[str, Any]:
    """Locate inference-time `eval_result` inside `safe_raw_output` (Systems B/C/D)."""
    if not isinstance(safe_raw_output, Mapping):
        return {}
    if isinstance(safe_raw_output.get("eval_result"), Mapping):
        return safe_raw_output["eval_result"]
    det_c = safe_raw_output.get("deterministic_c")
    if isinstance(det_c, Mapping) and isinstance(det_c.get("eval_result"), Mapping):
        return det_c["eval_result"]
    return {}


def _inspect_compiled_verification(
    compiled_rule_schemas: Any,
    *,
    executed_rule_id: str | None,
    actual_rule_type: str | None,
) -> tuple[bool, bool, bool, str | None, bool]:
    """Inspect observable compiled verification metadata without touching labels.

    Returns:
        (has_verified_rule, has_blocking_conflict, has_nonblocking_warning,
         effective_date_source, has_explicit_effective_from)
    """
    if not isinstance(compiled_rule_schemas, Sequence) or isinstance(compiled_rule_schemas, (str, bytes)):
        return False, False, False, None, False

    has_verified = False
    has_blocking_conflict = False
    has_nonblocking_warning = False
    date_source: str | None = None
    has_explicit_ef = False

    matched_rules: list[Mapping[str, Any]] = []
    fallback_verified_rules: list[Mapping[str, Any]] = []

    for doc_entry in compiled_rule_schemas:
        if not isinstance(doc_entry, Mapping):
            continue
        for cf in doc_entry.get("conflicting_clauses") or []:
            if isinstance(cf, Mapping):
                if cf.get("is_blocking", True) or cf.get("conflict_severity") == "blocking_rule_conflict":
                    has_blocking_conflict = True
                else:
                    has_nonblocking_warning = True

        for vr in doc_entry.get("rules") or []:
            if not isinstance(vr, Mapping):
                continue
            v_status = str(vr.get("verification_status") or "")
            if v_status != "verified_textual_structural":
                continue
            rule_obj = vr.get("rule")
            if not isinstance(rule_obj, Mapping):
                continue
            r_id = rule_obj.get("rule_id")
            r_type = rule_obj.get("rule_type")
            if executed_rule_id and r_id == executed_rule_id:
                matched_rules.append(rule_obj)
            elif actual_rule_type and r_type == actual_rule_type:
                fallback_verified_rules.append(rule_obj)

    chosen_rules = matched_rules or fallback_verified_rules
    if chosen_rules:
        has_verified = True
        r0 = chosen_rules[0]
        eff = r0.get("effective_dates")
        if isinstance(eff, Mapping):
            if eff.get("effective_from"):
                has_explicit_ef = True
            src = eff.get("effective_date_source")
            if isinstance(src, str) and src.strip():
                date_source = src.strip()

    return has_verified, has_blocking_conflict, has_nonblocking_warning, date_source, has_explicit_ef


def derive_case_confidence(
    case_record: SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any],
) -> Decimal:
    """Deterministically map observable verification & grounding signals to `[0, 1]`.

    STRICT ZERO-LEAKAGE GUARANTEE:
    Never inspects gold/label fields (`expected_*`, `outcome_classification`,
    `version_selection_correct`, `absolute_error_inr`, `fields_matched`,
    `rule_tp/fp/fn`, `numerical_exact_match`, `abstention_correct`,
    `false_positive`, `false_negative`, `failure_category`).

    If `case_record` already supplies an explicit `confidence_score`, that value
    is clamped to `[0, 1]` and returned as a 4-decimal exact `Decimal`.
    """
    explicit_conf = _extract_attr_or_key(case_record, "confidence_score", None)
    if explicit_conf is not None:
        parsed = safe_decimal(explicit_conf)
        if parsed is None:
            raise ValueError(f"Invalid confidence_score: {explicit_conf!r}")
        return _q4_dec(_clamp_unit(parsed))

    actual_outcome_raw = _extract_attr_or_key(case_record, "actual_outcome", None)
    abstained_flag = _extract_attr_or_key(case_record, "abstained", None)
    if actual_outcome_raw is None:
        actual_outcome = "abstain" if bool(abstained_flag) else "computed"
    else:
        actual_outcome = str(actual_outcome_raw).strip().lower()

    if actual_outcome == "error":
        return _q4_dec(ZERO)

    ev_ver = int(_extract_attr_or_key(case_record, "evidence_verified_count", 0) or 0)
    ev_tot = int(_extract_attr_or_key(case_record, "evidence_total_count", 0) or 0)
    verified_citations = _extract_attr_or_key(case_record, "verified_citations", None) or []
    compiled_schemas = _extract_attr_or_key(case_record, "compiled_rule_schemas", None) or []
    decimal_trace = _extract_attr_or_key(case_record, "decimal_calculation_trace", None) or []
    validation_failures = _extract_attr_or_key(case_record, "validation_failures", None) or []
    actual_version_id = _extract_attr_or_key(case_record, "actual_version_id", None)
    safe_raw_output = _extract_attr_or_key(case_record, "safe_raw_output", None) or {}

    eval_result = _find_eval_result_payload(safe_raw_output)
    executed_rule_id = eval_result.get("rule_id") if isinstance(eval_result, Mapping) else None
    actual_rule_type = eval_result.get("rule_type") if isinstance(eval_result, Mapping) else None
    if not actual_rule_type and isinstance(safe_raw_output, Mapping):
        resp = safe_raw_output.get("response")
        if isinstance(resp, Mapping):
            actual_rule_type = resp.get("rule_type")

    (
        has_verified_rule,
        has_blocking_conflict,
        has_nonblocking_warning,
        date_source,
        has_explicit_ef,
    ) = _inspect_compiled_verification(
        compiled_schemas,
        executed_rule_id=str(executed_rule_id) if executed_rule_id else None,
        actual_rule_type=str(actual_rule_type) if actual_rule_type else None,
    )

    if any("CONFLICTING_CLAUSES" in str(vf) for vf in validation_failures):
        has_blocking_conflict = True

    # Abstained predictions did not pass the operating threshold -> low answering confidence [0.00, 0.20].
    if actual_outcome != "computed":
        score = Decimal("0.0500")
        if ev_ver > 0 or (isinstance(verified_citations, Sequence) and len(verified_citations) > 0):
            score += Decimal("0.0500")
        if has_verified_rule and not has_blocking_conflict:
            score += Decimal("0.0500")
        if has_blocking_conflict:
            score -= Decimal("0.0500")
        return _q4_dec(_clamp_unit(min(score, Decimal("0.2000"))))

    # ---- Computed (answered) prediction: 5 orthogonal observable components summing to <= 1.00 ----
    with localcontext() as ctx:
        ctx.prec = 28

        # 1. Citation Grounding (max 0.30)
        any_approx = False
        if isinstance(verified_citations, Sequence) and not isinstance(verified_citations, (str, bytes)):
            any_approx = any(
                isinstance(c, Mapping) and bool(c.get("is_approximate_match"))
                for c in verified_citations
            )
        if ev_tot > 0:
            cit_ratio = _clamp_unit(Decimal(ev_ver) / Decimal(ev_tot))
            cit_weight = Decimal("0.24") if any_approx else Decimal("0.30")
            cit_score = cit_ratio * cit_weight
        elif isinstance(verified_citations, Sequence) and len(verified_citations) > 0:
            cit_score = Decimal("0.22") if any_approx else Decimal("0.28")
        else:
            cit_score = ZERO

        # 2. Evidence Verifier & Conflict Check (max 0.25)
        if has_verified_rule:
            if has_blocking_conflict:
                ver_score = ZERO
            elif has_nonblocking_warning:
                ver_score = Decimal("0.21")
            else:
                ver_score = Decimal("0.25")
        elif actual_version_id:
            ver_score = Decimal("0.10")
        else:
            ver_score = ZERO

        # 3. Date Provenance & Version Matching (max 0.20)
        as_of_checked = bool(eval_result.get("as_of_date")) if isinstance(eval_result, Mapping) else False
        direct_ef: str | None = None
        if isinstance(safe_raw_output, Mapping):
            resp = safe_raw_output.get("response")
            if isinstance(resp, Mapping):
                raw_ef = resp.get("extracted_effective_from")
                if isinstance(raw_ef, str) and raw_ef.strip():
                    direct_ef = raw_ef.strip()

        if as_of_checked and has_explicit_ef:
            if date_source == "document_header":
                date_score = Decimal("0.15")
            elif date_source == "table_footer":
                date_score = Decimal("0.18")
            else:
                date_score = Decimal("0.20")
        elif as_of_checked:
            date_score = Decimal("0.18")
        elif has_explicit_ef:
            date_score = Decimal("0.12")
        elif direct_ef is not None:
            date_score = Decimal("0.12")
        else:
            date_score = Decimal("0.02")

        # 4. Deterministic Decimal Execution Trace (max 0.15)
        eval_trace = eval_result.get("trace") if isinstance(eval_result, Mapping) else None
        has_det_trace = (
            (isinstance(decimal_trace, Sequence) and not isinstance(decimal_trace, (str, bytes)) and len(decimal_trace) > 0)
            or (isinstance(eval_trace, Sequence) and not isinstance(eval_trace, (str, bytes)) and len(eval_trace) > 0)
        )
        trace_score = Decimal("0.15") if has_det_trace else Decimal("0.05")

        # 5. Model Confidence / Validation Cleanliness (max 0.10)
        raw_model_conf = _extract_attr_or_key(case_record, "model_confidence", None)
        if raw_model_conf is None and isinstance(safe_raw_output, Mapping):
            raw_model_conf = safe_raw_output.get("model_confidence")
            if raw_model_conf is None and isinstance(safe_raw_output.get("response"), Mapping):
                raw_model_conf = safe_raw_output["response"].get("model_confidence")

        parsed_mc = safe_decimal(raw_model_conf) if raw_model_conf is not None else None
        clean_base = Decimal("0.10") * _clamp_unit(parsed_mc) if parsed_mc is not None else Decimal("0.10")

        penalty = ZERO
        sibling_penalty = ZERO
        exec_rid_str = str(executed_rule_id) if executed_rule_id else None
        for vf in validation_failures:
            vfs = str(vf)
            if any(
                sev in vfs
                for sev in (
                    "citation_not_found",
                    "citation_unknown_doc",
                    "CONFLICTING_CLAUSES",
                    "ambiguous_version_overlap",
                    "api_or_schema_error",
                )
            ):
                penalty += Decimal("0.04")
            elif exec_rid_str is not None and ":" in vfs:
                # Format from verifier: "<doc_id>:<raw_rule_id>:<issue_code>"
                parts = vfs.split(":", 2)
                if len(parts) == 3 and parts[1] != exec_rid_str:
                    sibling_penalty += Decimal("0.005")
                else:
                    penalty += Decimal("0.02")
            else:
                penalty += Decimal("0.015")
        penalty += min(sibling_penalty, Decimal("0.02"))
        clean_score = max(ZERO, clean_base - penalty)

        total = cit_score + ver_score + date_score + trace_score + clean_score
        return _q4_dec(_clamp_unit(total))


def to_selective_case_record(
    record: SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any],
) -> SelectiveCaseRecord:
    """Normalize a `SelectiveCaseRecord`, `CaseRunRecord`, or raw dict."""
    if isinstance(record, SelectiveCaseRecord):
        return record

    if isinstance(record, CaseRunRecord):
        abstained = record.actual_outcome != "computed"
        is_answerable = record.expected_outcome == "computed"
        is_correct = (not abstained) and (record.outcome_classification == "correct")
        e2e_correct = record.outcome_classification in {"correct", "abstained_correctly"}
        is_neg_pool = (record.expected_outcome == "abstain") or (record.expected_discrepancy is False)
        abs_err = safe_decimal(record.absolute_error_inr) if is_answerable else None
        return SelectiveCaseRecord(
            case_id=record.case_id,
            system_id=record.system_id,
            split=record.split,
            category=record.category,
            abstained=abstained,
            is_correct=is_correct,
            e2e_is_correct=e2e_correct,
            is_false_positive=bool(record.false_positive),
            is_answerable=is_answerable,
            is_neg_pool=is_neg_pool,
            confidence_score=derive_case_confidence(record),
            absolute_error_inr=abs_err,
        )

    if isinstance(record, Mapping):
        # Detect CaseRunRecord-shaped JSON dict (e.g. from eval/results/latest_runs.json)
        if "actual_outcome" in record and "outcome_classification" in record:
            act_out = str(record["actual_outcome"]).strip().lower()
            exp_out = str(record.get("expected_outcome", "computed")).strip().lower()
            oc = str(record["outcome_classification"]).strip().lower()
            abstained = act_out != "computed"
            is_answerable = exp_out == "computed"
            is_correct = (not abstained) and (oc == "correct")
            e2e_correct = oc in {"correct", "abstained_correctly"}
            exp_disc = record.get("expected_discrepancy")
            is_neg_pool = (exp_out == "abstain") or (exp_disc is False)
            abs_err = safe_decimal(record.get("absolute_error_inr")) if is_answerable else None
            return SelectiveCaseRecord(
                case_id=str(record["case_id"]) if record.get("case_id") is not None else None,
                system_id=str(record["system_id"]) if record.get("system_id") is not None else None,
                split=str(record["split"]) if record.get("split") is not None else None,
                category=str(record["category"]) if record.get("category") is not None else None,
                abstained=abstained,
                is_correct=is_correct,
                e2e_is_correct=e2e_correct,
                is_false_positive=bool(record.get("false_positive", False)),
                is_answerable=is_answerable,
                is_neg_pool=is_neg_pool,
                confidence_score=derive_case_confidence(record),
                absolute_error_inr=abs_err,
            )

        # Lightweight selective prediction dict
        abstained = bool(record.get("abstained", False))
        is_correct = bool(record.get("is_correct", False))
        is_fp = bool(record.get("is_false_positive", record.get("false_positive", False)))
        if "is_answerable" in record and record["is_answerable"] is not None:
            is_answerable = bool(record["is_answerable"])
        elif "expected_outcome" in record and record["expected_outcome"] is not None:
            is_answerable = str(record["expected_outcome"]).strip().lower() == "computed"
        else:
            is_answerable = True

        if "e2e_is_correct" in record and record["e2e_is_correct"] is not None:
            e2e_correct = bool(record["e2e_is_correct"])
        elif abstained:
            e2e_correct = not is_answerable
        else:
            e2e_correct = is_correct

        if "is_neg_pool" in record and record["is_neg_pool"] is not None:
            is_neg_pool = bool(record["is_neg_pool"])
        else:
            is_neg_pool = (not is_answerable) or is_fp

        abs_err = safe_decimal(record.get("absolute_error_inr")) if is_answerable else None
        return SelectiveCaseRecord(
            case_id=str(record["case_id"]) if record.get("case_id") is not None else None,
            system_id=str(record["system_id"]) if record.get("system_id") is not None else None,
            split=str(record["split"]) if record.get("split") is not None else None,
            category=str(record["category"]) if record.get("category") is not None else None,
            abstained=abstained,
            is_correct=is_correct,
            e2e_is_correct=e2e_correct,
            is_false_positive=is_fp,
            is_answerable=is_answerable,
            is_neg_pool=is_neg_pool,
            confidence_score=derive_case_confidence(record),
            absolute_error_inr=abs_err,
        )

    raise TypeError(f"Unsupported case record type: {type(record).__name__}")


# ==================== 2. RISK-COVERAGE CURVE, AURC & E-AURC ====================


def _build_tied_blocks(
    answered: Sequence[SelectiveCaseRecord],
) -> list[tuple[Decimal, int, int, int]]:
    """Group answered cases by descending confidence into `(conf, size, errors, fps)` blocks."""
    buckets: dict[Decimal, list[int]] = {}
    for rec in answered:
        entry = buckets.get(rec.confidence_score)
        err = 0 if rec.is_correct else 1
        fp = 1 if rec.is_false_positive else 0
        if entry is None:
            buckets[rec.confidence_score] = [1, err, fp]
        else:
            entry[0] += 1
            entry[1] += err
            entry[2] += fp

    return [
        (conf, vals[0], vals[1], vals[2])
        for conf, vals in sorted(buckets.items(), key=lambda kv: kv[0], reverse=True)
    ]


def _interpolate_risk_at_coverage(
    risks: Sequence[Decimal],
    total_cases: int,
    target_coverage: Decimal,
) -> Decimal | None:
    """Exact linear-interpolated risk at `target_coverage`; `None` if unreachable."""
    answered_cases = len(risks)
    if total_cases <= 0 or answered_cases <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 28
        max_cov = Decimal(answered_cases) / Decimal(total_cases)
        if max_cov < target_coverage:
            return None
        x = target_coverage * Decimal(total_cases)
        if x <= ONE:
            return risks[0]
        lo_k = int(x)  # 1-indexed floor prefix size
        if lo_k >= answered_cases:
            return risks[answered_cases - 1]
        frac = x - Decimal(lo_k)
        if frac == ZERO:
            return risks[lo_k - 1]
        return risks[lo_k - 1] + frac * (risks[lo_k] - risks[lo_k - 1])


def _compute_aurc_subreport(
    records: Sequence[SelectiveCaseRecord],
    *,
    scope: Literal["all_cases", "answerable_cases"],
    coverage_targets: Sequence[Decimal] = DEFAULT_COVERAGE_TARGETS,
) -> RiskCoverageSubReport:
    """Compute exact Risk-Coverage curve, AURC, Oracle AURC, E-AURC, and operating points."""
    total_n = len(records)
    answered = [r for r in records if not r.abstained]
    k_total = len(answered)
    abstained_n = total_n - k_total

    target_keys = [format(_q2_dec(t), "f") for t in coverage_targets]

    if total_n == 0 or k_total == 0:
        return RiskCoverageSubReport(
            scope=scope,
            total_cases=total_n,
            answered_cases=0,
            abstained_cases=abstained_n,
            correct_answered_cases=0,
            error_answered_cases=0,
            false_positive_answered_cases=0,
            max_coverage=_q4_dec(ZERO),
            operating_coverage=_q4_dec(ZERO),
            operating_selective_risk=None,
            operating_fp_risk=None,
            aurc=_q6_dec(ZERO),
            aurc_oracle=_q6_dec(ZERO),
            e_aurc=_q6_dec(ZERO),
            aurc_normalized=None,
            aurc_oracle_normalized=None,
            e_aurc_normalized=None,
            risk_at_coverage={key: None for key in target_keys},
            fp_risk_at_coverage={key: None for key in target_keys},
            coverage_at_zero_risk=_q4_dec(ZERO),
            coverage_at_zero_fpr=_q4_dec(ZERO),
            coverage_at_risk_5pct=_q4_dec(ZERO),
            curve=[],
        )

    blocks = _build_tied_blocks(answered)
    total_errors = sum(err for _, _, err, _ in blocks)
    total_fps = sum(fp for _, _, _, fp in blocks)
    total_correct = k_total - total_errors

    with localcontext() as ctx:
        ctx.prec = 28
        n_dec = Decimal(total_n)
        k_dec = Decimal(k_total)

        raw_sel_risks: list[Decimal] = []
        raw_fp_risks: list[Decimal] = []
        curve_points: list[RiskCoveragePoint] = []

        cum_err = ZERO
        cum_fp = ZERO
        prefix_idx = 0

        cov_zero_risk = ZERO
        cov_zero_fpr = ZERO
        cov_risk_5pct = ZERO

        for conf, block_size, block_errs, block_fps in blocks:
            err_per_item = Decimal(block_errs) / Decimal(block_size)
            fp_per_item = Decimal(block_fps) / Decimal(block_size)
            for pos in range(block_size):
                prefix_idx += 1
                is_boundary = pos == (block_size - 1)
                cum_err += err_per_item
                cum_fp += fp_per_item
                # Snap exact integer sums at every tied-block boundary to avoid 1e-28 drift
                if is_boundary:
                    cum_err = Decimal(int(cum_err.to_integral_value(rounding=ROUND_HALF_UP)))
                    cum_fp = Decimal(int(cum_fp.to_integral_value(rounding=ROUND_HALF_UP)))

                p_dec = Decimal(prefix_idx)
                cov = p_dec / n_dec
                sel_risk = cum_err / p_dec
                fp_risk = cum_fp / p_dec

                raw_sel_risks.append(sel_risk)
                raw_fp_risks.append(fp_risk)
                curve_points.append(
                    RiskCoveragePoint(
                        prefix_size=prefix_idx,
                        confidence_threshold=_q4_dec(conf),
                        coverage=_q4_dec(cov),
                        selective_risk=_q4_dec(sel_risk),
                        fp_risk=_q4_dec(fp_risk),
                        is_threshold_boundary=is_boundary,
                    )
                )

                # Realizable threshold operating points are evaluated at unique confidence boundaries.
                if is_boundary:
                    if sel_risk == ZERO:
                        cov_zero_risk = cov
                    if fp_risk == ZERO:
                        cov_zero_fpr = cov
                    if sel_risk <= FIVE_PCT:
                        cov_risk_5pct = cov

        # Stepwise Geifman & El-Yaniv (2017) integration over answered prefixes:
        # AURC = (1 / N) * sum_{k=1}^{K} r_k   (area on [0, K/N])
        sum_risks = sum(raw_sel_risks, ZERO)
        aurc_raw = sum_risks / n_dec
        aurc_norm_raw = sum_risks / k_dec

        # Exact finite-sample Oracle AURC: all `total_correct` answered cases ranked first,
        # followed by `total_errors` incorrect answered cases.
        oracle_sum = ZERO
        for k in range(total_correct + 1, k_total + 1):
            oracle_sum += Decimal(k - total_correct) / Decimal(k)
        aurc_oracle_raw = oracle_sum / n_dec
        aurc_oracle_norm_raw = oracle_sum / k_dec

        e_aurc_raw = max(ZERO, aurc_raw - aurc_oracle_raw)
        e_aurc_norm_raw = max(ZERO, aurc_norm_raw - aurc_oracle_norm_raw)

        max_cov = k_dec / n_dec
        op_sel_risk = Decimal(total_errors) / k_dec
        op_fp_risk = Decimal(total_fps) / k_dec

        risk_at_cov: dict[str, StrictDecimal | None] = {}
        fp_risk_at_cov: dict[str, StrictDecimal | None] = {}
        for tgt, key in zip(coverage_targets, target_keys):
            r_val = _interpolate_risk_at_coverage(raw_sel_risks, total_n, tgt)
            fp_val = _interpolate_risk_at_coverage(raw_fp_risks, total_n, tgt)
            risk_at_cov[key] = _q4_dec(r_val) if r_val is not None else None
            fp_risk_at_cov[key] = _q4_dec(fp_val) if fp_val is not None else None

    return RiskCoverageSubReport(
        scope=scope,
        total_cases=total_n,
        answered_cases=k_total,
        abstained_cases=abstained_n,
        correct_answered_cases=total_correct,
        error_answered_cases=total_errors,
        false_positive_answered_cases=total_fps,
        max_coverage=_q4_dec(max_cov),
        operating_coverage=_q4_dec(max_cov),
        operating_selective_risk=_q4_dec(op_sel_risk),
        operating_fp_risk=_q4_dec(op_fp_risk),
        aurc=_q6_dec(aurc_raw),
        aurc_oracle=_q6_dec(aurc_oracle_raw),
        e_aurc=_q6_dec(e_aurc_raw),
        aurc_normalized=_q6_dec(aurc_norm_raw),
        aurc_oracle_normalized=_q6_dec(aurc_oracle_norm_raw),
        e_aurc_normalized=_q6_dec(e_aurc_norm_raw),
        risk_at_coverage=risk_at_cov,
        fp_risk_at_coverage=fp_risk_at_cov,
        coverage_at_zero_risk=_q4_dec(cov_zero_risk),
        coverage_at_zero_fpr=_q4_dec(cov_zero_fpr),
        coverage_at_risk_5pct=_q4_dec(cov_risk_5pct),
        curve=curve_points,
    )


def compute_aurc_metrics(
    records: Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]],
    *,
    coverage_targets: Sequence[Decimal] = DEFAULT_COVERAGE_TARGETS,
) -> AURCMetricsReport:
    """Compute Risk-Coverage curve, AURC, Oracle AURC, E-AURC, and operating points.

    Computes both `all_cases` and `answerable_cases` sub-reports; top-level
    attributes mirror `all_cases` for convenience.
    """
    normalized = [to_selective_case_record(r) for r in records]
    all_sub = _compute_aurc_subreport(
        normalized,
        scope="all_cases",
        coverage_targets=coverage_targets,
    )
    ans_records = [r for r in normalized if r.is_answerable]
    ans_sub = _compute_aurc_subreport(
        ans_records,
        scope="answerable_cases",
        coverage_targets=coverage_targets,
    )

    return AURCMetricsReport(
        total_cases=all_sub.total_cases,
        answered_cases=all_sub.answered_cases,
        abstained_cases=all_sub.abstained_cases,
        max_coverage=all_sub.max_coverage,
        operating_coverage=all_sub.operating_coverage,
        operating_selective_risk=all_sub.operating_selective_risk,
        operating_fp_risk=all_sub.operating_fp_risk,
        aurc=all_sub.aurc,
        aurc_oracle=all_sub.aurc_oracle,
        e_aurc=all_sub.e_aurc,
        aurc_normalized=all_sub.aurc_normalized,
        aurc_oracle_normalized=all_sub.aurc_oracle_normalized,
        e_aurc_normalized=all_sub.e_aurc_normalized,
        risk_at_coverage=dict(all_sub.risk_at_coverage),
        fp_risk_at_coverage=dict(all_sub.fp_risk_at_coverage),
        coverage_at_zero_risk=all_sub.coverage_at_zero_risk,
        coverage_at_zero_fpr=all_sub.coverage_at_zero_fpr,
        coverage_at_risk_5pct=all_sub.coverage_at_risk_5pct,
        curve=list(all_sub.curve),
        all_cases=all_sub,
        answerable_cases=ans_sub,
    )


# ==================== 3. CALIBRATION METRICS (ECE, MCE, BRIER) ====================


def compute_calibration_metrics(
    records: Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]],
    *,
    num_bins: int = DEFAULT_CALIBRATION_BINS,
    answered_only: bool = True,
) -> CalibrationReport:
    """Compute ECE, MCE, Brier Score, and an M-bin equal-width reliability table.

    Equal-width bins partition `[0, 1]` into `[m/M, (m+1)/M)` for `m < M-1`
    and `[(M-1)/M, 1.0]` for `m == M-1`.

    When `answered_only=True` (default), calibration is evaluated over answered
    cases (`not abstained`), comparing answering confidence against empirical
    answer correctness.
    """
    if num_bins <= 0:
        raise ValueError(f"num_bins must be positive, got {num_bins}")

    normalized = [to_selective_case_record(r) for r in records]
    selected = [r for r in normalized if not r.abstained] if answered_only else normalized
    n = len(selected)
    m_dec = Decimal(num_bins)

    bucket_confs: list[list[Decimal]] = [[] for _ in range(num_bins)]
    bucket_corrs: list[list[Decimal]] = [[] for _ in range(num_bins)]

    with localcontext() as ctx:
        ctx.prec = 28
        brier_sum = ZERO
        all_conf_sum = ZERO
        all_corr_sum = ZERO

        for rec in selected:
            p = _clamp_unit(rec.confidence_score)
            y = ONE if rec.is_correct else ZERO
            brier_sum += (p - y) * (p - y)
            all_conf_sum += p
            all_corr_sum += y

            bin_idx = min(int(p * m_dec), num_bins - 1)
            bucket_confs[bin_idx].append(p)
            bucket_corrs[bin_idx].append(y)

        ece_raw = ZERO
        mce_raw = ZERO
        bins_out: list[ReliabilityBin] = []

        for idx in range(num_bins):
            b_lo = Decimal(idx) / m_dec
            b_hi = Decimal(idx + 1) / m_dec
            cnt = len(bucket_confs[idx])
            if cnt == 0:
                bins_out.append(
                    ReliabilityBin(
                        bin_index=idx,
                        bin_lower=_q4_dec(b_lo),
                        bin_upper=_q4_dec(b_hi),
                        count=0,
                        mean_confidence=None,
                        empirical_accuracy=None,
                        abs_gap=None,
                    )
                )
            else:
                cnt_dec = Decimal(cnt)
                mean_c = sum(bucket_confs[idx], ZERO) / cnt_dec
                emp_acc = sum(bucket_corrs[idx], ZERO) / cnt_dec
                gap = abs(emp_acc - mean_c)
                ece_raw += (cnt_dec / Decimal(n)) * gap
                if gap > mce_raw:
                    mce_raw = gap
                bins_out.append(
                    ReliabilityBin(
                        bin_index=idx,
                        bin_lower=_q4_dec(b_lo),
                        bin_upper=_q4_dec(b_hi),
                        count=cnt,
                        mean_confidence=_q4_dec(mean_c),
                        empirical_accuracy=_q4_dec(emp_acc),
                        abs_gap=_q4_dec(gap),
                    )
                )

        if n > 0:
            n_dec = Decimal(n)
            brier_raw = brier_sum / n_dec
            overall_conf: Decimal | None = _q4_dec(all_conf_sum / n_dec)
            overall_acc: Decimal | None = _q4_dec(all_corr_sum / n_dec)
        else:
            brier_raw = ZERO
            overall_conf = None
            overall_acc = None

    return CalibrationReport(
        answered_only=answered_only,
        num_samples=n,
        total_records=len(normalized),
        num_bins=num_bins,
        ece=_q4_dec(ece_raw),
        mce=_q4_dec(mce_raw),
        brier_score=_q4_dec(brier_raw),
        mean_confidence=overall_conf,
        empirical_accuracy=overall_acc,
        bins=bins_out,
    )


# ==================== 4. EXACT MCNEMAR'S TEST & PAIRED BOOTSTRAP ====================


def mcnemar_exact_test(
    correct_a: Sequence[bool],
    correct_b: Sequence[bool],
) -> McNemarTestResult:
    """Exact two-sided binomial McNemar's test + continuity-corrected chi-square.

    Given paired binary outcomes `(correct_a, correct_b)` across `N` cases:
      - `n11`: both A and B correct
      - `n10` (`b`): A correct, B incorrect
      - `n01` (`c`): A incorrect, B correct
      - `n00`: both A and B incorrect

    Computes the exact two-sided binomial p-value under `Binomial(b + c, 0.5)`
    using exact integer `math.comb` tail sums (returning `1` when `b + c == 0`),
    alongside Edwards' continuity-corrected chi-square statistic
    `(max(0, |b - c| - 1))^2 / (b + c)` when `b + c > 0`.
    """
    if len(correct_a) != len(correct_b):
        raise ValueError(
            f"Paired sequences must have equal length, got {len(correct_a)} vs {len(correct_b)}"
        )

    n_total = len(correct_a)
    n11 = 0
    n10 = 0
    n01 = 0
    n00 = 0
    for a_val, b_val in zip(correct_a, correct_b):
        a_ok = bool(a_val)
        b_ok = bool(b_val)
        if a_ok and b_ok:
            n11 += 1
        elif a_ok and not b_ok:
            n10 += 1
        elif not a_ok and b_ok:
            n01 += 1
        else:
            n00 += 1

    discordant = n10 + n01
    with localcontext() as ctx:
        ctx.prec = 28
        if n_total > 0:
            acc_a = Decimal(n11 + n10) / Decimal(n_total)
            acc_b = Decimal(n11 + n01) / Decimal(n_total)
            acc_delta = Decimal(n10 - n01) / Decimal(n_total)
        else:
            acc_a = ZERO
            acc_b = ZERO
            acc_delta = ZERO

        if discordant == 0:
            p_exact = ONE
            chi2_cc: Decimal | None = None
        else:
            k = min(n10, n01)
            tail_num = 2 * sum(math.comb(discordant, i) for i in range(k + 1))
            denom = 1 << discordant
            if tail_num >= denom:
                p_exact = ONE
            else:
                p_exact = Decimal(tail_num) / Decimal(denom)

            diff_cc = max(0, abs(n10 - n01) - 1)
            chi2_cc = _q6_dec(Decimal(diff_cc * diff_cc) / Decimal(discordant))

    # Preserve exact finite dyadic decimals (e.g. 0.0078125) without truncating them.
    return McNemarTestResult(
        total_cases=n_total,
        n11=n11,
        n10=n10,
        n01=n01,
        n00=n00,
        discordant_pairs=discordant,
        accuracy_a=_q4_dec(acc_a),
        accuracy_b=_q4_dec(acc_b),
        accuracy_delta=_q4_dec(acc_delta),
        p_value_exact=p_exact,
        chi2_continuity_corrected=chi2_cc,
        significant_at_0_05=p_exact < Decimal("0.05"),
        significant_at_0_01=p_exact < Decimal("0.01"),
    )


@dataclass(frozen=True, slots=True)
class _BootItem:
    abstained: bool
    is_correct: bool
    e2e_is_correct: bool
    is_false_positive: bool
    is_answerable: bool
    is_neg_pool: bool
    confidence: Decimal
    abs_err: Decimal | None


_BOOTSTRAP_METRIC_QUANTUMS: dict[str, Decimal] = {
    "end_to_end_accuracy": FOUR_DP,
    "conditional_accuracy": FOUR_DP,
    "answerable_coverage": FOUR_DP,
    "false_positive_rate": FOUR_DP,
    "aurc": SIX_DP,
    "monetary_mae_inr": TWO_DP,
}


def _fast_aurc_decimal(items: Sequence[_BootItem]) -> Decimal:
    """Fast exact-Decimal all-cases AURC for bootstrap replicates (identical to compute_aurc_metrics)."""
    total_n = len(items)
    if total_n == 0:
        return ZERO
    buckets: dict[Decimal, list[int]] = {}
    answered_n = 0
    for it in items:
        if it.abstained:
            continue
        answered_n += 1
        err = 0 if it.is_correct else 1
        entry = buckets.get(it.confidence)
        if entry is None:
            buckets[it.confidence] = [1, err]
        else:
            entry[0] += 1
            entry[1] += err
    if answered_n == 0:
        return ZERO

    with localcontext() as ctx:
        ctx.prec = 28
        sum_risks = ZERO
        cum_err = ZERO
        prefix_idx = 0
        for _conf, vals in sorted(buckets.items(), key=lambda kv: kv[0], reverse=True):
            b_size, b_errs = vals[0], vals[1]
            err_per_item = Decimal(b_errs) / Decimal(b_size)
            for pos in range(b_size):
                prefix_idx += 1
                cum_err += err_per_item
                if pos == b_size - 1:
                    cum_err = Decimal(int(cum_err.to_integral_value(rounding=ROUND_HALF_UP)))
                sum_risks += cum_err / Decimal(prefix_idx)
        return sum_risks / Decimal(total_n)


def _compute_boot_metrics_vector(items: Sequence[_BootItem]) -> dict[str, Decimal | None]:
    """Compute the 6 tracked metrics on one bootstrap sample (exact Decimal)."""
    n_total = len(items)
    if n_total == 0:
        return {k: None for k in _BOOTSTRAP_METRIC_QUANTUMS}

    e2e_ok = 0
    answered = 0
    correct_answered = 0
    answerable = 0
    answered_on_answerable = 0
    neg_pool = 0
    fp_neg = 0
    mae_sum = ZERO
    mae_cnt = 0

    for it in items:
        if it.e2e_is_correct:
            e2e_ok += 1
        if not it.abstained:
            answered += 1
            if it.is_correct:
                correct_answered += 1
        if it.is_answerable:
            answerable += 1
            if not it.abstained:
                answered_on_answerable += 1
            if it.abs_err is not None:
                mae_sum += it.abs_err
                mae_cnt += 1
        if it.is_neg_pool:
            neg_pool += 1
            if it.is_false_positive:
                fp_neg += 1

    with localcontext() as ctx:
        ctx.prec = 28
        e2e_acc: Decimal | None = Decimal(e2e_ok) / Decimal(n_total)
        cond_acc: Decimal | None = (
            Decimal(correct_answered) / Decimal(answered) if answered > 0 else None
        )
        ans_cov: Decimal | None = (
            Decimal(answered_on_answerable) / Decimal(answerable) if answerable > 0 else None
        )
        fpr: Decimal | None = Decimal(fp_neg) / Decimal(neg_pool) if neg_pool > 0 else None
        aurc_val: Decimal | None = _fast_aurc_decimal(items)
        mae_val: Decimal | None = (mae_sum / Decimal(mae_cnt)) if mae_cnt > 0 else None

    return {
        "end_to_end_accuracy": e2e_acc,
        "conditional_accuracy": cond_acc,
        "answerable_coverage": ans_cov,
        "false_positive_rate": fpr,
        "aurc": aurc_val,
        "monetary_mae_inr": mae_val,
    }


def _summarize_bootstrap_ci(
    metric_name: str,
    point_estimate: Decimal | None,
    replicates: Sequence[Decimal],
    *,
    n_resamples: int,
    confidence_level: Decimal,
    is_delta: bool = False,
) -> BootstrapMetricCI:
    quantum = _BOOTSTRAP_METRIC_QUANTUMS[metric_name]
    valid = len(replicates)
    if valid == 0:
        return BootstrapMetricCI(
            metric_name=metric_name,
            point_estimate=_quantize_dec(point_estimate, quantum) if point_estimate is not None else None,
            ci_lower=None,
            ci_upper=None,
            bootstrap_mean=None,
            bootstrap_std=None,
            n_resamples=n_resamples,
            valid_resamples=0,
            confidence_level=_q4_dec(confidence_level),
            excludes_zero=None,
        )

    with localcontext() as ctx:
        ctx.prec = 28
        alpha = ONE - confidence_level
        half_alpha = alpha / Decimal("2")
        lo_raw = decimal_quantile(replicates, half_alpha)
        hi_raw = decimal_quantile(replicates, ONE - half_alpha)
        b_mean, b_std = _decimal_mean_and_std(replicates)

    lo_q = _quantize_dec(lo_raw, quantum)
    hi_q = _quantize_dec(hi_raw, quantum)
    excludes_zero = (lo_raw > ZERO or hi_raw < ZERO) if is_delta else None

    return BootstrapMetricCI(
        metric_name=metric_name,
        point_estimate=_quantize_dec(point_estimate, quantum) if point_estimate is not None else None,
        ci_lower=lo_q,
        ci_upper=hi_q,
        bootstrap_mean=_quantize_dec(b_mean, quantum),
        bootstrap_std=_quantize_dec(b_std, quantum),
        n_resamples=n_resamples,
        valid_resamples=valid,
        confidence_level=_q4_dec(confidence_level),
        excludes_zero=excludes_zero,
    )


def _to_boot_item(rec: SelectiveCaseRecord) -> _BootItem:
    return _BootItem(
        abstained=rec.abstained,
        is_correct=rec.is_correct,
        e2e_is_correct=rec.e2e_is_correct,
        is_false_positive=rec.is_false_positive,
        is_answerable=rec.is_answerable,
        is_neg_pool=rec.is_neg_pool,
        confidence=rec.confidence_score,
        abs_err=rec.absolute_error_inr,
    )


def compute_system_bootstrap_cis(
    records: Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]],
    *,
    system_id: str | None = None,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    confidence_level: Decimal = Decimal("0.95"),
) -> SystemBootstrapCIs:
    """Compute deterministic percentile bootstrap 95% CIs for one system."""
    if n_resamples <= 0:
        raise ValueError(f"n_resamples must be positive, got {n_resamples}")
    if not (ZERO < confidence_level < ONE):
        raise ValueError(f"confidence_level must be in (0, 1), got {confidence_level}")

    norm = [to_selective_case_record(r) for r in records]
    subj = system_id or (norm[0].system_id if norm and norm[0].system_id else "system")
    items = [_to_boot_item(r) for r in norm]
    n_cases = len(items)

    point = _compute_boot_metrics_vector(items)
    reps: dict[str, list[Decimal]] = {k: [] for k in _BOOTSTRAP_METRIC_QUANTUMS}

    if n_cases > 0:
        rng = random.Random(seed)
        for _ in range(n_resamples):
            sample = [items[rng.randrange(n_cases)] for _ in range(n_cases)]
            vec = _compute_boot_metrics_vector(sample)
            for k, val in vec.items():
                if val is not None:
                    reps[k].append(val)

    ci_objs = {
        k: _summarize_bootstrap_ci(
            k,
            point[k],
            reps[k],
            n_resamples=n_resamples,
            confidence_level=confidence_level,
            is_delta=False,
        )
        for k in _BOOTSTRAP_METRIC_QUANTUMS
    }
    return SystemBootstrapCIs(
        subject=subj,
        num_cases=n_cases,
        n_resamples=n_resamples,
        seed=seed,
        confidence_level=_q4_dec(confidence_level),
        **ci_objs,
    )


def _align_paired_records(
    records_x: Sequence[SelectiveCaseRecord],
    records_y: Sequence[SelectiveCaseRecord],
) -> tuple[list[SelectiveCaseRecord], list[SelectiveCaseRecord]]:
    """Align paired records strictly by `case_id` when present, else by position."""
    all_x_have_ids = all(r.case_id is not None for r in records_x)
    all_y_have_ids = all(r.case_id is not None for r in records_y)

    if all_x_have_ids and all_y_have_ids:
        map_x: dict[str, SelectiveCaseRecord] = {}
        for r in records_x:
            assert r.case_id is not None
            if r.case_id in map_x:
                raise ValueError(f"Duplicate case_id in records_x: {r.case_id!r}")
            map_x[r.case_id] = r

        map_y: dict[str, SelectiveCaseRecord] = {}
        for r in records_y:
            assert r.case_id is not None
            if r.case_id in map_y:
                raise ValueError(f"Duplicate case_id in records_y: {r.case_id!r}")
            map_y[r.case_id] = r

        if set(map_x.keys()) != set(map_y.keys()):
            only_x = sorted(set(map_x.keys()) - set(map_y.keys()))
            only_y = sorted(set(map_y.keys()) - set(map_x.keys()))
            raise ValueError(
                f"Paired case_id mismatch between systems: only_in_x={only_x[:5]}, only_in_y={only_y[:5]}"
            )

        ordered_ids = sorted(map_x.keys())
        return [map_x[cid] for cid in ordered_ids], [map_y[cid] for cid in ordered_ids]

    if len(records_x) != len(records_y):
        raise ValueError(
            f"Paired record counts differ ({len(records_x)} vs {len(records_y)}) without full case_id alignment."
        )
    return list(records_x), list(records_y)


def compute_paired_significance(
    records_x: Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]],
    records_y: Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]],
    *,
    system_x_id: str | None = None,
    system_y_id: str | None = None,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    confidence_level: Decimal = Decimal("0.95"),
) -> PairedSignificanceReport:
    """Paired bootstrap 95% CIs (per-system & Delta X-Y) + exact McNemar's test.

    Resamples the SAME case indices with replacement across System X and System Y
    on each replicate so variance cancels on correlated case difficulty.
    """
    if n_resamples <= 0:
        raise ValueError(f"n_resamples must be positive, got {n_resamples}")
    if not (ZERO < confidence_level < ONE):
        raise ValueError(f"confidence_level must be in (0, 1), got {confidence_level}")

    norm_x = [to_selective_case_record(r) for r in records_x]
    norm_y = [to_selective_case_record(r) for r in records_y]
    aligned_x, aligned_y = _align_paired_records(norm_x, norm_y)

    sx_id = system_x_id or (aligned_x[0].system_id if aligned_x and aligned_x[0].system_id else "X")
    sy_id = system_y_id or (aligned_y[0].system_id if aligned_y and aligned_y[0].system_id else "Y")

    items_x = [_to_boot_item(r) for r in aligned_x]
    items_y = [_to_boot_item(r) for r in aligned_y]
    n_cases = len(items_x)

    point_x = _compute_boot_metrics_vector(items_x)
    point_y = _compute_boot_metrics_vector(items_y)
    point_delta: dict[str, Decimal | None] = {
        k: (point_x[k] - point_y[k]) if (point_x[k] is not None and point_y[k] is not None) else None
        for k in _BOOTSTRAP_METRIC_QUANTUMS
    }

    reps_x: dict[str, list[Decimal]] = {k: [] for k in _BOOTSTRAP_METRIC_QUANTUMS}
    reps_y: dict[str, list[Decimal]] = {k: [] for k in _BOOTSTRAP_METRIC_QUANTUMS}
    reps_delta: dict[str, list[Decimal]] = {k: [] for k in _BOOTSTRAP_METRIC_QUANTUMS}

    if n_cases > 0:
        rng = random.Random(seed)
        for _ in range(n_resamples):
            idxs = [rng.randrange(n_cases) for _ in range(n_cases)]
            samp_x = [items_x[i] for i in idxs]
            samp_y = [items_y[i] for i in idxs]
            vec_x = _compute_boot_metrics_vector(samp_x)
            vec_y = _compute_boot_metrics_vector(samp_y)
            for k in _BOOTSTRAP_METRIC_QUANTUMS:
                vx = vec_x[k]
                vy = vec_y[k]
                if vx is not None:
                    reps_x[k].append(vx)
                if vy is not None:
                    reps_y[k].append(vy)
                if vx is not None and vy is not None:
                    reps_delta[k].append(vx - vy)

    cis_x = SystemBootstrapCIs(
        subject=sx_id,
        num_cases=n_cases,
        n_resamples=n_resamples,
        seed=seed,
        confidence_level=_q4_dec(confidence_level),
        **{
            k: _summarize_bootstrap_ci(
                k, point_x[k], reps_x[k], n_resamples=n_resamples, confidence_level=confidence_level
            )
            for k in _BOOTSTRAP_METRIC_QUANTUMS
        },
    )
    cis_y = SystemBootstrapCIs(
        subject=sy_id,
        num_cases=n_cases,
        n_resamples=n_resamples,
        seed=seed,
        confidence_level=_q4_dec(confidence_level),
        **{
            k: _summarize_bootstrap_ci(
                k, point_y[k], reps_y[k], n_resamples=n_resamples, confidence_level=confidence_level
            )
            for k in _BOOTSTRAP_METRIC_QUANTUMS
        },
    )
    cis_delta = SystemBootstrapCIs(
        subject=f"{sx_id}_minus_{sy_id}",
        num_cases=n_cases,
        n_resamples=n_resamples,
        seed=seed,
        confidence_level=_q4_dec(confidence_level),
        **{
            k: _summarize_bootstrap_ci(
                k,
                point_delta[k],
                reps_delta[k],
                n_resamples=n_resamples,
                confidence_level=confidence_level,
                is_delta=True,
            )
            for k in _BOOTSTRAP_METRIC_QUANTUMS
        },
    )

    mcn_e2e = mcnemar_exact_test(
        [r.e2e_is_correct for r in aligned_x],
        [r.e2e_is_correct for r in aligned_y],
    )
    ans_x = [r.is_correct for r in aligned_x if r.is_answerable]
    ans_y = [r.is_correct for r in aligned_y if r.is_answerable]
    mcn_ans = mcnemar_exact_test(ans_x, ans_y)

    return PairedSignificanceReport(
        system_x_id=sx_id,
        system_y_id=sy_id,
        num_paired_cases=n_cases,
        n_resamples=n_resamples,
        seed=seed,
        confidence_level=_q4_dec(confidence_level),
        system_x_cis=cis_x,
        system_y_cis=cis_y,
        delta_cis=cis_delta,
        mcnemar_e2e=mcn_e2e,
        mcnemar_answerable=mcn_ans,
    )


# ==================== 5. MULTI-SYSTEM REPORT & PUBLICATION EXPORTERS ====================


def build_selective_prediction_report(
    records_by_system: Mapping[str, Sequence[SelectiveCaseRecord | CaseRunRecord | Mapping[str, Any]]],
    *,
    system_labels: Mapping[str, str] | None = None,
    pairs: Sequence[tuple[str, str]] | None = None,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    num_bins: int = DEFAULT_CALIBRATION_BINS,
    confidence_level: Decimal = Decimal("0.95"),
    metadata: dict[str, Any] | None = None,
) -> SelectivePredictionReport:
    """Build a complete multi-system selective prediction, calibration & significance report."""
    labels = dict(SYSTEM_LABELS)
    if system_labels:
        labels.update(system_labels)

    sys_ids = list(records_by_system.keys())
    normalized_by_sys: dict[str, list[SelectiveCaseRecord]] = {
        sid: [to_selective_case_record(r) for r in recs]
        for sid, recs in records_by_system.items()
    }

    bundles: dict[str, SystemSelectivePredictionBundle] = {}
    for sid in sys_ids:
        recs = normalized_by_sys[sid]
        bundles[sid] = SystemSelectivePredictionBundle(
            system_id=sid,
            label=labels.get(sid, f"System {sid}"),
            aurc_metrics=compute_aurc_metrics(recs),
            calibration=compute_calibration_metrics(recs, num_bins=num_bins, answered_only=True),
            bootstrap_cis=compute_system_bootstrap_cis(
                recs,
                system_id=sid,
                n_resamples=n_resamples,
                seed=seed,
                confidence_level=confidence_level,
            ),
        )

    if pairs is None:
        # Default: compare every later system against every earlier system (Delta = later - earlier).
        eval_pairs: list[tuple[str, str]] = [
            (sys_ids[j], sys_ids[i])
            for i in range(len(sys_ids))
            for j in range(i + 1, len(sys_ids))
        ]
    else:
        eval_pairs = list(pairs)

    pairwise: dict[str, PairedSignificanceReport] = {}
    for sx, sy in eval_pairs:
        if sx not in normalized_by_sys or sy not in normalized_by_sys:
            raise KeyError(f"Requested pair ({sx!r}, {sy!r}) not found in records_by_system.")
        pair_key = f"{sx}_vs_{sy}"
        pairwise[pair_key] = compute_paired_significance(
            normalized_by_sys[sx],
            normalized_by_sys[sy],
            system_x_id=sx,
            system_y_id=sy,
            n_resamples=n_resamples,
            seed=seed,
            confidence_level=confidence_level,
        )

    return SelectivePredictionReport(
        n_resamples=n_resamples,
        seed=seed,
        num_bins=num_bins,
        confidence_level=_q4_dec(confidence_level),
        metadata=dict(metadata or {}),
        systems=bundles,
        pairwise_significance=pairwise,
    )


SELECTIVE_PREDICTION_CSV_COLUMNS: tuple[str, ...] = (
    "system_id",
    "label",
    "total_cases",
    "answerable_cases",
    "answered_cases",
    "e2e_accuracy",
    "e2e_accuracy_ci_lo",
    "e2e_accuracy_ci_hi",
    "conditional_accuracy",
    "conditional_accuracy_ci_lo",
    "conditional_accuracy_ci_hi",
    "answerable_coverage",
    "answerable_coverage_ci_lo",
    "answerable_coverage_ci_hi",
    "false_positive_rate",
    "false_positive_rate_ci_lo",
    "false_positive_rate_ci_hi",
    "operating_coverage",
    "operating_selective_risk",
    "operating_fp_risk",
    "aurc",
    "aurc_ci_lo",
    "aurc_ci_hi",
    "aurc_oracle",
    "e_aurc",
    "answerable_aurc",
    "answerable_aurc_oracle",
    "answerable_e_aurc",
    "risk_at_50",
    "risk_at_70",
    "risk_at_80",
    "risk_at_90",
    "answerable_risk_at_50",
    "answerable_risk_at_70",
    "answerable_risk_at_80",
    "answerable_risk_at_90",
    "coverage_at_zero_risk",
    "coverage_at_zero_fpr",
    "coverage_at_risk_5pct",
    "ece",
    "mce",
    "brier_score",
    "monetary_mae_inr",
    "monetary_mae_inr_ci_lo",
    "monetary_mae_inr_ci_hi",
)


def export_selective_prediction_json(
    report: SelectivePredictionReport | BaseModel | Mapping[str, Any],
    output_path: Path | str | None = None,
) -> str:
    """Export selective prediction & significance report as deterministic formatted JSON."""
    payload = report.model_dump(mode="json") if isinstance(report, BaseModel) else dict(report)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if output_path is not None:
        out_fp = Path(output_path)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        out_fp.write_text(rendered, encoding="utf-8")
    return rendered


def _extract_bundle_csv_row(bundle: SystemSelectivePredictionBundle) -> dict[str, Any]:
    am = bundle.aurc_metrics
    ans = am.answerable_cases
    cal = bundle.calibration
    cis = bundle.bootstrap_cis

    return {
        "system_id": bundle.system_id,
        "label": bundle.label,
        "total_cases": am.total_cases,
        "answerable_cases": ans.total_cases,
        "answered_cases": am.answered_cases,
        "e2e_accuracy": _fmt_dec(cis.end_to_end_accuracy.point_estimate, FOUR_DP),
        "e2e_accuracy_ci_lo": _fmt_dec(cis.end_to_end_accuracy.ci_lower, FOUR_DP),
        "e2e_accuracy_ci_hi": _fmt_dec(cis.end_to_end_accuracy.ci_upper, FOUR_DP),
        "conditional_accuracy": _fmt_dec(cis.conditional_accuracy.point_estimate, FOUR_DP),
        "conditional_accuracy_ci_lo": _fmt_dec(cis.conditional_accuracy.ci_lower, FOUR_DP),
        "conditional_accuracy_ci_hi": _fmt_dec(cis.conditional_accuracy.ci_upper, FOUR_DP),
        "answerable_coverage": _fmt_dec(cis.answerable_coverage.point_estimate, FOUR_DP),
        "answerable_coverage_ci_lo": _fmt_dec(cis.answerable_coverage.ci_lower, FOUR_DP),
        "answerable_coverage_ci_hi": _fmt_dec(cis.answerable_coverage.ci_upper, FOUR_DP),
        "false_positive_rate": _fmt_dec(cis.false_positive_rate.point_estimate, FOUR_DP),
        "false_positive_rate_ci_lo": _fmt_dec(cis.false_positive_rate.ci_lower, FOUR_DP),
        "false_positive_rate_ci_hi": _fmt_dec(cis.false_positive_rate.ci_upper, FOUR_DP),
        "operating_coverage": _fmt_dec(am.operating_coverage, FOUR_DP),
        "operating_selective_risk": _fmt_dec(am.operating_selective_risk, FOUR_DP),
        "operating_fp_risk": _fmt_dec(am.operating_fp_risk, FOUR_DP),
        "aurc": _fmt_dec(am.aurc, SIX_DP),
        "aurc_ci_lo": _fmt_dec(cis.aurc.ci_lower, SIX_DP),
        "aurc_ci_hi": _fmt_dec(cis.aurc.ci_upper, SIX_DP),
        "aurc_oracle": _fmt_dec(am.aurc_oracle, SIX_DP),
        "e_aurc": _fmt_dec(am.e_aurc, SIX_DP),
        "answerable_aurc": _fmt_dec(ans.aurc, SIX_DP),
        "answerable_aurc_oracle": _fmt_dec(ans.aurc_oracle, SIX_DP),
        "answerable_e_aurc": _fmt_dec(ans.e_aurc, SIX_DP),
        "risk_at_50": _fmt_dec(am.risk_at_coverage.get("0.50"), FOUR_DP),
        "risk_at_70": _fmt_dec(am.risk_at_coverage.get("0.70"), FOUR_DP),
        "risk_at_80": _fmt_dec(am.risk_at_coverage.get("0.80"), FOUR_DP),
        "risk_at_90": _fmt_dec(am.risk_at_coverage.get("0.90"), FOUR_DP),
        "answerable_risk_at_50": _fmt_dec(ans.risk_at_coverage.get("0.50"), FOUR_DP),
        "answerable_risk_at_70": _fmt_dec(ans.risk_at_coverage.get("0.70"), FOUR_DP),
        "answerable_risk_at_80": _fmt_dec(ans.risk_at_coverage.get("0.80"), FOUR_DP),
        "answerable_risk_at_90": _fmt_dec(ans.risk_at_coverage.get("0.90"), FOUR_DP),
        "coverage_at_zero_risk": _fmt_dec(am.coverage_at_zero_risk, FOUR_DP),
        "coverage_at_zero_fpr": _fmt_dec(am.coverage_at_zero_fpr, FOUR_DP),
        "coverage_at_risk_5pct": _fmt_dec(am.coverage_at_risk_5pct, FOUR_DP),
        "ece": _fmt_dec(cal.ece, FOUR_DP),
        "mce": _fmt_dec(cal.mce, FOUR_DP),
        "brier_score": _fmt_dec(cal.brier_score, FOUR_DP),
        "monetary_mae_inr": _fmt_dec(cis.monetary_mae_inr.point_estimate, TWO_DP),
        "monetary_mae_inr_ci_lo": _fmt_dec(cis.monetary_mae_inr.ci_lower, TWO_DP),
        "monetary_mae_inr_ci_hi": _fmt_dec(cis.monetary_mae_inr.ci_upper, TWO_DP),
    }


def export_selective_prediction_csv(
    report: SelectivePredictionReport | Mapping[str, Any],
    output_path: Path | str | None = None,
) -> str:
    """Export per-system selective prediction, calibration, and CI summary CSV."""
    rep = (
        report
        if isinstance(report, SelectivePredictionReport)
        else SelectivePredictionReport.model_validate(report)
    )
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(SELECTIVE_PREDICTION_CSV_COLUMNS))
    writer.writeheader()
    for bundle in rep.systems.values():
        writer.writerow(_extract_bundle_csv_row(bundle))
    rendered = buf.getvalue()
    if output_path is not None:
        out_fp = Path(output_path)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        out_fp.write_text(rendered, encoding="utf-8")
    return rendered


def _escape_latex(text: str) -> str:
    replacements = (
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
        ("~", r"\textasciitilde{}"),
        ("^", r"\textasciicircum{}"),
    )
    out = text
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def _fmt_pct(val: Decimal | None, *, decimals: int = 1) -> str:
    if val is None:
        return "---"
    q = Decimal("10") ** (-decimals)
    with localcontext() as ctx:
        ctx.prec = 28
        pct = (val * HUNDRED).quantize(q, rounding=ROUND_HALF_UP)
    return f"{format(pct, 'f')}\\%"


def _fmt_pct_with_ci(
    ci: BootstrapMetricCI,
    *,
    include_ci: bool,
    is_best: bool,
    sig_marker: str = "",
) -> str:
    if ci.point_estimate is None:
        return "---"
    core = _fmt_pct(ci.point_estimate, decimals=1)
    if is_best:
        core = rf"\textbf{{{core}}}"
    if sig_marker:
        core = f"{core}{sig_marker}"
    if include_ci and ci.ci_lower is not None and ci.ci_upper is not None:
        lo_s = _fmt_pct(ci.ci_lower, decimals=1).replace(r"\%", "")
        hi_s = _fmt_pct(ci.ci_upper, decimals=1).replace(r"\%", "")
        return f"{core} {{\\scriptsize [{lo_s}, {hi_s}]}}"
    return core


def _fmt_dec_cell(
    val: Decimal | None,
    *,
    quantum: Decimal,
    is_best: bool,
) -> str:
    if val is None:
        return "---"
    s = format(_quantize_dec(val, quantum), "f")
    return rf"\textbf{{{s}}}" if is_best else s


def format_latex_ablation_table(
    report_or_rows: SelectivePredictionReport | Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    caption: str = (
        "Selective prediction, calibration, and reliability ablation results "
        "(95\\% paired bootstrap CIs, $B=1000$)."
    ),
    label: str = "tab:selective_prediction_ablation",
    include_ci: bool = True,
    highlight_best: bool = True,
    pairwise_reference: str | None = None,
) -> str:
    """Format a publication-ready LaTeX `booktabs` ablation table.

    Accepts either a `SelectivePredictionReport` (or its JSON dict) OR a list of
    flat row dicts matching `SELECTIVE_PREDICTION_CSV_COLUMNS` keys.
    Unreachable `Risk@80%` targets (`None`) are rendered honestly as `---`.
    """
    if isinstance(report_or_rows, SelectivePredictionReport):
        rep = report_or_rows
    elif isinstance(report_or_rows, Mapping) and "systems" in report_or_rows:
        rep = SelectivePredictionReport.model_validate(report_or_rows)
    elif isinstance(report_or_rows, Sequence) and not isinstance(report_or_rows, (str, bytes)):
        return _format_latex_from_flat_rows(
            report_or_rows,
            caption=caption,
            label=label,
            highlight_best=highlight_best,
        )
    else:
        raise TypeError("Expected SelectivePredictionReport, report dict, or sequence of row dicts.")

    bundles = list(rep.systems.values())
    if not bundles:
        raise ValueError("Cannot format LaTeX table for an empty systems report.")

    # Compute best-per-column values for optional bolding
    def _best_max(vals: list[Decimal | None]) -> Decimal | None:
        present = [v for v in vals if v is not None]
        return max(present) if present else None

    def _best_min(vals: list[Decimal | None]) -> Decimal | None:
        present = [v for v in vals if v is not None]
        return min(present) if present else None

    best_e2e = _best_max([b.bootstrap_cis.end_to_end_accuracy.point_estimate for b in bundles])
    best_cond = _best_max([b.bootstrap_cis.conditional_accuracy.point_estimate for b in bundles])
    best_cov = _best_max([b.bootstrap_cis.answerable_coverage.point_estimate for b in bundles])
    best_fpr = _best_min([b.bootstrap_cis.false_positive_rate.point_estimate for b in bundles])
    best_aurc = _best_min([b.aurc_metrics.aurc for b in bundles])
    best_eaurc = _best_min([b.aurc_metrics.e_aurc for b in bundles])
    best_c0 = _best_max([b.aurc_metrics.coverage_at_zero_risk for b in bundles])
    best_r80 = _best_min([b.aurc_metrics.answerable_cases.risk_at_coverage.get("0.80") for b in bundles])
    best_ece = _best_min([b.calibration.ece for b in bundles])

    def _sig_marker(sid: str) -> str:
        if not pairwise_reference or sid == pairwise_reference:
            return ""
        pair = rep.pairwise_significance.get(f"{sid}_vs_{pairwise_reference}")
        if pair is None:
            pair = rep.pairwise_significance.get(f"{pairwise_reference}_vs_{sid}")
        if pair is None:
            return ""
        if pair.mcnemar_e2e.significant_at_0_01:
            return "$^{**}$"
        if pair.mcnemar_e2e.significant_at_0_05:
            return "$^{*}$"
        return ""

    lines: list[str] = [
        r"\begin{table}[t]",
        r"\centering",
        r"\small",
        rf"\caption{{{caption}}}",
        rf"\label{{{label}}}",
        r"\begin{tabular}{lrrrrrrrrr}",
        r"\toprule",
        (
            r"System & E2E Acc $\uparrow$ & Cond. Acc $\uparrow$ & Ans. Cov $\uparrow$ & "
            r"FPR $\downarrow$ & AURC $\downarrow$ & E-AURC $\downarrow$ & "
            r"Cov@0\%R $\uparrow$ & Risk@80\%$_{\text{ans}}$ $\downarrow$ & ECE $\downarrow$ \\"
        ),
        r"\midrule",
    ]

    for b in bundles:
        cis = b.bootstrap_cis
        am = b.aurc_metrics
        r80 = am.answerable_cases.risk_at_coverage.get("0.80")
        sig = _sig_marker(b.system_id)
        row_cells = [
            _escape_latex(b.label),
            _fmt_pct_with_ci(
                cis.end_to_end_accuracy,
                include_ci=include_ci,
                is_best=highlight_best and cis.end_to_end_accuracy.point_estimate == best_e2e,
                sig_marker=sig,
            ),
            _fmt_pct_with_ci(
                cis.conditional_accuracy,
                include_ci=include_ci,
                is_best=highlight_best and cis.conditional_accuracy.point_estimate == best_cond,
            ),
            _fmt_pct_with_ci(
                cis.answerable_coverage,
                include_ci=include_ci,
                is_best=highlight_best and cis.answerable_coverage.point_estimate == best_cov,
            ),
            _fmt_pct_with_ci(
                cis.false_positive_rate,
                include_ci=include_ci,
                is_best=highlight_best and cis.false_positive_rate.point_estimate == best_fpr,
            ),
            _fmt_dec_cell(am.aurc, quantum=FOUR_DP, is_best=highlight_best and am.aurc == best_aurc),
            _fmt_dec_cell(am.e_aurc, quantum=FOUR_DP, is_best=highlight_best and am.e_aurc == best_eaurc),
            (
                rf"\textbf{{{_fmt_pct(am.coverage_at_zero_risk)}}}"
                if (highlight_best and am.coverage_at_zero_risk == best_c0)
                else _fmt_pct(am.coverage_at_zero_risk)
            ),
            (
                rf"\textbf{{{_fmt_pct(r80)}}}"
                if (highlight_best and r80 is not None and r80 == best_r80)
                else _fmt_pct(r80)
            ),
            _fmt_dec_cell(
                b.calibration.ece,
                quantum=FOUR_DP,
                is_best=highlight_best and b.calibration.ece == best_ece,
            ),
        ]
        lines.append(" & ".join(row_cells) + r" \\")

    lines.append(r"\bottomrule")
    lines.append(r"\end{tabular}")
    note_parts = [
        r"\vspace{2pt}",
        r"\begin{minipage}{\linewidth}\footnotesize",
        r"\textit{Notes:} `---' indicates target coverage exceeds the system's operating maximum coverage (never extrapolated).",
    ]
    if pairwise_reference:
        note_parts.append(
            rf"Exact two-sided McNemar's test vs.\ {_escape_latex(pairwise_reference)}: "
            r"$^{*}p<0.05$, $^{**}p<0.01$."
        )
    note_parts.append(r"\end{minipage}")
    lines.extend(note_parts)
    lines.append(r"\end{table}")
    return "\n".join(lines) + "\n"


def _format_latex_from_flat_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    caption: str,
    label: str,
    highlight_best: bool,
) -> str:
    """Fallback LaTeX booktabs formatter accepting flat ablation row dictionaries."""
    if not rows:
        raise ValueError("Cannot format LaTeX table for empty rows.")

    parsed_rows: list[dict[str, Any]] = []
    for row in rows:
        parsed_rows.append(
            {
                "label": str(row.get("label") or row.get("system_id") or "System"),
                "e2e": safe_decimal(row.get("e2e_accuracy")),
                "cond": safe_decimal(row.get("conditional_accuracy")),
                "cov": safe_decimal(row.get("answerable_coverage")),
                "fpr": safe_decimal(row.get("false_positive_rate")),
                "aurc": safe_decimal(row.get("aurc")),
                "e_aurc": safe_decimal(row.get("e_aurc")),
                "c0": safe_decimal(row.get("coverage_at_zero_risk")),
                "r80": safe_decimal(row.get("answerable_risk_at_80") or row.get("risk_at_80")),
                "ece": safe_decimal(row.get("ece")),
            }
        )

    def _bmax(k: str) -> Decimal | None:
        vs = [r[k] for r in parsed_rows if r[k] is not None]
        return max(vs) if vs else None

    def _bmin(k: str) -> Decimal | None:
        vs = [r[k] for r in parsed_rows if r[k] is not None]
        return min(vs) if vs else None

    bests = {
        "e2e": _bmax("e2e"),
        "cond": _bmax("cond"),
        "cov": _bmax("cov"),
        "fpr": _bmin("fpr"),
        "aurc": _bmin("aurc"),
        "e_aurc": _bmin("e_aurc"),
        "c0": _bmax("c0"),
        "r80": _bmin("r80"),
        "ece": _bmin("ece"),
    }

    lines = [
        r"\begin{table}[t]",
        r"\centering",
        r"\small",
        rf"\caption{{{caption}}}",
        rf"\label{{{label}}}",
        r"\begin{tabular}{lrrrrrrrrr}",
        r"\toprule",
        (
            r"System & E2E Acc $\uparrow$ & Cond. Acc $\uparrow$ & Ans. Cov $\uparrow$ & "
            r"FPR $\downarrow$ & AURC $\downarrow$ & E-AURC $\downarrow$ & "
            r"Cov@0\%R $\uparrow$ & Risk@80\% $\downarrow$ & ECE $\downarrow$ \\"
        ),
        r"\midrule",
    ]
    for r in parsed_rows:
        def _pct_cell(key: str) -> str:
            v = r[key]
            if v is None:
                return "---"
            s = _fmt_pct(v)
            return rf"\textbf{{{s}}}" if (highlight_best and v == bests[key]) else s

        cells = [
            _escape_latex(r["label"]),
            _pct_cell("e2e"),
            _pct_cell("cond"),
            _pct_cell("cov"),
            _pct_cell("fpr"),
            _fmt_dec_cell(r["aurc"], quantum=FOUR_DP, is_best=highlight_best and r["aurc"] == bests["aurc"]),
            _fmt_dec_cell(r["e_aurc"], quantum=FOUR_DP, is_best=highlight_best and r["e_aurc"] == bests["e_aurc"]),
            _pct_cell("c0"),
            _pct_cell("r80"),
            _fmt_dec_cell(r["ece"], quantum=FOUR_DP, is_best=highlight_best and r["ece"] == bests["ece"]),
        ]
        lines.append(" & ".join(cells) + r" \\")
    lines.extend(
        [
            r"\bottomrule",
            r"\end{tabular}",
            r"\end{table}",
        ]
    )
    return "\n".join(lines) + "\n"


__all__ = [
    "AURCMetricsReport",
    "BootstrapMetricCI",
    "CalibrationReport",
    "DEFAULT_BOOTSTRAP_RESAMPLES",
    "DEFAULT_BOOTSTRAP_SEED",
    "DEFAULT_CALIBRATION_BINS",
    "DEFAULT_COVERAGE_TARGETS",
    "McNemarTestResult",
    "PairedSignificanceReport",
    "ReliabilityBin",
    "RiskCoveragePoint",
    "RiskCoverageSubReport",
    "SELECTIVE_PREDICTION_CSV_COLUMNS",
    "SelectiveCaseRecord",
    "SelectivePredictionReport",
    "SystemBootstrapCIs",
    "SystemSelectivePredictionBundle",
    "build_selective_prediction_report",
    "compute_aurc_metrics",
    "compute_calibration_metrics",
    "compute_paired_significance",
    "compute_system_bootstrap_cis",
    "decimal_quantile",
    "derive_case_confidence",
    "export_selective_prediction_csv",
    "export_selective_prediction_json",
    "format_latex_ablation_table",
    "mcnemar_exact_test",
    "to_selective_case_record",
]
