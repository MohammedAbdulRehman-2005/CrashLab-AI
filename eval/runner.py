"""Reproducible CLI evaluation runner for CrashLab AI v3.

Usage:
    python -m eval.runner --systems A,B,C,D --output-dir eval/results
    python -m eval.runner --systems A,D --smoke
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from backend.config import Settings, get_settings
from backend.gemini.client import build_genai_client
from eval import (
    COMPILER_VERSION,
    DATASET_VERSION,
    EVALUATION_PHASE,
    PREVIOUS_BASELINE_RUN_ID,
    PROMPT_VERSION,
)
from eval.baselines import (
    SystemExecutionOutput,
    extract_case_documents,
    run_system_a,
    run_system_b,
    run_system_c,
    run_system_d,
)
from eval.metrics import (
    CaseRunRecord,
    build_evaluation_summary,
    compute_dataset_sha256,
    render_cases_csv,
    score_case_run,
)

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "dataset" / "benchmark_v1.json"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "results"


def _get_genai_sdk_version() -> str:
    try:
        return importlib.metadata.version("google-genai")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def load_benchmark_dataset(dataset_path: Path) -> dict[str, Any]:
    return json.loads(dataset_path.read_text(encoding="utf-8"))


def _execute_single_case(
    case: dict[str, Any],
    *,
    systems: list[Literal["A", "B", "C", "D"]],
    client: Any,
    settings: Settings,
    sdk_version: str,
) -> list[CaseRunRecord]:
    """Run requested baselines on a single benchmark case without passing `gold` to LLMs."""
    # Structural leakage guard: extract ONLY documents & scenario before calling any baseline!
    documents = case["documents"]
    scenario = case["scenario"]

    outputs: list[SystemExecutionOutput] = []

    if "A" in systems:
        outputs.append(
            run_system_a(client, settings, documents=documents, scenario=scenario)
        )

    need_extraction = any(s in systems for s in ("B", "C", "D"))
    if need_extraction:
        bundles = extract_case_documents(
            client, settings, documents=documents, scenario=scenario
        )
        if "B" in systems:
            outputs.append(
                run_system_b(bundles, settings, scenario=scenario)
            )
        c_out: SystemExecutionOutput | None = None
        c_handoff: dict[str, Any] = {}
        if "C" in systems or "D" in systems:
            c_out, c_handoff = run_system_c(bundles, settings, scenario=scenario)
            if "C" in systems:
                outputs.append(c_out)
        if "D" in systems and c_out is not None:
            outputs.append(
                run_system_d(client, settings, c_output=c_out, c_handoff=c_handoff)
            )

    records: list[CaseRunRecord] = []
    for out in outputs:
        records.append(
            score_case_run(
                case=case,
                system_id=out.system_id,
                model_id=out.model_id,
                synthesis_model_id=out.synthesis_model_id,
                sdk_version=sdk_version,
                prompt_version=PROMPT_VERSION,
                actual_outcome=out.actual_outcome,
                actual_version_id=out.actual_version_id,
                actual_rule_type=out.actual_rule_type,
                actual_fields=out.actual_fields,
                actual_base_amount_inr=out.actual_base_amount_inr,
                actual_gst_amount_inr=out.actual_gst_amount_inr,
                actual_total_amount_inr=out.actual_total_amount_inr,
                actual_waived=out.actual_waived,
                actual_discrepancy=out.actual_discrepancy,
                evidence_verified_count=out.evidence_verified_count,
                evidence_total_count=out.evidence_total_count,
                latency_ms=out.latency_ms,
                synthesis_latency_ms=out.synthesis_latency_ms,
                input_tokens=out.input_tokens,
                output_tokens=out.output_tokens,
                thought_tokens=out.thought_tokens,
                total_tokens=out.total_tokens,
                synthesis_input_tokens=out.synthesis_input_tokens,
                synthesis_output_tokens=out.synthesis_output_tokens,
                synthesis_thought_tokens=out.synthesis_thought_tokens,
                synthesis_total_tokens=out.synthesis_total_tokens,
                abstention_reason=out.abstention_reason,
                validation_failures=out.validation_failures,
                carbon_summary=out.carbon_summary,
                raw_extracted_json=out.raw_extracted_json,
                compiled_rule_schemas=out.compiled_rule_schemas,
                decimal_calculation_trace=out.decimal_calculation_trace,
                verified_citations=out.verified_citations,
                safe_raw_output=out.safe_raw_output,
            )
        )
    return records


def run_benchmark(
    *,
    systems: list[Literal["A", "B", "C", "D"]],
    dataset_path: Path = DEFAULT_DATASET_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    smoke: bool = False,
    split_filter: Literal["dev", "held_out"] | None = None,
    max_workers: int = 4,
    settings: Settings | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Execute reproducible benchmark and export summary JSON, runs JSON, and cases CSV."""
    cfg = settings or get_settings()
    genai_client = client if client is not None else build_genai_client(cfg)
    sdk_version = _get_genai_sdk_version()

    dataset = load_benchmark_dataset(dataset_path)
    dataset_sha = compute_dataset_sha256(dataset_path)
    dataset_version = str(dataset.get("dataset_version", DATASET_VERSION))
    cases: list[dict[str, Any]] = list(dataset["cases"])

    if split_filter is not None:
        cases = [c for c in cases if c["split"] == split_filter]
    if smoke:
        # Representative 4-case real-PDF smoke subset: 2 dev (HDFC) + 2 held_out (ICICI + SBI)
        smoke_ids = {
            "dev_07_hdfc_times_forex_decimal_rounding",
            "dev_13_hdfc_historical_pre_aug2024_abstain",
            "ho_01_icici_emeralde_forex_2pct",
            "ho_12_sbi_mitc_undated_cash_advance_abstain",
        }
        selected = [c for c in cases if c["case_id"] in smoke_ids]
        cases = selected if selected else cases[:4]

    run_ts = datetime.now(timezone.utc)
    run_id = f"eval_{run_ts.strftime('%Y%m%dT%H%M%SZ')}"
    run_ts_iso = run_ts.isoformat()

    all_records: list[CaseRunRecord] = []
    case_order = {c["case_id"]: idx for idx, c in enumerate(cases)}

    if max_workers <= 1 or len(cases) <= 1:
        for idx, case in enumerate(cases, start=1):
            print(f"[{idx}/{len(cases)}] Running {case['case_id']} ({case['split']})...", flush=True)
            all_records.extend(
                _execute_single_case(
                    case,
                    systems=systems,
                    client=genai_client,
                    settings=cfg,
                    sdk_version=sdk_version,
                )
            )
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {
                pool.submit(
                    _execute_single_case,
                    case,
                    systems=systems,
                    client=genai_client,
                    settings=cfg,
                    sdk_version=sdk_version,
                ): case
                for case in cases
            }
            done_cnt = 0
            for fut in as_completed(futs):
                case = futs[fut]
                done_cnt += 1
                recs = fut.result()
                all_records.extend(recs)
                statuses = ", ".join(f"{r.system_id}:{r.outcome_classification}" for r in recs)
                print(
                    f"[{done_cnt}/{len(cases)}] {case['case_id']} ({case['split']}) -> {statuses}",
                    flush=True,
                )

    sys_order = {"A": 0, "B": 1, "C": 2, "D": 3}
    all_records.sort(key=lambda r: (case_order.get(r.case_id, 9999), sys_order[r.system_id]))

    summary = build_evaluation_summary(
        run_id=run_id,
        run_timestamp_utc=run_ts_iso,
        dataset_version=dataset_version,
        dataset_sha256=dataset_sha,
        sdk_version=sdk_version,
        prompt_version=PROMPT_VERSION,
        extraction_model=cfg.gemini_model_primary,
        synthesis_model=cfg.gemini_model_reasoning,
        records=all_records,
        compiler_version=COMPILER_VERSION,
        evaluation_phase=EVALUATION_PHASE,
        previous_baseline_run_id=PREVIOUS_BASELINE_RUN_ID,
    )

    runs_payload = {
        "status": "measured",
        "compiler_version": COMPILER_VERSION,
        "evaluation_phase": EVALUATION_PHASE,
        "previous_baseline_run_id": PREVIOUS_BASELINE_RUN_ID,
        "run_id": run_id,
        "run_timestamp_utc": run_ts_iso,
        "dataset_version": dataset_version,
        "dataset_sha256": dataset_sha,
        "sdk_version": sdk_version,
        "prompt_version": PROMPT_VERSION,
        "systems_evaluated": systems,
        "total_records": len(all_records),
        "cases": [r.model_dump(mode="json") for r in all_records],
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    summary_text = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    runs_text = json.dumps(runs_payload, indent=2, ensure_ascii=False) + "\n"
    csv_text = render_cases_csv(all_records)

    (output_dir / "latest_summary.json").write_text(summary_text, encoding="utf-8")
    (output_dir / "latest_runs.json").write_text(runs_text, encoding="utf-8")
    (output_dir / "latest_cases.csv").write_text(csv_text, encoding="utf-8")

    # Preserve a clean versioned archive snapshot on full non-smoke runs
    if not smoke and split_filter is None:
        ver_prefix = COMPILER_VERSION.replace("compiler_", "").replace(".", "_")
        archive_dir = output_dir / f"{ver_prefix}_{run_id}"
        archive_dir.mkdir(parents=True, exist_ok=True)
        (archive_dir / "latest_summary.json").write_text(summary_text, encoding="utf-8")
        (archive_dir / "latest_runs.json").write_text(runs_text, encoding="utf-8")
        (archive_dir / "latest_cases.csv").write_text(csv_text, encoding="utf-8")

    print("\n=== EVALUATION SUMMARY ===", flush=True)
    print(f"Run ID: {run_id} | Dataset v{dataset_version} ({dataset_sha[:12]}...) | SDK google-genai {sdk_version}")
    for sid, m in summary["systems"].items():
        print(
            f"  System {sid}: E2E={m['end_to_end_accuracy']} Cond={m['conditional_accuracy']} "
            f"Cov={m['answer_coverage']} NumE2E={m['numerical_exact_match_end_to_end']} "
            f"MAE=INR {m['monetary_mae_inr']} EvPrec={m['source_evidence_precision']} "
            f"VerAcc={m['contract_version_selection_accuracy']} AbstAcc={m['abstention_accuracy']} "
            f"FPR={m['false_positive_rate']} FNR={m['false_negative_rate']} "
            f"P50={m['latency_p50_ms']}ms P95={m['latency_p95_ms']}ms "
            f"Tokens={m['total_tokens']} EstCost=${m['estimated_cost_usd']}"
        )
    return summary


def _parse_systems(raw: str) -> list[Literal["A", "B", "C", "D"]]:
    valid = {"A", "B", "C", "D"}
    out: list[Literal["A", "B", "C", "D"]] = []
    for part in raw.split(","):
        s = part.strip().upper()
        if not s:
            continue
        if s not in valid:
            raise argparse.ArgumentTypeError(f"Invalid system {s!r}; choose from A,B,C,D.")
        if s not in out:
            out.append(s)  # type: ignore[arg-type]
    if not out:
        raise argparse.ArgumentTypeError("At least one system must be specified.")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CrashLab AI v3 Reproducible Evaluation Runner")
    parser.add_argument(
        "--systems",
        type=_parse_systems,
        default=_parse_systems("A,B,C,D"),
        help="Comma-separated systems to evaluate (subset of A,B,C,D). Default: A,B,C,D",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to benchmark JSON dataset.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write latest_summary.json, latest_runs.json, latest_cases.csv.",
    )
    parser.add_argument(
        "--split",
        choices=["dev", "held_out"],
        default=None,
        help="Optional split filter (dev or held_out).",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run a fast 4-case smoke subset instead of the full benchmark.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Parallel worker threads for live API calls (default: 4).",
    )
    args = parser.parse_args(argv)
    run_benchmark(
        systems=args.systems,
        dataset_path=args.dataset,
        output_dir=args.output_dir,
        smoke=args.smoke,
        split_filter=args.split,
        max_workers=max(1, min(args.workers, 8)),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
