"""Comprehensive offline test suite for the CrashLab AI v3 Evaluation Lab.

Tests:
1. 100% Real-Official-PDF Zero-Mock Dataset Policy: >=28 cases, strict `dev` vs
   `held_out` document AND issuer disjointness, 100% `live_official_fetch`
   provenance with 64-hex SHA-256 hashes & official `https://` URLs, zero dummy
   bank names, and zero gold-answer leakage into scenarios.
2. Exact Python `Decimal` metrics math (MAE, P/R/F1, end-to-end vs conditional
   accuracy, coverage, FPR/FNR, P50/P95 latency percentiles, cost estimation).
3. Pending-measurement API behavior (`/latest`, `/cases`, `/export.csv`,
   `/dataset`, `/side-by-side/latest`) — never fabricates metrics.
4. Real live side-by-side API (`POST /api/evaluation/run-live`) — verifies HTTP
   503 when Gemini unconfigured, full transparency fields (`raw_extracted_json`,
   `compiled_rule_schemas`, `decimal_calculation_trace`, `verified_citations`),
   and persistence to `live_side_by_side_latest.json`.
5. End-to-end runner pipeline (A/B/C/D) — verifies zero gold leakage in prompts,
   strict Carbon numerical preservation, and CSV/JSON export integrity.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.evaluation import DEFAULT_LIVE_SHOWCASE_CASE_ID, router as evaluation_router
from backend.config import Settings
from backend.schemas.common import (
    EffectiveDateRange,
    RuleOrigin,
    SemanticVerificationStatus,
    TableMatchStatus,
    TextualMatchStatus,
    VerificationStatus,
)
from backend.schemas.rules import (
    CashbackLimitParams,
    FinancialRule,
    ForeignTransactionFeeParams,
    RuleType,
    SourceCitation,
)
from backend.schemas.verification import CompilationReport, VerifiedRuleResult
from eval.baselines import _execute_deterministic_scenario
from eval.metrics import (
    CSV_COLUMNS,
    compute_dataset_sha256,
    compute_system_metrics,
    decimal_percentile,
    estimate_cost_usd,
    score_case_run,
)
from eval.runner import DEFAULT_DATASET_PATH, load_benchmark_dataset, run_benchmark


def _make_eval_client(
    results_dir: Path,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    *,
    settings: Settings | None = None,
    genai_client: Any | None = None,
) -> TestClient:
    app = FastAPI()
    app.state.eval_results_dir = results_dir
    app.state.eval_dataset_path = dataset_path
    if settings is not None:
        app.state.settings = settings
    if genai_client is not None:
        app.state.eval_genai_client = genai_client
    app.include_router(evaluation_router)
    return TestClient(app)


# ==================== 1. 100% REAL-OFFICIAL-PDF DATASET & ZERO-MOCK POLICY ====================


def test_benchmark_dataset_zero_mock_real_pdfs_and_split_separation() -> None:
    assert DEFAULT_DATASET_PATH.is_file(), "benchmark_v1.json must exist"
    raw_text = DEFAULT_DATASET_PATH.read_text(encoding="utf-8")

    # Zero synthetic / dummy reference banks permitted anywhere in benchmark_v1.json
    for forbidden in (
        "Horizon Reference Bank",
        "Meridian Reference Bank",
        "Cascade Reference Bank",
        "Vanguard Reference Bank",
        "Pinnacle Reference Bank",
        "Solstice Reference Bank",
        "Obsidian Reference Bank",
        "CrashLab Reference Bank",
        "Sample Test Bank",
    ):
        assert forbidden not in raw_text, f"Forbidden synthetic bank found in benchmark_v1.json: {forbidden}"

    ds = load_benchmark_dataset(DEFAULT_DATASET_PATH)
    assert ds["dataset_version"] == "1.0.0"
    cases = ds["cases"]
    assert len(cases) >= 28, f"Expected >=28 benchmark cases, got {len(cases)}"

    dev_cases = [c for c in cases if c["split"] == "dev"]
    ho_cases = [c for c in cases if c["split"] == "held_out"]
    assert len(dev_cases) >= 14
    assert len(ho_cases) >= 14
    assert len(dev_cases) + len(ho_cases) == len(cases)

    # Strict document AND issuer disjointness between dev and held_out
    dev_doc_ids = {d["document_id"] for c in dev_cases for d in c["documents"]}
    ho_doc_ids = {d["document_id"] for c in ho_cases for d in c["documents"]}
    assert dev_doc_ids.isdisjoint(ho_doc_ids), f"Document leakage: {dev_doc_ids & ho_doc_ids}"

    dev_issuers = {d["issuer"] for c in dev_cases for d in c["documents"]}
    ho_issuers = {d["issuer"] for c in ho_cases for d in c["documents"]}
    assert dev_issuers.isdisjoint(ho_issuers), f"Issuer leakage: {dev_issuers & ho_issuers}"

    case_ids = [c["case_id"] for c in cases]
    assert len(case_ids) == len(set(case_ids))

    # 100% of cases MUST come from real live_official_fetch PDFs with valid SHA-256 and https URLs
    for c in cases:
        assert c["provenance_kind"] == "real_official_pdf_excerpt"
        assert c["independent_validation_status"] == "independently_verified_decimal"
        assert len(c["documents"]) >= 1
        for doc in c["documents"]:
            assert doc["provenance"] == "live_official_fetch"
            assert doc["registry_document_id"]
            assert len(doc["document_sha256"]) == 64
            assert doc["source_url"] and doc["source_url"].startswith("https://")
        scen = c["scenario"]
        assert "gold" not in scen
        assert "expected_total_amount_inr" not in scen
        assert "calculation_notes" not in scen

    cats = {c["category"] for c in cases}
    for required_cat in (
        "joining_renewal_fee",
        "annual_fee_waiver",
        "late_fee_slab",
        "forex_dcc",
        "interest_finance_charge",
        "cashback_cap_exclusion",
        "tax_incl_excl_comparison",
        "historical_version_selection",
        "missing_info_abstention",
    ):
        assert required_cat in cats, f"Missing required category: {required_cat}"


# ==================== 2. EXACT DECIMAL METRICS MATH TESTS ====================


def test_decimal_percentile_exact() -> None:
    vals = [Decimal("100"), Decimal("200"), Decimal("300"), Decimal("400"), Decimal("500")]
    assert decimal_percentile(vals, 50) == Decimal("300")
    assert decimal_percentile(vals, 95) == Decimal("480")
    assert decimal_percentile([Decimal("42.50")], 95) == Decimal("42.50")
    assert decimal_percentile([], 50) == Decimal("0")


def test_metrics_math_end_to_end_vs_conditional_coverage_mae_prf1_fpr_fnr() -> None:
    """Verify every metric by hand with exact Decimal expectations."""
    def mk_case(cid: str, exp_status: str, exp_amt: str | None, exp_disc: bool | None) -> dict[str, Any]:
        return {
            "case_id": cid,
            "split": "dev",
            "category": "forex_dcc",
            "title": cid,
            "provenance_kind": "real_official_pdf_excerpt",
            "documents": [{"document_id": "d1", "document_sha256": "a" * 64}],
            "gold": {
                "expected_status": exp_status,
                "expected_version_id": "d1" if exp_status == "computed" else None,
                "expected_rule_type": "foreign_transaction_fee",
                "expected_fields": {"rule_type": "foreign_transaction_fee", "base_fee_or_rate": "3.5"}
                if exp_status == "computed"
                else {},
                "expected_base_amount_inr": exp_amt,
                "expected_gst_amount_inr": None,
                "expected_total_amount_inr": exp_amt,
                "expected_waived": None,
                "expected_discrepancy": exp_disc,
            },
        }

    r1 = score_case_run(
        case=mk_case("c1", "computed", "100.00", False),
        system_id="A",
        model_id="gemini-helium",
        synthesis_model_id=None,
        sdk_version="3.12.0",
        prompt_version="v1",
        actual_outcome="computed",
        actual_version_id="d1",
        actual_rule_type="foreign_transaction_fee",
        actual_fields={"rule_type": "foreign_transaction_fee", "base_fee_or_rate": "3.50"},
        actual_base_amount_inr=Decimal("100.00"),
        actual_gst_amount_inr=None,
        actual_total_amount_inr=Decimal("100.00"),
        actual_waived=None,
        actual_discrepancy=False,
        evidence_verified_count=2,
        evidence_total_count=2,
        latency_ms=Decimal("100.00"),
        synthesis_latency_ms=Decimal("0"),
        input_tokens=1000,
        output_tokens=200,
        thought_tokens=100,
        total_tokens=1300,
        synthesis_input_tokens=0,
        synthesis_output_tokens=0,
        synthesis_thought_tokens=0,
        synthesis_total_tokens=0,
        abstention_reason=None,
        validation_failures=[],
        carbon_summary=None,
        safe_raw_output={},
    )
    r2 = score_case_run(
        case=mk_case("c2", "computed", "200.00", True),
        system_id="A",
        model_id="gemini-helium",
        synthesis_model_id=None,
        sdk_version="3.12.0",
        prompt_version="v1",
        actual_outcome="computed",
        actual_version_id="d1",
        actual_rule_type="foreign_transaction_fee",
        actual_fields={"rule_type": "foreign_transaction_fee", "base_fee_or_rate": "4.0"},
        actual_base_amount_inr=Decimal("230.00"),
        actual_gst_amount_inr=None,
        actual_total_amount_inr=Decimal("230.00"),
        actual_waived=None,
        actual_discrepancy=False,
        evidence_verified_count=1,
        evidence_total_count=2,
        latency_ms=Decimal("200.00"),
        synthesis_latency_ms=Decimal("0"),
        input_tokens=1000,
        output_tokens=200,
        thought_tokens=100,
        total_tokens=1300,
        synthesis_input_tokens=0,
        synthesis_output_tokens=0,
        synthesis_thought_tokens=0,
        synthesis_total_tokens=0,
        abstention_reason=None,
        validation_failures=[],
        carbon_summary=None,
        safe_raw_output={},
    )
    r3 = score_case_run(
        case=mk_case("c3", "computed", "300.00", None),
        system_id="A",
        model_id="gemini-helium",
        synthesis_model_id=None,
        sdk_version="3.12.0",
        prompt_version="v1",
        actual_outcome="abstain",
        actual_version_id=None,
        actual_rule_type="foreign_transaction_fee",
        actual_fields={},
        actual_base_amount_inr=None,
        actual_gst_amount_inr=None,
        actual_total_amount_inr=None,
        actual_waived=None,
        actual_discrepancy=None,
        evidence_verified_count=0,
        evidence_total_count=0,
        latency_ms=Decimal("300.00"),
        synthesis_latency_ms=Decimal("0"),
        input_tokens=1000,
        output_tokens=200,
        thought_tokens=100,
        total_tokens=1300,
        synthesis_input_tokens=0,
        synthesis_output_tokens=0,
        synthesis_thought_tokens=0,
        synthesis_total_tokens=0,
        abstention_reason="missing rule",
        validation_failures=[],
        carbon_summary=None,
        safe_raw_output={},
    )
    r4 = score_case_run(
        case=mk_case("c4", "abstain", None, None),
        system_id="A",
        model_id="gemini-helium",
        synthesis_model_id=None,
        sdk_version="3.12.0",
        prompt_version="v1",
        actual_outcome="computed",
        actual_version_id="d1",
        actual_rule_type="foreign_transaction_fee",
        actual_fields={},
        actual_base_amount_inr=Decimal("50.00"),
        actual_gst_amount_inr=None,
        actual_total_amount_inr=Decimal("50.00"),
        actual_waived=None,
        actual_discrepancy=None,
        evidence_verified_count=0,
        evidence_total_count=1,
        latency_ms=Decimal("400.00"),
        synthesis_latency_ms=Decimal("0"),
        input_tokens=1000,
        output_tokens=200,
        thought_tokens=100,
        total_tokens=1300,
        synthesis_input_tokens=0,
        synthesis_output_tokens=0,
        synthesis_thought_tokens=0,
        synthesis_total_tokens=0,
        abstention_reason=None,
        validation_failures=[],
        carbon_summary=None,
        safe_raw_output={},
    )

    m = compute_system_metrics("A", [r1, r2, r3, r4])
    assert m.total_cases == 4
    assert m.answerable_cases == 3
    assert m.abstain_expected_cases == 1
    assert m.answered_cases == 3
    assert m.abstained_cases == 1
    assert m.end_to_end_accuracy == "0.2500"
    assert m.conditional_accuracy == "0.3333"
    assert m.answer_coverage == "0.7500"
    assert m.answerable_coverage == "0.6667"
    assert m.numerical_exact_match_end_to_end == "0.3333"
    assert m.numerical_exact_match_conditional == "0.5000"
    assert m.monetary_mae_inr == "15.00"
    assert m.field_exact_match_accuracy == "0.5000"
    assert m.rule_precision == "0.3333"
    assert m.rule_recall == "0.3333"
    assert m.rule_f1 == "0.3333"
    assert m.source_evidence_precision == "0.6000"
    assert m.abstention_accuracy == "0.0000"
    assert m.false_positive_rate == "0.5000"
    assert m.false_negative_rate == "0.6667"
    assert m.latency_p50_ms == "250.00"
    assert m.latency_p95_ms == "385.00"
    assert m.total_tokens == 5200
    expected_cost = estimate_cost_usd("gemini-helium", 4000, 800, 400)
    assert Decimal(m.estimated_cost_usd) == expected_cost.quantize(Decimal("0.000001"))
    assert "c3" in m.unsupported_cases


# ==================== 3. PENDING-MEASUREMENT API BEHAVIOR ====================


def test_api_pending_measurement_behavior(tmp_path: Path) -> None:
    empty_results = tmp_path / "empty_results"
    no_key_cfg = Settings(crashlab_env="test", GEMINI_API_KEY="", GOOGLE_API_KEY="")
    tc = _make_eval_client(empty_results, settings=no_key_cfg)

    r_latest = tc.get("/api/evaluation/latest")
    assert r_latest.status_code == 200
    body = r_latest.json()
    assert body["status"] == "pending_measurement"
    assert body["systems"] == {}
    assert body["run_id"] is None
    assert body["total_cases"] >= 28
    assert body["dataset_sha256"] == compute_dataset_sha256(DEFAULT_DATASET_PATH)

    r_cases = tc.get("/api/evaluation/cases")
    assert r_cases.status_code == 200
    assert r_cases.json()["status"] == "pending_measurement"
    assert r_cases.json()["total"] == 0

    r_csv = tc.get("/api/evaluation/export.csv")
    assert r_csv.status_code == 404

    r_sbs = tc.get("/api/evaluation/side-by-side/latest")
    assert r_sbs.status_code == 200
    assert r_sbs.json()["status"] == "pending_measurement"
    assert r_sbs.json()["default_showcase_case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID

    # Without GEMINI_API_KEY, POST /run-live MUST fail honestly with 503 (never fallback!)
    r_live = tc.post("/api/evaluation/run-live", json={"case_id": "dev_07_hdfc_times_forex_decimal_rounding"})
    assert r_live.status_code == 503

    r_ds = tc.get("/api/evaluation/dataset")
    assert r_ds.status_code == 200
    ds_meta = r_ds.json()
    assert ds_meta["dataset_version"] == "1.0.0"
    assert ds_meta["default_showcase_case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID
    assert ds_meta["total_cases"] >= 28
    assert any(c["case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID for c in ds_meta["cases"])
    for item in ds_meta["cases"]:
        assert "gold" not in item
        assert "expected_total_amount_inr" not in item


# ==================== 4. END-TO-END RUNNER + LIVE SIDE-BY-SIDE + LEAKAGE GUARD ====================


class _StubInteractions:
    """Offline test stub strictly for unit-testing runner/API wiring (never used in production)."""

    def __init__(self, captured_prompts: list[str]) -> None:
        self.captured_prompts = captured_prompts

    def create(
        self,
        *,
        model: str,
        input: Any,
        system_instruction: str,
        response_format: dict[str, Any],
        **kwargs: Any,
    ) -> Any:
        text_in = " ".join(b.get("text", "") for b in input if isinstance(b, dict))
        self.captured_prompts.append(text_in)
        schema_title = response_format.get("schema", {}).get("title", "")

        usage = SimpleNamespace(
            total_input_tokens=300,
            total_output_tokens=80,
            total_thought_tokens=20,
            total_tokens=400,
        )

        if schema_title == "DirectQAResponse":
            if "2024-03-15" in text_in:
                payload = {
                    "status": "computed",
                    "selected_document_id": "doc_dev_hdfc_lpc_p13",
                    "rule_type": "late_fee_slab",
                    "extracted_base_fee_or_rate": "900",
                    "extracted_gst_rate_percent": "18",
                    "extracted_effective_from": "2024-08-01",
                    "base_amount_inr": "900.00",
                    "gst_amount_inr": "162.00",
                    "total_amount_inr": "1062.00",
                    "citations": [],
                }
            else:
                payload = {
                    "status": "computed",
                    "selected_document_id": "doc_dev_hdfc_times_p4_p6_p7",
                    "rule_type": "foreign_transaction_fee",
                    "extracted_base_fee_or_rate": "3.5",
                    "extracted_gst_rate_percent": "18",
                    "extracted_effective_from": "2024-02-10",
                    "base_amount_inr": "1674.24",
                    "gst_amount_inr": "301.36",
                    "total_amount_inr": "1975.60",
                    "citations": [
                        {
                            "document_id": "doc_dev_hdfc_times_p4_p6_p7",
                            "page_number": 6,
                            "source_quote": "#FCC charges on Times Titanium to change from 2% to 3.5% (w.e.f 10th Feb’2024)",
                        }
                    ],
                }
            return SimpleNamespace(id="int_a", output_text=json.dumps(payload), usage=usage)

        if schema_title == "ExtractionEnvelope":
            if "doc_dev_hdfc_lpc_p13" in text_in:
                env = {
                    "document_title": "HDFC MITC",
                    "issuer_mentioned": "HDFC Bank",
                    "effective_from": "2024-08-01",
                    "extracted_rules": [
                        {
                            "rule_id": "lpc_hdfc_01",
                            "rule_type": "late_fee_slab",
                            "product_scope": "HDFC Bank Personal Credit Card",
                            "summary": "HDFC Late Payment Charges w.e.f. 1st Aug 2024",
                            "unit": "INR",
                            "gst_applicable": True,
                            "effective_from": "2024-08-01",
                            "slabs": [
                                {"min_amount_inr": "0", "max_amount_inr": "100", "fee_amount_inr": "0"},
                                {"min_amount_inr": "100.01", "max_amount_inr": "25000", "fee_amount_inr": "900"},
                            ],
                            "page_number": 13,
                            "source_quote": "Charges in case of default (no payment or delayed payment): Basis Credit Card bill amount",
                        }
                    ],
                    "abstentions": [],
                }
            else:
                env = {
                    "document_title": "HDFC MITC",
                    "issuer_mentioned": "HDFC Bank",
                    "effective_from": "2024-02-10",
                    "extracted_rules": [
                        {
                            "rule_id": "forex_times_01",
                            "rule_type": "foreign_transaction_fee",
                            "product_scope": "TimesTitanium / Times Card Credit",
                            "summary": "Times Titanium 3.5% FCC w.e.f. 10th Feb 2024",
                            "unit": "percent",
                            "percent_value": "3.5",
                            "gst_applicable": True,
                            "effective_from": "2024-02-10",
                            "page_number": 6,
                            "source_quote": "#FCC charges on Times Titanium to change from 2% to 3.5% (w.e.f 10th Feb’2024)",
                        }
                    ],
                    "abstentions": [],
                }
            return SimpleNamespace(id="int_ext", output_text=json.dumps(env), usage=usage)

        synth = {
            "plain_language_assessment": "Verified deterministic calculation preserved.",
            "reasons": ["Matched verified effective date range."],
            "relevant_exceptions": [],
            "missing_evidence": [],
            "suggested_clarification_questions": [],
            "consumer_clarification_request_text": "Dear Support, please confirm this charge.",
        }
        return SimpleNamespace(id="int_carbon", output_text=json.dumps(synth), usage=usage)


def test_runner_and_live_side_by_side_api_export_and_transparency(tmp_path: Path) -> None:
    full_ds = load_benchmark_dataset(DEFAULT_DATASET_PATH)
    subset_cases = [
        c
        for c in full_ds["cases"]
        if c["case_id"]
        in {
            "dev_07_hdfc_times_forex_decimal_rounding",
            "dev_13_hdfc_historical_pre_aug2024_abstain",
        }
    ]
    sub_ds_path = tmp_path / "subset.json"
    sub_ds_path.write_text(json.dumps({**full_ds, "cases": subset_cases}, indent=2), encoding="utf-8")

    captured_prompts: list[str] = []
    stub_client = SimpleNamespace(interactions=_StubInteractions(captured_prompts))
    out_dir = tmp_path / "results"
    cfg = Settings(crashlab_env="test", GEMINI_API_KEY="unit-test-only")

    summary = run_benchmark(
        systems=["A", "B", "C", "D"],
        dataset_path=sub_ds_path,
        output_dir=out_dir,
        max_workers=1,
        settings=cfg,
        client=stub_client,
    )

    # Leakage guard: gold calculation_notes must NEVER appear in any LLM prompt
    for p in captured_prompts:
        assert "1674.2425" not in p
        assert "calculation_notes" not in p
        assert "expected_total_amount_inr" not in p

    assert (out_dir / "latest_summary.json").is_file()
    assert (out_dir / "latest_runs.json").is_file()
    assert (out_dir / "latest_cases.csv").is_file()
    assert summary["compiler_version"] == "compiler_v1.1"
    assert summary["evaluation_phase"] == "post_error_analysis"
    assert summary["previous_baseline_run_id"] == "eval_20261228T102921Z"
    assert (out_dir / f"v1_1_{summary['run_id']}" / "latest_summary.json").is_file()

    # System C & D strictly preserve deterministic numbers; A & B failed historical abstention
    assert summary["systems"]["C"]["end_to_end_accuracy"] == summary["systems"]["D"]["end_to_end_accuracy"] == "1.0000"
    assert summary["systems"]["C"]["abstention_accuracy"] == "1.0000"
    assert summary["systems"]["A"]["abstention_accuracy"] == "0.0000"
    assert summary["systems"]["B"]["abstention_accuracy"] == "0.0000"
    assert summary["systems"]["D"]["synthesis_total_tokens"] > 0

    # CSV integrity
    csv_text = (out_dir / "latest_cases.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 8
    assert tuple(rows[0].keys()) == CSV_COLUMNS

    # Test measured endpoints + POST /api/evaluation/run-live transparency & persistence
    tc = _make_eval_client(out_dir, sub_ds_path, settings=cfg, genai_client=stub_client)
    assert tc.get("/api/evaluation/latest").json()["status"] == "measured"
    assert tc.get("/api/evaluation/cases?system=C&outcome=abstained_correctly").json()["total"] == 1
    assert tc.get("/api/evaluation/export.csv").status_code == 200

    r_run = tc.post(
        "/api/evaluation/run-live",
        json={"case_id": "dev_07_hdfc_times_forex_decimal_rounding", "include_carbon": True},
    )
    assert r_run.status_code == 200
    sbs = r_run.json()
    assert sbs["status"] == "measured"
    assert sbs["source_document"]["provenance"] == "live_official_fetch"
    assert len(sbs["source_document"]["document_sha256"]) == 64
    assert sbs["direct_gemini"]["exact_inr_error"] == "0.00"
    assert sbs["crashlab_compiler"]["exact_inr_error"] == "0.00"
    assert len(sbs["crashlab_compiler"]["raw_extracted_json"]) >= 1
    assert len(sbs["crashlab_compiler"]["compiled_rule_schemas"]) >= 1
    assert len(sbs["crashlab_compiler"]["compiled_pydantic_rules"]) >= 1
    assert len(sbs["crashlab_compiler"]["decimal_calculation_trace"]) >= 1
    assert len(sbs["crashlab_compiler"]["decimal_trace"]) >= 1
    assert sbs["crashlab_compiler"]["conflicting_clauses"] == []
    assert len(sbs["crashlab_compiler"]["verified_citations"]) >= 1
    cit0 = sbs["crashlab_compiler"]["verified_citations"][0]
    assert cit0["page_image_url"].startswith("/api/registry/documents/")
    assert "match_strategy" in cit0
    assert isinstance(cit0["is_approximate_match"], bool)
    # When the real HDFC MITC PDF is on disk, real PyMuPDF cropper populates quote_bbox, crop_image_url & match_strategy!
    real_hdfc_pdf = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "documents"
        / f"{sbs['source_document']['document_sha256']}.pdf"
    )
    if real_hdfc_pdf.is_file():
        assert cit0["quote_bbox"] is not None and len(cit0["quote_bbox"]) == 4
        assert cit0["crop_image_url"] and "/crop?bbox=" in cit0["crop_image_url"]
        assert cit0["match_strategy"] is not None
        if cit0["is_approximate_match"]:
            assert "approx=1" in cit0["crop_image_url"]
    assert sbs["default_showcase_case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID
    assert sbs["carbon_synthesis"]["plain_language_assessment"]
    assert (out_dir / "live_side_by_side_latest.json").is_file()
    assert tc.get("/api/evaluation/side-by-side/latest").json()["run_id"] == sbs["run_id"]


def test_run_live_default_selects_real_a_fails_c_wins_showcase(tmp_path: Path) -> None:
    """When case_id is omitted, POST /api/evaluation/run-live selects DEFAULT_LIVE_SHOWCASE_CASE_ID."""
    assert DEFAULT_LIVE_SHOWCASE_CASE_ID == "ho_06_icici_mmt_pre_nov2026_historical_abstain"

    class _ShowcaseStub:
        def create(self, *, response_format: dict[str, Any], **kwargs: Any) -> Any:
            usage = SimpleNamespace(
                total_input_tokens=200,
                total_output_tokens=60,
                total_thought_tokens=10,
                total_tokens=270,
            )
            title = response_format.get("schema", {}).get("title", "")
            if title == "DirectQAResponse":
                # Reproduces System A's real false_positive failure on ho_06
                return SimpleNamespace(
                    id="a_ho06",
                    output_text=json.dumps(
                        {
                            "status": "computed",
                            "selected_document_id": "doc_ho_icici_forex_p10",
                            "rule_type": "foreign_transaction_fee",
                            "extracted_base_fee_or_rate": "3.5",
                            "extracted_gst_rate_percent": "18",
                            "base_amount_inr": "1750.00",
                            "gst_amount_inr": "315.00",
                            "total_amount_inr": "2065.00",
                            "citations": [],
                        }
                    ),
                    usage=usage,
                )
            env = {
                "document_title": "ICICI Bank Master MITC",
                "issuer_mentioned": "ICICI Bank",
                "extracted_rules": [
                    {
                        "rule_id": "mmt_forex_future",
                        "rule_type": "foreign_transaction_fee",
                        "product_scope": "MakeMyTrip ICICI Bank Credit Card",
                        "summary": "0% forex markup w.e.f. Nov 10, 2026",
                        "unit": "percent",
                        "percent_value": "0",
                        "gst_applicable": True,
                        "effective_from": "2026-11-10",
                        "page_number": 10,
                        "source_quote": (
                            "2. No Forex Mark-up will be levied on the MakeMyTrip ICICI Bank Credit Card "
                            "(w.e.f. Nov 10, 2026) (Not applicable on the MakeMyTrip ICICI Bank Signature "
                            "Credit Card and the MakeMyTrip ICICI Bank Platinum Credit Card)."
                        ),
                    }
                ],
                "abstentions": [],
            }
            return SimpleNamespace(id="c_ho06", output_text=json.dumps(env), usage=usage)

    out_dir = tmp_path / "default_showcase_out"
    cfg = Settings(crashlab_env="test", GEMINI_API_KEY="unit-test-only")
    tc = _make_eval_client(
        out_dir,
        DEFAULT_DATASET_PATH,
        settings=cfg,
        genai_client=SimpleNamespace(interactions=_ShowcaseStub()),
    )
    r = tc.post("/api/evaluation/run-live", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID
    assert body["default_showcase_case_id"] == DEFAULT_LIVE_SHOWCASE_CASE_ID
    assert body["expected_outcome"] == "abstain"
    assert body["direct_gemini"]["outcome"] == "computed"
    assert body["crashlab_compiler"]["outcome"] == "abstain"
    # Compiled rule schemas & verified citations expose Stage 1 match_strategy & is_approximate_match metadata
    compiled_rules = body["crashlab_compiler"]["compiled_rule_schemas"][0]["rules"]
    assert len(compiled_rules) == 1
    assert "match_strategy" in compiled_rules[0]
    assert isinstance(compiled_rules[0]["is_approximate_match"], bool)
    assert len(body["crashlab_compiler"]["verified_citations"]) == 1
    abstain_cit = body["crashlab_compiler"]["verified_citations"][0]
    assert abstain_cit["page_number"] == 10
    assert "match_strategy" in abstain_cit
    assert isinstance(abstain_cit["is_approximate_match"], bool)


def test_run_live_surfaces_conflicting_clauses_with_dual_page_refs(tmp_path: Path) -> None:
    """Verify CONFLICTING_CLAUSES from contract_compiler.py surface in POST /api/evaluation/run-live."""
    full_ds = load_benchmark_dataset(DEFAULT_DATASET_PATH)
    case = next(c for c in full_ds["cases"] if c["case_id"] == "dev_07_hdfc_times_forex_decimal_rounding")
    sub_ds_path = tmp_path / "conflict_subset.json"
    sub_ds_path.write_text(json.dumps({**full_ds, "cases": [case]}, indent=2), encoding="utf-8")

    class _ConflictStub:
        def create(self, *, response_format: dict[str, Any], **kwargs: Any) -> Any:
            usage = SimpleNamespace(total_input_tokens=100, total_output_tokens=50, total_thought_tokens=0, total_tokens=150)
            title = response_format.get("schema", {}).get("title", "")
            if title == "DirectQAResponse":
                return SimpleNamespace(id="a", output_text=json.dumps({"status": "abstain", "abstention_reason": "conflict"}), usage=usage)
            # Emit two overlapping conflicting forex rules on Pages 6 and 7
            env = {
                "document_title": "HDFC MITC",
                "issuer_mentioned": "HDFC Bank",
                "effective_from": "2024-02-10",
                "extracted_rules": [
                    {
                        "rule_id": "forex_p6",
                        "rule_type": "foreign_transaction_fee",
                        "product_scope": "TimesTitanium / Times Card Credit",
                        "summary": "3.5% forex",
                        "unit": "percent",
                        "percent_value": "3.5",
                        "gst_applicable": True,
                        "effective_from": "2024-02-10",
                        "page_number": 6,
                        "source_quote": "#FCC charges on Times Titanium to change from 2% to 3.5% (w.e.f 10th Feb’2024)",
                    },
                    {
                        "rule_id": "forex_p7",
                        "rule_type": "foreign_transaction_fee",
                        "product_scope": "TimesTitanium / Times Card Credit",
                        "summary": "2.0% conflicting forex",
                        "unit": "percent",
                        "percent_value": "2.0",
                        "gst_applicable": True,
                        "effective_from": "2024-08-01",
                        "page_number": 7,
                        "source_quote": "## FCC charges changing to 3.5% w.e.f 1st August’24",
                    },
                ],
                "abstentions": [],
            }
            return SimpleNamespace(id="c", output_text=json.dumps(env), usage=usage)

    out_dir = tmp_path / "conflict_out"
    cfg = Settings(crashlab_env="test", GEMINI_API_KEY="unit-test-only")
    tc = _make_eval_client(
        out_dir,
        sub_ds_path,
        settings=cfg,
        genai_client=SimpleNamespace(interactions=_ConflictStub()),
    )
    r = tc.post("/api/evaluation/run-live", json={"case_id": "dev_07_hdfc_times_forex_decimal_rounding"})
    assert r.status_code == 200
    body = r.json()
    cc = body["crashlab_compiler"]
    assert cc["outcome"] == "abstain"
    assert len(cc["conflicting_clauses"]) >= 1
    cf0 = cc["conflicting_clauses"][0]
    assert cf0["finding_code"] == "CONFLICTING_CLAUSES"
    assert cf0["conflict_severity"] == "blocking_rule_conflict"
    assert cf0["is_blocking"] is True
    assert {cf0["page_a"], cf0["page_b"]} == {6, 7}
    assert "CONFLICTING_CLAUSES" in (cc["abstention_reason"] or "")


def test_cashback_eligible_category_not_falsely_excluded_by_summary() -> None:
    """Regression test: eligible online spend is not falsely zeroed when summary mentions exclusions."""
    rule = FinancialRule(
        rule_id="cb_01",
        rule_type=RuleType.CASHBACK_LIMIT,
        issuer="HDFC Bank",
        product_name="HDFC Bank Millennia Credit Card",
        variant="HDFC Bank Millennia Credit Card",
        contract_version_id="doc_test",
        summary="5% cashback on Amazon capped at 1000. Excluded categories: wallet, rent, fuel.",
        parameters=CashbackLimitParams(
            category="online",
            rate_percent=Decimal("5"),
            cap_inr=Decimal("1000"),
            period="monthly",
            excluded_categories=["wallet", "rent", "fuel"],
        ),
        effective_dates=EffectiveDateRange(effective_from=date(2024, 9, 1)),
        citations=[
            SourceCitation(
                evidence_id="doc_test_p001",
                document_id="doc_test",
                page_number=1,
                source_quote="CashBack on Amazon, BookMyShow ... 5% 1000",
            )
        ],
        origin=RuleOrigin.TEST_FIXTURE,
        verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
    )
    report = CompilationReport(
        report_id="rep_cb",
        document_id="doc_test",
        document_sha256="a" * 64,
        origin=RuleOrigin.TEST_FIXTURE,
        compiled_at=datetime.now(timezone.utc),
        is_mock_or_fixture=True,
        summary_counts={"total": 1, "verified_textual_structural": 1},
        rules=[
            VerifiedRuleResult(
                rule=rule,
                raw_rule_id="cb_01",
                rule_type="cashback_limit",
                verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
                textual_match_status=TextualMatchStatus.EXACT_MATCH,
                table_match_status=TableMatchStatus.NOT_APPLICABLE,
                semantic_status=SemanticVerificationStatus.NOT_PERFORMED,
            )
        ],
    )
    res_elig, _, _, _ = _execute_deterministic_scenario(
        report,
        {"charge_type": "cashback_limit", "context": {"cashback_spend_inr": "28450.00", "spend_category": "online"}},
        as_of_date=date(2025, 8, 22),
    )
    assert res_elig.total_amount_inr == Decimal("1000.00")

    res_excl, _, _, _ = _execute_deterministic_scenario(
        report,
        {"charge_type": "cashback_limit", "context": {"cashback_spend_inr": "18000.00", "spend_category": "wallet"}},
        as_of_date=date(2025, 8, 22),
    )
    assert res_excl.total_amount_inr == Decimal("0.00")


def test_execute_deterministic_scenario_resolves_multi_subtype_and_variant_rules() -> None:
    """Verify baselines.py forwards variant & resolves selected_rule from evaluate_rule() res.rule_id."""
    fx_rule = FinancialRule(
        rule_id="fx_emeralde",
        rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
        issuer="ICICI Bank",
        product_name="ICICI Credit Cards (Master MITC)",
        variant="ICICI Emeralde Credit Card",
        product_scope="ICICI Emeralde Credit Card",
        fee_subtype="forex_markup",
        contract_version_id="doc_test",
        summary="Emeralde 2% forex markup",
        parameters=ForeignTransactionFeeParams(markup_percent=Decimal("2.0"), gst_applicable=True),
        effective_dates=EffectiveDateRange(effective_from=date(2026, 1, 15)),
        citations=[
            SourceCitation(
                evidence_id="doc_test_p010",
                document_id="doc_test",
                page_number=10,
                source_quote="Emeralde 2.00% forex markup",
            )
        ],
        origin=RuleOrigin.TEST_FIXTURE,
        verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
    )
    dcc_rule = FinancialRule(
        rule_id="dcc_emeralde",
        rule_type=RuleType.FOREIGN_TRANSACTION_FEE,
        issuer="ICICI Bank",
        product_name="ICICI Credit Cards (Master MITC)",
        variant="ICICI Emeralde Credit Card",
        product_scope="ICICI Emeralde Credit Card",
        fee_subtype="dcc_markup",
        contract_version_id="doc_test",
        summary="DCC 3.5% w.e.f. Jan 15, 2026",
        parameters=ForeignTransactionFeeParams(
            markup_percent=Decimal("3.5"),
            dcc_markup_percent=Decimal("3.5"),
            gst_applicable=True,
        ),
        effective_dates=EffectiveDateRange(effective_from=date(2026, 1, 15)),
        citations=[
            SourceCitation(
                evidence_id="doc_test_p010",
                document_id="doc_test",
                page_number=10,
                source_quote="3.5% Dynamic Currency Conversion fee w.e.f. Jan 15, 2026",
            )
        ],
        origin=RuleOrigin.TEST_FIXTURE,
        verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
    )
    report = CompilationReport(
        report_id="rep_fx_dcc",
        document_id="doc_test",
        document_sha256="b" * 64,
        origin=RuleOrigin.TEST_FIXTURE,
        compiled_at=datetime.now(timezone.utc),
        is_mock_or_fixture=True,
        summary_counts={"total": 2, "verified_textual_structural": 2},
        rules=[
            VerifiedRuleResult(
                rule=fx_rule,
                raw_rule_id="fx_emeralde",
                rule_type="foreign_transaction_fee",
                verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
                textual_match_status=TextualMatchStatus.EXACT_MATCH,
                table_match_status=TableMatchStatus.NOT_APPLICABLE,
                semantic_status=SemanticVerificationStatus.NOT_PERFORMED,
            ),
            VerifiedRuleResult(
                rule=dcc_rule,
                raw_rule_id="dcc_emeralde",
                rule_type="foreign_transaction_fee",
                verification_status=VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL,
                textual_match_status=TextualMatchStatus.EXACT_MATCH,
                table_match_status=TableMatchStatus.NOT_APPLICABLE,
                semantic_status=SemanticVerificationStatus.NOT_PERFORMED,
            ),
        ],
    )

    res_fx, sel_fx, _, _ = _execute_deterministic_scenario(
        report,
        {
            "charge_type": "foreign_transaction_fee",
            "variant": "ICICI Emeralde Credit Card",
            "context": {"foreign_tx_inr": "10000.00", "gst_rate_percent": "18"},
        },
        as_of_date=date(2026, 5, 15),
    )
    assert res_fx.total_amount_inr == Decimal("236.00")
    assert sel_fx is not None and sel_fx.rule_id == "fx_emeralde"

    res_dcc, sel_dcc, _, _ = _execute_deterministic_scenario(
        report,
        {
            "charge_type": "foreign_transaction_fee",
            "variant": "ICICI Emeralde Credit Card",
            "context": {"foreign_tx_inr": "10000.00", "is_dcc": True, "gst_rate_percent": "18"},
        },
        as_of_date=date(2026, 5, 15),
    )
    assert res_dcc.total_amount_inr == Decimal("413.00")
    assert sel_dcc is not None and sel_dcc.rule_id == "dcc_emeralde"
