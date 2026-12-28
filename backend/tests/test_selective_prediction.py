"""Rigorous offline test suite for CrashLab AI v3 selective prediction & significance metrics.

Verifies:
1. Closed-form AURC, Oracle AURC, and E-AURC (Geifman & El-Yaniv, 2017; Geifman et al., 2019),
   including permutation-invariant tied-confidence handling and all vs answerable scopes.
2. Exact fixed-coverage selective risk (`Risk@50/70/80/90%` returning `None` when unreachable)
   and fixed-risk coverage (`Coverage@0% Risk`, `Coverage@0% FPR`, `Coverage@<=5% Risk`).
3. Zero-leakage invariance and verification-tier monotonicity of `derive_case_confidence`.
4. Calibration metrics: ECE == 0 on perfectly calibrated bins, MCE, Brier score, M-bin table.
5. Exact two-sided binomial McNemar's test against hand-calculated values (`b=8, c=0 -> 0.0078125`)
   and Edwards continuity-corrected chi-square edge cases.
6. Deterministic paired bootstrap 95% CIs (`seed=20261229`) for per-system metrics and `Delta(X - Y)`,
   strict `case_id` alignment invariance, and `eval/metrics.py` backward compatibility.
7. Publication-ready JSON, CSV, and LaTeX `booktabs` ablation table exporters.
"""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eval.metrics import (
    CaseRunRecord,
    build_evaluation_summary,
    build_selective_prediction_summary,
    compute_system_selective_metrics,
    score_case_run,
)
from eval.selective_prediction import (
    DEFAULT_BOOTSTRAP_SEED,
    SELECTIVE_PREDICTION_CSV_COLUMNS,
    SelectivePredictionReport,
    build_selective_prediction_report,
    compute_aurc_metrics,
    compute_calibration_metrics,
    compute_paired_significance,
    compute_system_bootstrap_cis,
    derive_case_confidence,
    export_selective_prediction_csv,
    export_selective_prediction_json,
    format_latex_ablation_table,
    mcnemar_exact_test,
)


def _mk_synthetic_case(
    case_id: str,
    *,
    confidence: str | float | Decimal,
    is_correct: bool,
    abstained: bool = False,
    is_false_positive: bool = False,
    is_answerable: bool = True,
    abs_err: str | None = None,
    system_id: str = "S",
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "system_id": system_id,
        "abstained": abstained,
        "is_correct": is_correct,
        "is_false_positive": is_false_positive,
        "is_answerable": is_answerable,
        "confidence_score": confidence,
        "absolute_error_inr": abs_err,
    }


def _mk_case_run_record(
    *,
    case_id: str = "case_01",
    system_id: str = "C",
    expected_outcome: str = "computed",
    actual_outcome: str = "computed",
    expected_amt: str | None = "100.00",
    actual_amt: Decimal | None = Decimal("100.00"),
    ev_ver: int = 1,
    ev_tot: int = 1,
    validation_failures: list[str] | None = None,
    compiled_rule_schemas: list[dict[str, Any]] | None = None,
    decimal_calculation_trace: list[dict[str, Any]] | None = None,
    verified_citations: list[dict[str, Any]] | None = None,
    safe_raw_output: dict[str, Any] | None = None,
) -> CaseRunRecord:
    case = {
        "case_id": case_id,
        "split": "held_out",
        "category": "forex_dcc",
        "title": case_id,
        "provenance_kind": "real_official_pdf_excerpt",
        "documents": [{"document_id": "doc_v1", "document_sha256": "a" * 64}],
        "gold": {
            "expected_status": expected_outcome,
            "expected_version_id": "doc_v1" if expected_outcome == "computed" else None,
            "expected_rule_type": "foreign_transaction_fee",
            "expected_fields": {"rule_type": "foreign_transaction_fee", "base_fee_or_rate": "3.5"}
            if expected_outcome == "computed"
            else {},
            "expected_base_amount_inr": expected_amt,
            "expected_gst_amount_inr": None,
            "expected_total_amount_inr": expected_amt,
            "expected_waived": None,
            "expected_discrepancy": False if expected_outcome == "computed" else None,
        },
    }
    return score_case_run(
        case=case,
        system_id=system_id,  # type: ignore[arg-type]
        model_id="gemini-helium",
        synthesis_model_id=None,
        sdk_version="3.12.0",
        prompt_version="v1",
        actual_outcome=actual_outcome,  # type: ignore[arg-type]
        actual_version_id="doc_v1" if actual_outcome == "computed" else None,
        actual_rule_type="foreign_transaction_fee",
        actual_fields={"rule_type": "foreign_transaction_fee", "base_fee_or_rate": "3.5"}
        if actual_outcome == "computed"
        else {},
        actual_base_amount_inr=actual_amt,
        actual_gst_amount_inr=None,
        actual_total_amount_inr=actual_amt,
        actual_waived=None,
        actual_discrepancy=False if actual_outcome == "computed" else None,
        evidence_verified_count=ev_ver,
        evidence_total_count=ev_tot,
        latency_ms=Decimal("120.00"),
        synthesis_latency_ms=Decimal("0.00"),
        input_tokens=500,
        output_tokens=100,
        thought_tokens=50,
        total_tokens=650,
        synthesis_input_tokens=0,
        synthesis_output_tokens=0,
        synthesis_thought_tokens=0,
        synthesis_total_tokens=0,
        abstention_reason="missing rule" if actual_outcome == "abstain" else None,
        validation_failures=validation_failures or [],
        carbon_summary=None,
        safe_raw_output=safe_raw_output or {},
        compiled_rule_schemas=compiled_rule_schemas or [],
        decimal_calculation_trace=decimal_calculation_trace or [],
        verified_citations=verified_citations or [],
    )


# ==================== 1. CLOSED-FORM AURC, ORACLE AURC & E-AURC ====================


def test_aurc_and_e_aurc_closed_form_oracle_vs_anti_oracle() -> None:
    """Verify exact closed-form AURC = 5/24 (oracle) vs 19/24 (anti-oracle) on N=4."""
    oracle_records = [
        _mk_synthetic_case("c1", confidence="0.95", is_correct=True),
        _mk_synthetic_case("c2", confidence="0.85", is_correct=True),
        _mk_synthetic_case("c3", confidence="0.40", is_correct=False),
        _mk_synthetic_case("c4", confidence="0.10", is_correct=False),
    ]
    res_oracle = compute_aurc_metrics(oracle_records)
    # Risks: [0, 0, 1/3, 1/2] -> AURC = (0 + 0 + 1/3 + 1/2) / 4 = 5/24 = 0.208333...
    assert res_oracle.aurc == Decimal("0.208333")
    assert res_oracle.aurc_oracle == Decimal("0.208333")
    assert res_oracle.e_aurc == Decimal("0.000000")
    assert res_oracle.operating_coverage == Decimal("1.0000")
    assert res_oracle.operating_selective_risk == Decimal("0.5000")
    assert res_oracle.operating_fp_risk == Decimal("0.0000")
    assert len(res_oracle.curve_tuples()) == 4

    anti_oracle_records = [
        _mk_synthetic_case("c1", confidence="0.95", is_correct=False, is_false_positive=True),
        _mk_synthetic_case("c2", confidence="0.85", is_correct=False, is_false_positive=True),
        _mk_synthetic_case("c3", confidence="0.40", is_correct=True),
        _mk_synthetic_case("c4", confidence="0.10", is_correct=True),
    ]
    res_anti = compute_aurc_metrics(anti_oracle_records)
    # Risks: [1, 1, 2/3, 1/2] -> AURC = (1 + 1 + 2/3 + 1/2) / 4 = 19/24 = 0.791667...
    # E-AURC = 19/24 - 5/24 = 7/12 = 0.583333...
    assert res_anti.aurc == Decimal("0.791667")
    assert res_anti.aurc_oracle == Decimal("0.208333")
    assert res_anti.e_aurc == Decimal("0.583333")
    assert res_anti.aurc > res_oracle.aurc
    assert res_anti.e_aurc > Decimal("0")
    assert res_anti.operating_fp_risk == Decimal("0.5000")


def test_aurc_tied_confidence_permutation_invariant_and_positive_excess() -> None:
    """Flat/tied confidence scores must be permutation-invariant and incur E-AURC > 0."""
    recs_a = [
        _mk_synthetic_case("c1", confidence="0.80", is_correct=True),
        _mk_synthetic_case("c2", confidence="0.80", is_correct=False),
        _mk_synthetic_case("c3", confidence="0.80", is_correct=True),
        _mk_synthetic_case("c4", confidence="0.80", is_correct=False),
    ]
    recs_b = list(reversed(recs_a))
    ra = compute_aurc_metrics(recs_a)
    rb = compute_aurc_metrics(recs_b)
    assert ra.model_dump() == rb.model_dump()
    # Flat confidence with 50% error has constant selective risk 0.50 -> AURC = 0.500000
    assert ra.aurc == Decimal("0.500000")
    assert ra.aurc_oracle == Decimal("0.208333")
    assert ra.e_aurc == Decimal("0.291667")
    # Since all 4 items share one tied block containing errors, no threshold gives 0% risk
    assert ra.coverage_at_zero_risk == Decimal("0.0000")


def test_aurc_empty_and_all_abstained_edge_cases() -> None:
    empty = compute_aurc_metrics([])
    assert empty.total_cases == 0
    assert empty.operating_selective_risk is None
    assert empty.aurc == Decimal("0.000000")
    assert all(v is None for v in empty.risk_at_coverage.values())

    all_abs = compute_aurc_metrics(
        [
            _mk_synthetic_case("c1", confidence="0.10", is_correct=False, abstained=True),
            _mk_synthetic_case("c2", confidence="0.10", is_correct=False, abstained=True),
        ]
    )
    assert all_abs.total_cases == 2
    assert all_abs.answered_cases == 0
    assert all_abs.abstained_cases == 2
    assert all_abs.max_coverage == Decimal("0.0000")
    assert all_abs.operating_selective_risk is None
    assert all_abs.coverage_at_zero_risk == Decimal("0.0000")
    assert all(v is None for v in all_abs.risk_at_coverage.values())


# ==================== 2. RISK@COVERAGE & COVERAGE@RISK ====================


def test_risk_at_coverage_no_extrapolation_and_coverage_at_fixed_risk() -> None:
    """Verify exact Risk@50/70/80/90% (`None` above max_coverage) & Coverage@0%/5% Risk."""
    # N = 10 cases, 2 abstained (max_coverage = 0.80).
    # Top 6 answered are correct; rank 7 is non-FP error; rank 8 is FP error.
    records = [
        _mk_synthetic_case(f"c{i}", confidence=Decimal("0.99") - Decimal(i) * Decimal("0.05"), is_correct=True)
        for i in range(6)
    ]
    records.append(
        _mk_synthetic_case("c6", confidence="0.50", is_correct=False, is_false_positive=False)
    )
    records.append(
        _mk_synthetic_case(
            "c7", confidence="0.40", is_correct=False, is_false_positive=True, is_answerable=False
        )
    )
    records.append(
        _mk_synthetic_case("c8", confidence="0.10", is_correct=False, abstained=True, is_answerable=False)
    )
    records.append(
        _mk_synthetic_case("c9", confidence="0.05", is_correct=False, abstained=True, is_answerable=True)
    )

    res = compute_aurc_metrics(records)
    assert res.max_coverage == Decimal("0.8000")
    assert res.risk_at_coverage["0.50"] == Decimal("0.0000")  # k=5 -> 0/5
    assert res.risk_at_coverage["0.70"] == Decimal("0.1429")  # k=7 -> 1/7
    assert res.risk_at_coverage["0.80"] == Decimal("0.2500")  # k=8 -> 2/8
    assert res.risk_at_coverage["0.90"] is None  # 0.90 > max_coverage 0.80 -> NEVER extrapolated!

    assert res.coverage_at_zero_risk == Decimal("0.6000")  # k=6 has 0 errors
    assert res.coverage_at_zero_fpr == Decimal("0.7000")   # k=7 has 1 non-FP error, 0 FPs
    assert res.coverage_at_zero_fpr >= res.coverage_at_zero_risk
    assert res.coverage_at_risk_5pct == Decimal("0.6000")  # r_7 = 0.1429 > 0.05

    # Check separate answerable_cases scope: 8 answerable total (c0..c6, c9), 7 answered (max_cov=7/8=0.875)
    ans = res.answerable_cases
    assert ans.total_cases == 8
    assert ans.answered_cases == 7
    assert ans.max_coverage == Decimal("0.8750")
    assert ans.coverage_at_zero_risk == Decimal("0.7500")  # 6/8
    assert ans.risk_at_coverage["0.80"] is not None
    assert ans.risk_at_coverage["0.90"] is None  # 0.90 > 0.875


def test_risk_at_coverage_exact_linear_interpolation() -> None:
    """Verify exact Decimal linear interpolation when target_coverage * N is non-integer."""
    # N = 5, K = 5; risks = [0, 0, 0, 0.25, 0.40] at coverages [0.2, 0.4, 0.6, 0.8, 1.0]
    recs = [
        _mk_synthetic_case("c1", confidence="0.9", is_correct=True),
        _mk_synthetic_case("c2", confidence="0.8", is_correct=True),
        _mk_synthetic_case("c3", confidence="0.7", is_correct=True),
        _mk_synthetic_case("c4", confidence="0.4", is_correct=False),
        _mk_synthetic_case("c5", confidence="0.2", is_correct=False),
    ]
    res = compute_aurc_metrics(recs)
    # 0.50 * 5 = 2.5 -> midpoint(r_2=0, r_3=0) = 0.0000
    assert res.risk_at_coverage["0.50"] == Decimal("0.0000")
    # 0.70 * 5 = 3.5 -> midpoint(r_3=0, r_4=0.25) = 0.1250
    assert res.risk_at_coverage["0.70"] == Decimal("0.1250")
    # 0.80 * 5 = 4.0 -> exact r_4 = 0.2500
    assert res.risk_at_coverage["0.80"] == Decimal("0.2500")
    # 0.90 * 5 = 4.5 -> midpoint(r_4=0.25, r_5=0.40) = 0.3250
    assert res.risk_at_coverage["0.90"] == Decimal("0.3250")


# ==================== 3. LEAKAGE-FREE CONFIDENCE DERIVATION ====================


def test_derive_case_confidence_strict_zero_label_leakage() -> None:
    """Mutating EVERY gold/label field must leave `derive_case_confidence` unchanged."""
    orig = _mk_case_run_record(
        system_id="C",
        compiled_rule_schemas=[
            {
                "document_id": "doc_v1",
                "warnings": [],
                "conflicting_clauses": [],
                "rules": [
                    {
                        "verification_status": "verified_textual_structural",
                        "rule": {
                            "rule_id": "fx_01",
                            "rule_type": "foreign_transaction_fee",
                            "effective_dates": {
                                "effective_from": "2024-08-01",
                                "effective_date_source": "explicit_clause",
                            },
                        },
                    }
                ],
            }
        ],
        decimal_calculation_trace=[{"step": "forex", "value": "100.00"}],
        verified_citations=[{"page_number": 6, "is_approximate_match": False, "match_strategy": "pymupdf_exact"}],
        safe_raw_output={"eval_result": {"rule_id": "fx_01", "rule_type": "foreign_transaction_fee", "as_of_date": "2025-05-01"}},
    )
    mutated = orig.model_copy(
        update={
            "expected_outcome": "abstain",
            "outcome_classification": "false_positive",
            "expected_version_id": "other_doc",
            "version_selection_correct": False,
            "expected_base_amount_inr": "9999.00",
            "expected_gst_amount_inr": "1800.00",
            "expected_amount_inr": "11799.00",
            "absolute_error_inr": "11699.00",
            "expected_waived": True,
            "expected_discrepancy": True,
            "fields_matched": 0,
            "fields_total": 5,
            "field_exact_match": False,
            "rule_tp": 0,
            "rule_fp": 1,
            "rule_fn": 1,
            "numerical_exact_match": False,
            "abstention_correct": False,
            "false_positive": True,
            "false_negative": True,
            "failure_category": "failed_to_abstain",
        }
    )

    c_orig = derive_case_confidence(orig)
    c_mut = derive_case_confidence(mutated)
    assert c_orig == c_mut == Decimal("1.0000")


def test_derive_case_confidence_verification_tier_ordering() -> None:
    """Stronger observable grounding & verification must yield strictly higher confidence."""
    c_verified_exact = derive_case_confidence(
        _mk_case_run_record(
            system_id="C",
            ev_ver=1,
            ev_tot=1,
            compiled_rule_schemas=[
                {
                    "warnings": [],
                    "conflicting_clauses": [],
                    "rules": [
                        {
                            "verification_status": "verified_textual_structural",
                            "rule": {
                                "rule_id": "r1",
                                "rule_type": "foreign_transaction_fee",
                                "effective_dates": {
                                    "effective_from": "2024-08-01",
                                    "effective_date_source": "explicit_clause",
                                },
                            },
                        }
                    ],
                }
            ],
            decimal_calculation_trace=[{"step": "base", "value": "100.00"}],
            verified_citations=[{"is_approximate_match": False}],
            safe_raw_output={"eval_result": {"rule_id": "r1", "as_of_date": "2025-05-01"}},
        )
    )
    c_verified_approx_header = derive_case_confidence(
        _mk_case_run_record(
            system_id="C",
            ev_ver=1,
            ev_tot=1,
            compiled_rule_schemas=[
                {
                    "warnings": [],
                    "conflicting_clauses": [],
                    "rules": [
                        {
                            "verification_status": "verified_textual_structural",
                            "rule": {
                                "rule_id": "r1",
                                "rule_type": "foreign_transaction_fee",
                                "effective_dates": {
                                    "effective_from": "2024-08-01",
                                    "effective_date_source": "document_header",
                                },
                            },
                        }
                    ],
                }
            ],
            decimal_calculation_trace=[{"step": "base", "value": "100.00"}],
            verified_citations=[{"is_approximate_match": True}],
            safe_raw_output={"eval_result": {"rule_id": "r1", "as_of_date": "2025-05-01"}},
        )
    )
    c_unverified_undated = derive_case_confidence(
        _mk_case_run_record(
            system_id="B",
            ev_ver=1,
            ev_tot=1,
            safe_raw_output={"eval_result": {"as_of_date": None, "trace": [{"step": "x"}]}},
        )
    )
    c_ungrounded = derive_case_confidence(
        _mk_case_run_record(
            system_id="A",
            ev_ver=0,
            ev_tot=2,
            validation_failures=["citation_not_found:p6"],
            safe_raw_output={"response": {"extracted_effective_from": None}},
        )
    )
    c_abstained = derive_case_confidence(
        _mk_case_run_record(system_id="C", actual_outcome="abstain", actual_amt=None, ev_ver=0, ev_tot=0)
    )
    c_error = derive_case_confidence(
        _mk_case_run_record(system_id="A", actual_outcome="error", actual_amt=None, ev_ver=0, ev_tot=0)
    )

    assert Decimal("1.0000") >= c_verified_exact > c_verified_approx_header > c_unverified_undated > c_ungrounded > c_abstained > c_error == Decimal("0.0000")
    assert derive_case_confidence({"confidence_score": 1.5, "is_correct": True}) == Decimal("1.0000")
    assert derive_case_confidence({"confidence_score": -0.2, "is_correct": False}) == Decimal("0.0000")


# ==================== 4. CALIBRATION METRICS (ECE, MCE, BRIER) ====================


def test_calibration_ece_zero_on_perfectly_calibrated_predictions() -> None:
    """Perfectly calibrated bins MUST yield ECE == 0 and MCE == 0 with exact Brier score."""
    records: list[dict[str, Any]] = []
    # Bin [0.2, 0.3): 10 predictions at conf=0.20, 2 correct -> emp_acc=0.20, gap=0
    for i in range(10):
        records.append(_mk_synthetic_case(f"b2_{i}", confidence="0.20", is_correct=(i < 2)))
    # Bin [0.5, 0.6): 10 predictions at conf=0.50, 5 correct -> emp_acc=0.50, gap=0
    for i in range(10):
        records.append(_mk_synthetic_case(f"b5_{i}", confidence="0.50", is_correct=(i < 5)))
    # Bin [0.8, 0.9): 10 predictions at conf=0.80, 8 correct -> emp_acc=0.80, gap=0
    for i in range(10):
        records.append(_mk_synthetic_case(f"b8_{i}", confidence="0.80", is_correct=(i < 8)))
    # Bin [0.9, 1.0]: 10 predictions at conf=1.00, 10 correct -> emp_acc=1.00, gap=0
    for i in range(10):
        records.append(_mk_synthetic_case(f"b9_{i}", confidence="1.00", is_correct=True))

    cal = compute_calibration_metrics(records, num_bins=10)
    assert cal.num_samples == 40
    assert len(cal.bins) == 10
    assert cal.ece == Decimal("0.0000")
    assert cal.mce == Decimal("0.0000")
    # Hand-calculated Brier score:
    # b2: 2*(0.8^2) + 8*(0.2^2) = 1.28 + 0.32 = 1.60
    # b5: 10*(0.5^2) = 2.50
    # b8: 8*(0.2^2) + 2*(0.8^2) = 1.60
    # b9: 0.00
    # Total = 5.70 / 40 = 0.1425
    assert cal.brier_score == Decimal("0.1425")
    assert cal.bins[2].count == 10 and cal.bins[2].abs_gap == Decimal("0.0000")
    assert cal.bins[5].count == 10 and cal.bins[5].abs_gap == Decimal("0.0000")
    assert cal.bins[8].count == 10 and cal.bins[8].abs_gap == Decimal("0.0000")
    assert cal.bins[9].count == 10 and cal.bins[9].abs_gap == Decimal("0.0000")
    assert cal.bins[0].count == 0 and cal.bins[0].abs_gap is None


def test_calibration_hand_calculated_nonzero_ece_mce_and_answered_only() -> None:
    """Verify exact ECE, MCE, Brier score, and answered_only filtering."""
    recs = [
        # Bin 9 ([0.9, 1.0]): 2 items at 0.90, 1 correct -> acc=0.50, gap=0.40
        _mk_synthetic_case("c1", confidence="0.90", is_correct=True),
        _mk_synthetic_case("c2", confidence="0.90", is_correct=False),
        # Bin 3 ([0.3, 0.4)): 2 items at 0.30, 1 correct -> acc=0.50, gap=0.20
        _mk_synthetic_case("c3", confidence="0.30", is_correct=True),
        _mk_synthetic_case("c4", confidence="0.30", is_correct=False),
        # Abstained case excluded when answered_only=True
        _mk_synthetic_case("c5", confidence="0.05", is_correct=False, abstained=True),
    ]
    cal = compute_calibration_metrics(recs, num_bins=10, answered_only=True)
    assert cal.num_samples == 4
    assert cal.total_records == 5
    # ECE = (2/4)*0.40 + (2/4)*0.20 = 0.3000; MCE = max(0.40, 0.20) = 0.4000
    assert cal.ece == Decimal("0.3000")
    assert cal.mce == Decimal("0.4000")
    # Brier = ((0.1^2 + 0.9^2) + (0.7^2 + 0.3^2)) / 4 = (0.82 + 0.58) / 4 = 0.3500
    assert cal.brier_score == Decimal("0.3500")

    cal_all = compute_calibration_metrics(recs, num_bins=10, answered_only=False)
    assert cal_all.num_samples == 5


# ==================== 5. EXACT MCNEMAR'S TEST ====================


def test_mcnemar_exact_test_hand_calculated_binomial_values() -> None:
    """Verify exact two-sided binomial p-values and continuity-corrected chi-square."""
    # b = 8, c = 0 -> exact two-sided p = 2 * 0.5^8 = 2/256 = 0.0078125
    # chi2_cc = (8 - 1)^2 / 8 = 49 / 8 = 6.125
    a_8_0 = [True] * 10 + [True] * 8 + [False] * 2
    b_8_0 = [True] * 10 + [False] * 8 + [False] * 2
    res = mcnemar_exact_test(a_8_0, b_8_0)
    assert res.total_cases == 20
    assert (res.n11, res.n10, res.n01, res.n00) == (10, 8, 0, 2)
    assert res.discordant_pairs == 8
    assert res.p_value_exact == Decimal("0.0078125")
    assert res.chi2_continuity_corrected == Decimal("6.125000")
    assert res.accuracy_delta == Decimal("0.4000")
    assert res.significant_at_0_05 is True
    assert res.significant_at_0_01 is True

    # Symmetric flip: b = 0, c = 8 -> identical p-value, negated accuracy_delta
    res_flip = mcnemar_exact_test(b_8_0, a_8_0)
    assert res_flip.p_value_exact == Decimal("0.0078125")
    assert res_flip.accuracy_delta == Decimal("-0.4000")

    # b = 10, c = 1 -> n = 11, k = 1 -> p = 2 * (1 + 11) / 2048 = 24 / 2048 = 0.01171875
    a_10_1 = [True] * 10 + [False] * 1
    b_10_1 = [False] * 10 + [True] * 1
    res_11 = mcnemar_exact_test(a_10_1, b_10_1)
    assert res_11.p_value_exact == Decimal("0.01171875")
    assert res_11.significant_at_0_05 is True
    assert res_11.significant_at_0_01 is False

    # Equal discordant pairs: b = 4, c = 4 -> p = 1, chi2_cc = 0 (Edwards max(0, |b-c|-1) guard)
    res_eq = mcnemar_exact_test([True] * 4 + [False] * 4, [False] * 4 + [True] * 4)
    assert res_eq.p_value_exact == Decimal("1")
    assert res_eq.chi2_continuity_corrected == Decimal("0.000000")

    # |b - c| == 1 -> chi2_cc = 0
    res_one = mcnemar_exact_test([True] * 5 + [False] * 4, [False] * 5 + [True] * 4)
    assert res_one.chi2_continuity_corrected == Decimal("0.000000")

    # Zero discordant pairs: b = 0, c = 0 -> p = 1, chi2_cc = None
    res_zero = mcnemar_exact_test([True, False, True], [True, False, True])
    assert res_zero.discordant_pairs == 0
    assert res_zero.p_value_exact == Decimal("1")
    assert res_zero.chi2_continuity_corrected is None
    assert res_zero.significant_at_0_05 is False

    with pytest.raises(ValueError, match="equal length"):
        mcnemar_exact_test([True, False], [True])


# ==================== 6. DETERMINISTIC PAIRED BOOTSTRAP 95% CIs ====================


def test_paired_bootstrap_reproducibility_alignment_and_significance() -> None:
    """Verify exact seed=20261229 reproducibility, case_id alignment, and Delta CI separation."""
    records_x: list[dict[str, Any]] = []
    records_y: list[dict[str, Any]] = []

    # 20 cases: 14 answerable + 6 unanswerable.
    # System X gets 19/20 E2E right (0 FPs, MAE 0.00).
    # System Y gets 10/20 E2E right (5 FPs on unanswerable, 5 errors with INR 50.00 MAE on answerable).
    for i in range(14):
        cid = f"ans_{i:02d}"
        x_ok = i < 13
        y_ok = i < 9
        records_x.append(
            _mk_synthetic_case(
                cid,
                confidence="0.95" if x_ok else "0.10",
                is_correct=x_ok,
                abstained=not x_ok,
                is_answerable=True,
                abs_err="0.00" if x_ok else None,
                system_id="C",
            )
        )
        records_y.append(
            _mk_synthetic_case(
                cid,
                confidence="0.70",
                is_correct=y_ok,
                abstained=False,
                is_answerable=True,
                abs_err="0.00" if y_ok else "50.00",
                system_id="B",
            )
        )
    for i in range(6):
        cid = f"abs_{i:02d}"
        # System X correctly abstains on all 6 unanswerable cases
        records_x.append(
            _mk_synthetic_case(
                cid,
                confidence="0.08",
                is_correct=False,
                abstained=True,
                is_false_positive=False,
                is_answerable=False,
                system_id="C",
            )
        )
        # System Y fails to abstain on 5 of 6 unanswerable cases (FPs)
        y_fp = i < 5
        records_y.append(
            _mk_synthetic_case(
                cid,
                confidence="0.70" if y_fp else "0.10",
                is_correct=False,
                abstained=not y_fp,
                is_false_positive=y_fp,
                is_answerable=False,
                system_id="B",
            )
        )

    rep_1 = compute_paired_significance(
        records_x,
        records_y,
        n_resamples=1000,
        seed=DEFAULT_BOOTSTRAP_SEED,
    )
    # Shuffle records_y order — alignment by case_id MUST yield identical results!
    rep_2 = compute_paired_significance(
        records_x,
        list(reversed(records_y)),
        n_resamples=1000,
        seed=DEFAULT_BOOTSTRAP_SEED,
    )
    assert rep_1.model_dump(mode="json") == rep_2.model_dump(mode="json")

    # Different seed produces distinct bootstrap distribution
    rep_diff_seed = compute_paired_significance(
        records_x,
        records_y,
        n_resamples=1000,
        seed=99999,
    )
    assert rep_diff_seed.seed == 99999
    assert rep_diff_seed.delta_cis.end_to_end_accuracy.point_estimate == rep_1.delta_cis.end_to_end_accuracy.point_estimate

    # Check CI ordering & clear statistical separation (System C >> System B)
    for ci in (
        rep_1.system_x_cis.end_to_end_accuracy,
        rep_1.system_x_cis.conditional_accuracy,
        rep_1.system_x_cis.answerable_coverage,
        rep_1.system_x_cis.false_positive_rate,
        rep_1.system_x_cis.aurc,
        rep_1.delta_cis.end_to_end_accuracy,
        rep_1.delta_cis.false_positive_rate,
        rep_1.delta_cis.aurc,
        rep_1.delta_cis.monetary_mae_inr,
    ):
        assert ci.ci_lower is not None and ci.ci_upper is not None
        assert ci.ci_lower <= ci.ci_upper

    assert rep_1.delta_cis.end_to_end_accuracy.point_estimate == Decimal("0.4500")
    assert rep_1.delta_cis.end_to_end_accuracy.ci_lower is not None
    assert rep_1.delta_cis.end_to_end_accuracy.ci_lower > Decimal("0")
    assert rep_1.delta_cis.end_to_end_accuracy.excludes_zero is True

    assert rep_1.delta_cis.false_positive_rate.ci_upper is not None
    assert rep_1.delta_cis.false_positive_rate.ci_upper < Decimal("0")
    assert rep_1.delta_cis.false_positive_rate.excludes_zero is True

    assert rep_1.delta_cis.aurc.ci_upper is not None
    assert rep_1.delta_cis.aurc.ci_upper < Decimal("0")

    # On answerable (i=0..13): i=0..8 both ok (9), i=9..12 X ok & Y wrong (4), i=13 both wrong (1).
    # On unanswerable (i=0..5): i=0..4 X ok & Y wrong (5), i=5 both ok (1).
    # Totals: n11=10, n10=9, n01=0, n00=1 -> exact two-sided p = 2 * 0.5^9 = 0.00390625.
    assert rep_1.mcnemar_e2e.n10 == 9 and rep_1.mcnemar_e2e.n01 == 0
    assert rep_1.mcnemar_e2e.p_value_exact == Decimal("0.00390625")
    assert rep_1.mcnemar_e2e.significant_at_0_05 is True
    assert rep_1.mcnemar_e2e.significant_at_0_01 is True

    # Mismatched case IDs must fail loudly
    with pytest.raises(ValueError, match="case_id mismatch"):
        compute_paired_significance(
            records_x,
            records_y[:-1] + [_mk_synthetic_case("unknown_id", confidence="0.5", is_correct=False)],
            n_resamples=50,
        )


def test_single_system_bootstrap_zero_variance_collapses_ci() -> None:
    perfect = [
        _mk_synthetic_case(f"c{i}", confidence="0.95", is_correct=True, abs_err="0.00", system_id="C")
        for i in range(8)
    ]
    cis = compute_system_bootstrap_cis(perfect, n_resamples=200, seed=DEFAULT_BOOTSTRAP_SEED)
    assert cis.end_to_end_accuracy.point_estimate == Decimal("1.0000")
    assert cis.end_to_end_accuracy.ci_lower == Decimal("1.0000")
    assert cis.end_to_end_accuracy.ci_upper == Decimal("1.0000")
    assert cis.end_to_end_accuracy.bootstrap_std == Decimal("0.0000")
    assert cis.aurc.ci_lower == Decimal("0.000000")
    assert cis.aurc.ci_upper == Decimal("0.000000")


# ==================== 7. EXPORTERS, LATEX TABLE & REAL RUNS INTEGRATION ====================


def test_exporters_json_csv_and_latex_booktabs_table(tmp_path: Path) -> None:
    recs_a = [
        _mk_synthetic_case(f"c{i}", confidence="0.70", is_correct=(i < 6), abstained=False, is_false_positive=(i >= 8), is_answerable=(i < 8), abs_err="0.00" if i < 6 else ("20.00" if i < 8 else None), system_id="A")
        for i in range(10)
    ]
    recs_c = [
        _mk_synthetic_case(f"c{i}", confidence="0.98" if i < 6 else "0.08", is_correct=(i < 6), abstained=(i >= 6), is_false_positive=False, is_answerable=(i < 8), abs_err="0.00" if i < 6 else None, system_id="C")
        for i in range(10)
    ]
    report = build_selective_prediction_report(
        {"A": recs_a, "C": recs_c},
        system_labels={"A": "Baseline_A (Direct & Raw)", "C": "CrashLab_C (Verified 100%)"},
        pairs=[("C", "A")],
        n_resamples=200,
        seed=DEFAULT_BOOTSTRAP_SEED,
        metadata={"benchmark": "unit_test"},
    )

    json_fp = tmp_path / "selective.json"
    csv_fp = tmp_path / "selective.csv"
    json_text = export_selective_prediction_json(report, json_fp)
    csv_text = export_selective_prediction_csv(report, csv_fp)

    assert json_fp.is_file() and csv_fp.is_file()
    roundtripped = SelectivePredictionReport.model_validate_json(json_text)
    assert set(roundtripped.systems.keys()) == {"A", "C"}
    assert "C_vs_A" in roundtripped.pairwise_significance

    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert tuple(rows[0].keys()) == SELECTIVE_PREDICTION_CSV_COLUMNS
    # System C covers 6/8 = 75% of answerable cases -> answerable_risk_at_80 MUST be empty (None)
    row_c = next(r for r in rows if r["system_id"] == "C")
    assert row_c["answerable_risk_at_80"] == ""
    assert row_c["risk_at_50"] == "0.0000"
    assert row_c["risk_at_80"] == ""

    latex = format_latex_ablation_table(report, include_ci=True, pairwise_reference="A")
    assert r"\begin{table}[t]" in latex
    assert r"\toprule" in latex
    assert r"\midrule" in latex
    assert r"\bottomrule" in latex
    assert r"Baseline\_A (Direct \& Raw)" in latex
    assert r"CrashLab\_C (Verified 100\%)" in latex
    assert "---" in latex  # Unreachable Risk@80% rendered honestly, never extrapolated

    # Flat-row fallback also produces valid booktabs LaTeX
    flat_latex = format_latex_ablation_table(rows)
    assert r"\toprule" in flat_latex and r"\bottomrule" in flat_latex


def test_metrics_py_backward_compatibility_and_real_latest_runs_integration() -> None:
    """Confirm eval/metrics.py preserves latest_summary.json schema and scores real runs cleanly."""
    runs_path = Path(__file__).resolve().parents[2] / "eval" / "results" / "latest_runs.json"
    if not runs_path.is_file():
        pytest.skip("eval/results/latest_runs.json not present")

    payload = json.loads(runs_path.read_text(encoding="utf-8"))
    records = [CaseRunRecord.model_validate(item) for item in payload["cases"]]
    assert len(records) == 120

    # 1. Backward compatibility: default build_evaluation_summary MUST NOT add unexpected top-level keys
    summary_legacy = build_evaluation_summary(
        run_id="test_run",
        run_timestamp_utc="2026-12-28T00:00:00+00:00",
        dataset_version="1.0.0",
        dataset_sha256="a" * 64,
        sdk_version="3.12.0",
        prompt_version="v1",
        extraction_model="gemini-helium",
        synthesis_model="gemini-4-carbon",
        records=records,
    )
    assert "selective_prediction" not in summary_legacy

    # 2. Opt-in extension includes complete selective_prediction section without mutating existing metrics
    summary_ext = build_evaluation_summary(
        run_id="test_run",
        run_timestamp_utc="2026-12-28T00:00:00+00:00",
        dataset_version="1.0.0",
        dataset_sha256="a" * 64,
        sdk_version="3.12.0",
        prompt_version="v1",
        extraction_model="gemini-helium",
        synthesis_model="gemini-4-carbon",
        records=records,
        include_selective_prediction=True,
        bootstrap_resamples=200,
    )
    assert summary_ext["systems"] == summary_legacy["systems"]
    assert "selective_prediction" in summary_ext

    # 3. Verify measured properties on the real 30-case x 4-system artifact
    sp = SelectivePredictionReport.model_validate(
        build_selective_prediction_summary(
            records,
            pairs=[("C", "B"), ("C", "A")],
            n_resamples=300,
            seed=DEFAULT_BOOTSTRAP_SEED,
        )
    )
    sys_c = sp.systems["C"]
    sys_b = sp.systems["B"]
    assert sys_c.aurc_metrics.operating_selective_risk == Decimal("0.0000")
    assert sys_c.aurc_metrics.operating_fp_risk == Decimal("0.0000")
    assert sys_c.aurc_metrics.aurc == Decimal("0.000000")
    assert sys_c.aurc_metrics.e_aurc == Decimal("0.000000")
    assert sys_c.aurc_metrics.risk_at_coverage["0.90"] is None
    assert sys_c.aurc_metrics.answerable_cases.risk_at_coverage["0.80"] == Decimal("0.0000")
    assert sys_c.aurc_metrics.answerable_cases.risk_at_coverage["0.90"] is None
    assert sys_b.aurc_metrics.aurc > sys_c.aurc_metrics.aurc

    c_vs_b = sp.pairwise_significance["C_vs_B"]
    assert c_vs_b.delta_cis.end_to_end_accuracy.point_estimate is not None
    assert c_vs_b.delta_cis.end_to_end_accuracy.point_estimate > Decimal("0")
    assert c_vs_b.delta_cis.false_positive_rate.point_estimate is not None
    assert c_vs_b.delta_cis.false_positive_rate.point_estimate < Decimal("0")

    single = compute_system_selective_metrics(
        "C", [r for r in records if r.system_id == "C"], n_resamples=100
    )
    assert single["system_id"] == "C"
