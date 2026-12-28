"""Phase 2 Controlled Model-vs-Architecture Ablation Runner on CFCR-Bench-v2-Blind.

Evaluates 5 controlled variants on frozen compiler tag `compiler-v1.2-frozen`
against `eval/dataset/benchmark_test_v2.json` (56 out-of-distribution cases
across 3 unseen Indian credit card issuers: Axis Bank, Standard Chartered Bank
India, and AU Small Finance Bank):

  1. A_frontier : Direct QA with flagship reasoning model (`gemini-4-carbon`)
  2. A_fast     : Direct QA with fast extraction model (`gemini-helium`)
  3. B_fast     : Structured extraction (`gemini-helium`) + Decimal execution
                  (no Evidence Verifier, no strict date-aware Version Matcher)
  4. C_fast     : Full CrashLab Compiler (`gemini-helium` only: Evidence
                  Verifier + strict date-aware Version Matcher + Decimal)
  5. D_full     : CrashLab Compiler (`gemini-helium`) + `gemini-4-carbon`
                  synthesis (preserving C_fast deterministic numbers verbatim)

Scientific hygiene guarantees:
  - Passes ONLY `case["documents"]` and `case["scenario"]` to LLM calls
    (strict zero `gold` prompt leakage).
  - Shares the single `extract_case_documents` (`gemini-helium`) call per case
    across B_fast, C_fast, and D_full (exact controlled protocol).
  - Per-case thread-safe JSONL disk checkpointing (`checkpoint_cases.jsonl`)
    with polite exponential-backoff retries on transient API errors.
  - Never prints or logs API keys or credentials.

Usage:
    python -m eval.runners.run_phase2_ablation
    python -m eval.runners.run_phase2_ablation --workers 4
    python -m eval.runners.run_phase2_ablation --finalize-only
"""

from __future__ import annotations

import argparse
import csv
import importlib.metadata
import io
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from backend.config import Settings, get_settings
from backend.gemini.client import build_genai_client
from eval import PROMPT_VERSION
from eval.baselines import (
    ExtractedDocBundle,
    SystemExecutionOutput,
    extract_case_documents,
    run_system_a,
    run_system_b,
    run_system_c,
    run_system_d,
)
from eval.metrics import (
    CSV_COLUMNS,
    PRICING_TABLE,
    CaseRunRecord,
    compute_dataset_sha256,
    compute_system_metrics,
    score_case_run,
)
from eval.selective_prediction import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_BOOTSTRAP_SEED,
    DEFAULT_CALIBRATION_BINS,
    build_selective_prediction_report,
    derive_case_confidence,
    export_selective_prediction_csv,
    export_selective_prediction_json,
    format_latex_ablation_table,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_PATH = REPO_ROOT / "eval" / "dataset" / "benchmark_test_v2.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "eval" / "results" / "phase2_blind"
COMPILER_GIT_TAG = "compiler-v1.2-frozen"
FALLBACK_COMPILER_COMMIT = "5051f81"

VariantId = Literal["A_frontier", "A_fast", "B_fast", "C_fast", "D_full"]
BaseSystemId = Literal["A", "B", "C", "D"]

VARIANT_ORDER: tuple[VariantId, ...] = (
    "A_frontier",
    "A_fast",
    "B_fast",
    "C_fast",
    "D_full",
)

VARIANT_TO_BASE_SYSTEM: dict[VariantId, BaseSystemId] = {
    "A_frontier": "A",
    "A_fast": "A",
    "B_fast": "B",
    "C_fast": "C",
    "D_full": "D",
}

VARIANT_LABELS: dict[str, str] = {
    "A_frontier": "A_frontier (Carbon Direct QA)",
    "A_fast": "A_fast (Helium Direct QA)",
    "B_fast": "B_fast (Helium Struct.+Dec.)",
    "C_fast": "C_fast (Helium Compiler)",
    "D_full": "D_full (Helium+Carbon Full)",
}

VARIANT_DESCRIPTIONS: dict[str, str] = {
    "A_frontier": (
        "Direct QA & calculation using flagship reasoning model (gemini-4-carbon) "
        "without deterministic interpreter, Evidence Verifier, or Version Matcher."
    ),
    "A_fast": (
        "Direct QA & calculation using fast extraction model (gemini-helium) "
        "without deterministic interpreter, Evidence Verifier, or Version Matcher."
    ),
    "B_fast": (
        "Structured rule extraction (gemini-helium) + deterministic Decimal interpreter "
        "(no Evidence Verifier, no conflict detector, no strict date-aware Version Matcher)."
    ),
    "C_fast": (
        "Full frozen CrashLab Compiler (gemini-helium only): Evidence Verifier + "
        "conflict detection + strict date-aware Version Matcher + Decimal interpreter."
    ),
    "D_full": (
        "Full frozen CrashLab Compiler (gemini-helium) + gemini-4-carbon plain-language "
        "synthesis preserving C_fast deterministic verdicts and INR amounts verbatim."
    ),
}

PAIRED_SIGNIFICANCE_PAIRS: tuple[tuple[str, str], ...] = (
    # 5 required Phase 2 comparisons
    ("C_fast", "A_frontier"),
    ("C_fast", "A_fast"),
    ("C_fast", "B_fast"),
    ("A_frontier", "A_fast"),
    ("D_full", "C_fast"),
    # Complementary comparisons so every variant has exact McNemar vs A_frontier & B vs A_fast
    ("B_fast", "A_fast"),
    ("B_fast", "A_frontier"),
    ("D_full", "A_frontier"),
)

PHASE2_CSV_COLUMNS: tuple[str, ...] = (
    "case_id",
    "split",
    "issuer",
    "category",
    "sub_category",
    "variant_id",
    "base_system_id",
    "confidence_score",
    *[c for c in CSV_COLUMNS if c not in {"case_id", "split", "category"}],
)

_TRANSIENT_TOKENS: tuple[str, ...] = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "rate",
    "quota",
    "resource_exhausted",
    "resource exhausted",
    "timeout",
    "timed out",
    "deadline",
    "temporar",
    "connection",
    "reset",
    "overloaded",
    "unavailable",
    "empty output_text",
    "eof",
    "broken pipe",
    "remoteprotocolerror",
)


def _get_genai_sdk_version() -> str:
    try:
        return importlib.metadata.version("google-genai")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _resolve_git_commit(ref: str, fallback: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", f"{ref}^{{commit}}"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return fallback


def _is_transient_message(message: str | None) -> bool:
    if not message:
        return False
    low = message.lower()
    return any(tok in low for tok in _TRANSIENT_TOKENS)


def _backoff_seconds(attempt: int) -> float:
    # Polite exponential backoff: 5s, 15s, 30s, 60s
    schedule = (5.0, 15.0, 30.0, 60.0)
    return schedule[min(attempt, len(schedule) - 1)]


def _run_system_a_with_retry(
    client: Any,
    settings: Settings,
    *,
    documents: list[dict[str, Any]],
    scenario: dict[str, Any],
    max_attempts: int = 4,
) -> SystemExecutionOutput:
    """Invoke run_system_a with polite exponential backoff on transient API/schema errors."""
    last_out: SystemExecutionOutput | None = None
    for attempt in range(max_attempts):
        out = run_system_a(client, settings, documents=documents, scenario=scenario)
        last_out = out
        if out.actual_outcome != "error":
            return out
        # Retry transient API errors aggressively; also allow 1 retry on malformed JSON hiccups
        is_transient = _is_transient_message(out.abstention_reason) or any(
            _is_transient_message(v) for v in out.validation_failures
        )
        if attempt + 1 < max_attempts and (is_transient or attempt == 0):
            delay = _backoff_seconds(attempt)
            print(
                f"    [retry A/{settings.gemini_model_primary}] attempt {attempt + 1}/{max_attempts} "
                f"sleeping {delay:.0f}s after error",
                flush=True,
            )
            time.sleep(delay)
            continue
        break
    assert last_out is not None
    return last_out


def _extract_case_documents_with_retry(
    client: Any,
    settings: Settings,
    *,
    documents: list[dict[str, Any]],
    scenario: dict[str, Any],
    max_attempts: int = 4,
) -> list[ExtractedDocBundle]:
    """Run shared extract_case_documents with per-document retry & real v2 PDF path resolution."""
    resolved_bundles: list[ExtractedDocBundle | None] = [None] * len(documents)

    for idx, raw_doc in enumerate(documents):
        last_bundle: ExtractedDocBundle | None = None
        for attempt in range(max_attempts):
            single = extract_case_documents(
                client, settings, documents=[raw_doc], scenario=scenario
            )[0]
            last_bundle = single
            if single.envelope is not None and single.error is None:
                break
            is_transient = _is_transient_message(single.error)
            if attempt + 1 < max_attempts and (is_transient or attempt == 0):
                delay = _backoff_seconds(attempt)
                print(
                    f"    [retry extract/{raw_doc['document_id']}] attempt {attempt + 1}/{max_attempts} "
                    f"sleeping {delay:.0f}s after error",
                    flush=True,
                )
                time.sleep(delay)
                continue
            break

        assert last_bundle is not None
        # Point DocumentRecord.file_path to the authentic PDF in data/documents_v2/ so
        # PyMuPDF quote bounding-box crops operate on the real on-disk blind PDFs.
        pdf_rel = raw_doc.get("pdf_path")
        if pdf_rel and not Path(last_bundle.document.file_path).is_file():
            cand = Path(pdf_rel)
            if not cand.is_absolute():
                cand = REPO_ROOT / cand
            if cand.is_file():
                last_bundle = ExtractedDocBundle(
                    document=last_bundle.document.model_copy(update={"file_path": str(cand)}),
                    pages=last_bundle.pages,
                    envelope=last_bundle.envelope,
                    usage=last_bundle.usage,
                    registry_document_id=last_bundle.registry_document_id,
                    error=last_bundle.error,
                )
        resolved_bundles[idx] = last_bundle

    return [b for b in resolved_bundles if b is not None]


def _run_system_d_with_retry(
    client: Any,
    settings: Settings,
    *,
    c_output: SystemExecutionOutput,
    c_handoff: dict[str, Any],
    max_attempts: int = 4,
) -> SystemExecutionOutput:
    """Invoke run_system_d with polite exponential backoff if Carbon synthesis transiently fails."""
    last_out: SystemExecutionOutput | None = None
    for attempt in range(max_attempts):
        out = run_system_d(client, settings, c_output=c_output, c_handoff=c_handoff)
        last_out = out
        if c_output.actual_outcome == "error":
            return out
        synth_err = next(
            (v for v in out.validation_failures if v.startswith("carbon_synthesis_error:")),
            None,
        )
        if synth_err is None and out.carbon_summary is not None:
            return out
        is_transient = _is_transient_message(synth_err)
        if attempt + 1 < max_attempts and (is_transient or attempt == 0):
            delay = _backoff_seconds(attempt)
            print(
                f"    [retry D/{settings.gemini_model_reasoning}] attempt {attempt + 1}/{max_attempts} "
                f"sleeping {delay:.0f}s after synthesis error",
                flush=True,
            )
            time.sleep(delay)
            continue
        break
    assert last_out is not None
    return last_out


def _score_variant(
    *,
    case: dict[str, Any],
    variant_id: VariantId,
    out: SystemExecutionOutput,
    sdk_version: str,
) -> CaseRunRecord:
    """Score one variant output via eval.metrics.score_case_run without modifying eval/metrics.py."""
    base_sys_id = VARIANT_TO_BASE_SYSTEM[variant_id]
    # CaseRunRecord.split validates Literal["dev", "held_out"]; adapt only for scoring validation
    # and restore authentic split="blind_test_v2" in exported Phase 2 records.
    scoring_case = {**case, "split": "held_out"}
    return score_case_run(
        case=scoring_case,
        system_id=base_sys_id,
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


def _execute_single_case(
    case: dict[str, Any],
    *,
    client: Any,
    settings: Settings,
    frontier_settings: Settings,
    sdk_version: str,
) -> dict[VariantId, CaseRunRecord]:
    """Execute all 5 controlled variants on a single blind benchmark case.

    Strictly passes ONLY `case["documents"]` and `case["scenario"]` to models.
    """
    documents = case["documents"]
    scenario = case["scenario"]

    # 1. A_frontier: Direct QA with flagship reasoning model (gemini-4-carbon)
    a_frontier_out = _run_system_a_with_retry(
        client, frontier_settings, documents=documents, scenario=scenario
    )

    # 2. A_fast: Direct QA with fast extraction model (gemini-helium)
    a_fast_out = _run_system_a_with_retry(
        client, settings, documents=documents, scenario=scenario
    )

    # 3-5. Shared structured extraction (gemini-helium) across B_fast, C_fast, D_full
    bundles = _extract_case_documents_with_retry(
        client, settings, documents=documents, scenario=scenario
    )
    b_fast_out = run_system_b(bundles, settings, scenario=scenario)
    c_fast_out, c_handoff = run_system_c(bundles, settings, scenario=scenario)
    d_full_out = _run_system_d_with_retry(
        client, settings, c_output=c_fast_out, c_handoff=c_handoff
    )

    # Deterministic preservation invariant: D_full must never alter C_fast's verdict or numbers
    assert d_full_out.actual_outcome == c_fast_out.actual_outcome
    assert d_full_out.actual_version_id == c_fast_out.actual_version_id
    assert d_full_out.actual_base_amount_inr == c_fast_out.actual_base_amount_inr
    assert d_full_out.actual_gst_amount_inr == c_fast_out.actual_gst_amount_inr
    assert d_full_out.actual_total_amount_inr == c_fast_out.actual_total_amount_inr
    assert d_full_out.actual_waived == c_fast_out.actual_waived
    assert d_full_out.actual_discrepancy == c_fast_out.actual_discrepancy

    outputs_by_variant: dict[VariantId, SystemExecutionOutput] = {
        "A_frontier": a_frontier_out,
        "A_fast": a_fast_out,
        "B_fast": b_fast_out,
        "C_fast": c_fast_out,
        "D_full": d_full_out,
    }
    return {
        vid: _score_variant(case=case, variant_id=vid, out=out, sdk_version=sdk_version)
        for vid, out in outputs_by_variant.items()
    }


def _load_checkpoint(
    checkpoint_path: Path,
    *,
    dataset_sha256: str,
    accept_errors: bool = False,
) -> dict[str, dict[VariantId, CaseRunRecord]]:
    """Load valid completed per-case checkpoints matching dataset_sha256."""
    loaded: dict[str, dict[VariantId, CaseRunRecord]] = {}
    if not checkpoint_path.is_file():
        return loaded

    for line_no, raw_line in enumerate(
        checkpoint_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            print(f"[checkpoint] skipping malformed JSONL line {line_no}", flush=True)
            continue
        if entry.get("dataset_sha256") != dataset_sha256:
            continue
        cid = entry.get("case_id")
        variants_raw = entry.get("variants")
        if not cid or not isinstance(variants_raw, dict):
            continue
        if not all(vid in variants_raw for vid in VARIANT_ORDER):
            continue
        try:
            parsed: dict[VariantId, CaseRunRecord] = {
                vid: CaseRunRecord.model_validate(variants_raw[vid]) for vid in VARIANT_ORDER
            }
        except Exception as exc:
            print(f"[checkpoint] skipping invalid record for {cid}: {exc}", flush=True)
            continue

        if not accept_errors:
            has_err = any(r.actual_outcome == "error" for r in parsed.values())
            d_synth_err = any(
                v.startswith("carbon_synthesis_error:") for v in parsed["D_full"].validation_failures
            )
            if has_err or d_synth_err:
                continue

        loaded[cid] = parsed
    return loaded


def _append_checkpoint(
    checkpoint_path: Path,
    lock: threading.Lock,
    *,
    case_id: str,
    dataset_sha256: str,
    variant_records: dict[VariantId, CaseRunRecord],
) -> None:
    payload = {
        "case_id": case_id,
        "dataset_sha256": dataset_sha256,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "variants": {
            vid: variant_records[vid].model_dump(mode="json") for vid in VARIANT_ORDER
        },
    }
    line = json.dumps(payload, ensure_ascii=False) + "\n"
    with lock:
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        with checkpoint_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()


def _serialize_variant_metrics(
    variant_id: VariantId,
    records: list[CaseRunRecord],
) -> dict[str, Any]:
    base_sys_id = VARIANT_TO_BASE_SYSTEM[variant_id]
    m = compute_system_metrics(base_sys_id, records).model_dump(mode="json")
    m["system_id"] = variant_id
    m["variant_id"] = variant_id
    m["base_system_id"] = base_sys_id
    m["label"] = VARIANT_LABELS[variant_id]
    m["description"] = VARIANT_DESCRIPTIONS[variant_id]
    return m


def _serialize_exported_case_record(
    *,
    case: dict[str, Any],
    variant_id: VariantId,
    record: CaseRunRecord,
) -> dict[str, Any]:
    d = record.model_dump(mode="json")
    d["split"] = str(case.get("split", "blind_test_v2"))
    d["issuer"] = str(case.get("issuer") or case["scenario"]["issuer"])
    d["sub_category"] = case.get("sub_category")
    d["variant_id"] = variant_id
    d["base_system_id"] = VARIANT_TO_BASE_SYSTEM[variant_id]
    d["system_id"] = variant_id
    d["confidence_score"] = format(derive_case_confidence(record), "f")
    return d


def _render_phase2_cases_csv(exported_rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(PHASE2_CSV_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    for row in exported_rows:
        writer.writerow(row)
    return buf.getvalue()


def _build_and_export_results(
    *,
    cases: list[dict[str, Any]],
    records_by_case: dict[str, dict[VariantId, CaseRunRecord]],
    dataset: dict[str, Any],
    dataset_sha256: str,
    sdk_version: str,
    cfg: Settings,
    output_dir: Path,
) -> dict[str, Any]:
    run_ts = datetime.now(timezone.utc)
    run_id = f"phase2_blind_{run_ts.strftime('%Y%m%dT%H%M%SZ')}"
    run_ts_iso = run_ts.isoformat()
    compiler_commit = _resolve_git_commit(COMPILER_GIT_TAG, FALLBACK_COMPILER_COMMIT)
    head_commit = _resolve_git_commit("HEAD", "unknown")

    cases_by_id = {c["case_id"]: c for c in cases}
    ordered_case_ids = [c["case_id"] for c in cases]

    records_by_variant: dict[VariantId, list[CaseRunRecord]] = {
        vid: [records_by_case[cid][vid] for cid in ordered_case_ids] for vid in VARIANT_ORDER
    }

    # Verify strict D_full == C_fast deterministic preservation across every case
    for cid in ordered_case_ids:
        c_rec = records_by_case[cid]["C_fast"]
        d_rec = records_by_case[cid]["D_full"]
        for field_name in (
            "actual_outcome",
            "outcome_classification",
            "actual_version_id",
            "actual_base_amount_inr",
            "actual_gst_amount_inr",
            "actual_amount_inr",
            "actual_waived",
            "actual_discrepancy",
        ):
            if getattr(c_rec, field_name) != getattr(d_rec, field_name):
                raise AssertionError(
                    f"D_full diverged from C_fast on {cid}.{field_name}: "
                    f"{getattr(c_rec, field_name)!r} vs {getattr(d_rec, field_name)!r}"
                )

    # 1. Overall 5-variant metrics via eval.metrics.compute_system_metrics
    systems_overall: dict[str, dict[str, Any]] = {
        vid: _serialize_variant_metrics(vid, records_by_variant[vid]) for vid in VARIANT_ORDER
    }

    # 2. Breakdown by unseen issuer
    issuers_ordered = sorted({str(c.get("issuer") or c["scenario"]["issuer"]) for c in cases})
    by_issuer: dict[str, dict[str, dict[str, Any]]] = {}
    for iss in issuers_ordered:
        iss_ids = [
            cid
            for cid in ordered_case_ids
            if str(cases_by_id[cid].get("issuer") or cases_by_id[cid]["scenario"]["issuer"]) == iss
        ]
        by_issuer[iss] = {
            vid: _serialize_variant_metrics(
                vid, [records_by_case[cid][vid] for cid in iss_ids]
            )
            for vid in VARIANT_ORDER
        }

    # 3. Breakdown by category
    categories_ordered = sorted({str(c["category"]) for c in cases})
    by_category: dict[str, dict[str, dict[str, Any]]] = {}
    for cat in categories_ordered:
        cat_ids = [cid for cid in ordered_case_ids if str(cases_by_id[cid]["category"]) == cat]
        by_category[cat] = {
            vid: _serialize_variant_metrics(
                vid, [records_by_case[cid][vid] for cid in cat_ids]
            )
            for vid in VARIANT_ORDER
        }

    # 4. Selective prediction, calibration, paired bootstrap CIs & exact McNemar's test
    sel_report = build_selective_prediction_report(
        records_by_variant,
        system_labels=VARIANT_LABELS,
        pairs=PAIRED_SIGNIFICANCE_PAIRS,
        n_resamples=DEFAULT_BOOTSTRAP_RESAMPLES,
        seed=DEFAULT_BOOTSTRAP_SEED,
        num_bins=DEFAULT_CALIBRATION_BINS,
        confidence_level=Decimal("0.95"),
        metadata={
            "run_id": run_id,
            "run_timestamp_utc": run_ts_iso,
            "compiler_git_tag": COMPILER_GIT_TAG,
            "compiler_commit": compiler_commit,
            "dataset_id": dataset.get("dataset_id", "CFCR-Bench-v2-Blind"),
            "dataset_version": str(dataset.get("dataset_version", "2.0.0")),
            "dataset_sha256": dataset_sha256,
            "sdk_version": sdk_version,
            "prompt_version": PROMPT_VERSION,
        },
    )

    # 5. Export flat scored variant-case records (all 280 records on full run)
    exported_cases: list[dict[str, Any]] = []
    for cid in ordered_case_ids:
        case = cases_by_id[cid]
        for vid in VARIANT_ORDER:
            exported_cases.append(
                _serialize_exported_case_record(
                    case=case,
                    variant_id=vid,
                    record=records_by_case[cid][vid],
                )
            )

    answerable_count = sum(1 for c in cases if c["gold"]["expected_status"] == "computed")
    abstain_count = sum(1 for c in cases if c["gold"]["expected_status"] == "abstain")

    # Failure category summary across variants
    failure_categories_by_variant = {
        vid: systems_overall[vid]["failure_categories"] for vid in VARIANT_ORDER
    }

    summary_payload: dict[str, Any] = {
        "status": "measured",
        "evaluation_phase": "phase2_blind_ablation",
        "compiler_git_tag": COMPILER_GIT_TAG,
        "compiler_commit": compiler_commit,
        "head_commit": head_commit,
        "run_id": run_id,
        "run_timestamp_utc": run_ts_iso,
        "dataset_id": dataset.get("dataset_id", "CFCR-Bench-v2-Blind"),
        "dataset_version": str(dataset.get("dataset_version", "2.0.0")),
        "dataset_sha256": dataset_sha256,
        "split": "blind_test_v2",
        "sdk_version": sdk_version,
        "prompt_version": PROMPT_VERSION,
        "total_cases": len(cases),
        "answerable_cases": answerable_count,
        "abstain_expected_cases": abstain_count,
        "variants_evaluated": list(VARIANT_ORDER),
        "total_scored_runs": len(exported_cases),
        "models": {
            "fast_extraction_and_qa": cfg.gemini_model_primary,
            "frontier_qa_and_synthesis": cfg.gemini_model_reasoning,
        },
        "pricing_table": PRICING_TABLE,
        "systems": systems_overall,
        "by_issuer": by_issuer,
        "by_category": by_category,
        "failure_categories": failure_categories_by_variant,
        "selective_prediction": sel_report.model_dump(mode="json"),
    }

    runs_payload: dict[str, Any] = {
        "status": "measured",
        "evaluation_phase": "phase2_blind_ablation",
        "compiler_git_tag": COMPILER_GIT_TAG,
        "compiler_commit": compiler_commit,
        "run_id": run_id,
        "run_timestamp_utc": run_ts_iso,
        "dataset_id": dataset.get("dataset_id", "CFCR-Bench-v2-Blind"),
        "dataset_version": str(dataset.get("dataset_version", "2.0.0")),
        "dataset_sha256": dataset_sha256,
        "sdk_version": sdk_version,
        "prompt_version": PROMPT_VERSION,
        "variants_evaluated": list(VARIANT_ORDER),
        "total_records": len(exported_cases),
        "cases": exported_cases,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "ablation_summary.json").write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "ablation_runs.json").write_text(
        json.dumps(runs_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "ablation_cases.csv").write_text(
        _render_phase2_cases_csv(exported_cases),
        encoding="utf-8",
    )
    export_selective_prediction_json(
        sel_report,
        output_path=output_dir / "selective_prediction_summary.json",
    )
    export_selective_prediction_csv(
        sel_report,
        output_path=output_dir / "selective_prediction_summary.csv",
    )

    latex_table = format_latex_ablation_table(
        sel_report,
        caption=(
            "Controlled model-vs-architecture ablation on CFCR-Bench-v2-Blind "
            f"($N={len(cases)}$ unseen OOD cases across 3 issuers; frozen compiler "
            r"\texttt{compiler-v1.2-frozen}; 95\% paired bootstrap CIs, $B=1000$)."
        ),
        label="tab:phase2_blind_ablation",
        include_ci=True,
        highlight_best=True,
        pairwise_reference="A_frontier",
    )
    (output_dir / "ablation_table.tex").write_text(latex_table, encoding="utf-8")

    return summary_payload


def run_phase2_ablation(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    max_workers: int = 4,
    resume: bool = True,
    finalize_only: bool = False,
    accept_errors: bool = False,
    limit: int | None = None,
    case_ids: list[str] | None = None,
    settings: Settings | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Execute the 5-variant Phase 2 blind ablation and write all research artifacts."""
    cfg = settings or get_settings()
    sdk_version = _get_genai_sdk_version()

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    dataset_sha256 = compute_dataset_sha256(dataset_path)
    cases: list[dict[str, Any]] = list(dataset["cases"])

    if case_ids:
        wanted = set(case_ids)
        cases = [c for c in cases if c["case_id"] in wanted]
    if limit is not None and limit > 0:
        cases = cases[:limit]

    checkpoint_path = output_dir / "checkpoint_cases.jsonl"
    if not resume and checkpoint_path.is_file() and not finalize_only:
        checkpoint_path.unlink()

    records_by_case = (
        _load_checkpoint(
            checkpoint_path,
            dataset_sha256=dataset_sha256,
            accept_errors=accept_errors,
        )
        if (resume or finalize_only)
        else {}
    )

    pending_cases = [c for c in cases if c["case_id"] not in records_by_case]
    print(
        f"Phase 2 Blind Ablation | Dataset: {dataset.get('dataset_id')} v{dataset.get('dataset_version')} "
        f"({dataset_sha256[:12]}...) | Compiler Tag: {COMPILER_GIT_TAG} | SDK: google-genai {sdk_version}",
        flush=True,
    )
    print(
        f"Cases selected: {len(cases)} | Resumed from checkpoint: {len(cases) - len(pending_cases)} "
        f"| Pending: {len(pending_cases)} | Workers: {max_workers}",
        flush=True,
    )

    if finalize_only:
        if pending_cases:
            missing_ids = [c["case_id"] for c in pending_cases[:10]]
            raise RuntimeError(
                f"--finalize-only requested, but {len(pending_cases)} cases are missing from checkpoint: {missing_ids}"
            )
    elif pending_cases:
        genai_client = client if client is not None else build_genai_client(cfg)
        frontier_cfg = cfg.model_copy(
            update={"gemini_model_primary": cfg.gemini_model_reasoning}
        )
        ckpt_lock = threading.Lock()
        t_start = time.perf_counter()
        completed_total = len(cases) - len(pending_cases)

        def _run_and_checkpoint(case_obj: dict[str, Any]) -> tuple[str, dict[VariantId, CaseRunRecord], float]:
            t0 = time.perf_counter()
            res_map = _execute_single_case(
                case_obj,
                client=genai_client,
                settings=cfg,
                frontier_settings=frontier_cfg,
                sdk_version=sdk_version,
            )
            _append_checkpoint(
                checkpoint_path,
                ckpt_lock,
                case_id=case_obj["case_id"],
                dataset_sha256=dataset_sha256,
                variant_records=res_map,
            )
            return case_obj["case_id"], res_map, time.perf_counter() - t0

        if max_workers <= 1 or len(pending_cases) <= 1:
            for case_obj in pending_cases:
                cid, res_map, dt = _run_and_checkpoint(case_obj)
                records_by_case[cid] = res_map
                completed_total += 1
                statuses = " ".join(
                    f"{vid}:{res_map[vid].outcome_classification}" for vid in VARIANT_ORDER
                )
                print(
                    f"[{completed_total}/{len(cases)}] {cid} ({case_obj['issuer']}) -> "
                    f"{statuses} [{dt:.1f}s]",
                    flush=True,
                )
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {pool.submit(_run_and_checkpoint, c): c for c in pending_cases}
                for fut in as_completed(futs):
                    case_obj = futs[fut]
                    cid, res_map, dt = fut.result()
                    records_by_case[cid] = res_map
                    completed_total += 1
                    statuses = " ".join(
                        f"{vid}:{res_map[vid].outcome_classification}" for vid in VARIANT_ORDER
                    )
                    elapsed_all = time.perf_counter() - t_start
                    print(
                        f"[{completed_total}/{len(cases)}] {cid} ({case_obj['issuer']}) -> "
                        f"{statuses} [case {dt:.1f}s | wall {elapsed_all:.0f}s]",
                        flush=True,
                    )

    summary = _build_and_export_results(
        cases=cases,
        records_by_case=records_by_case,
        dataset=dataset,
        dataset_sha256=dataset_sha256,
        sdk_version=sdk_version,
        cfg=cfg,
        output_dir=output_dir,
    )

    print("\n=== PHASE 2 BLIND ABLATION SUMMARY ===", flush=True)
    for vid in VARIANT_ORDER:
        m = summary["systems"][vid]
        sp = summary["selective_prediction"]["systems"][vid]
        am = sp["aurc_metrics"]
        cal = sp["calibration"]
        print(
            f"  {vid:10s} | E2E={m['end_to_end_accuracy']} Cond={m['conditional_accuracy']} "
            f"AnsCov={m['answerable_coverage']} FPR={m['false_positive_rate']} "
            f"MAE=INR {m['monetary_mae_inr']} | AURC={am['aurc']} E-AURC={am['e_aurc']} "
            f"Cov@0R={am['coverage_at_zero_risk']} ECE={cal['ece']} | "
            f"P50={m['latency_p50_ms']}ms Tokens={m['total_tokens']} Cost=${m['estimated_cost_usd']}",
            flush=True,
        )

    print("\n=== PAIRED SIGNIFICANCE HIGHLIGHTS ===", flush=True)
    for pair_key, pdata in summary["selective_prediction"]["pairwise_significance"].items():
        mcn = pdata["mcnemar_e2e"]
        de2e = pdata["delta_cis"]["end_to_end_accuracy"]
        dfpr = pdata["delta_cis"]["false_positive_rate"]
        print(
            f"  {pair_key:25s} | Delta E2E={de2e['point_estimate']} [{de2e['ci_lower']}, {de2e['ci_upper']}] "
            f"| Delta FPR={dfpr['point_estimate']} [{dfpr['ci_lower']}, {dfpr['ci_upper']}] "
            f"| McNemar p={mcn['p_value_exact']} (n10={mcn['n10']}, n01={mcn['n01']})",
            flush=True,
        )

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CrashLab AI v3 — Phase 2 Controlled Ablation Runner (CFCR-Bench-v2-Blind)"
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to blind benchmark v2 JSON dataset.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write Phase 2 ablation outputs.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Bounded ThreadPoolExecutor concurrency (default: 4).",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore and clear any existing checkpoint_cases.jsonl before running.",
    )
    parser.add_argument(
        "--finalize-only",
        action="store_true",
        help="Recompute all summaries/CSVs/LaTeX from existing checkpoint_cases.jsonl without API calls.",
    )
    parser.add_argument(
        "--accept-errors",
        action="store_true",
        help="Accept checkpointed cases even if a variant errored.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on number of cases (for dry-run/smoke testing).",
    )
    parser.add_argument(
        "--case-ids",
        type=str,
        default=None,
        help="Optional comma-separated list of case_ids to run.",
    )
    args = parser.parse_args(argv)
    cid_list = (
        [x.strip() for x in args.case_ids.split(",") if x.strip()]
        if args.case_ids
        else None
    )
    run_phase2_ablation(
        dataset_path=args.dataset,
        output_dir=args.output_dir,
        max_workers=max(1, min(args.workers, 6)),
        resume=not args.fresh,
        finalize_only=args.finalize_only,
        accept_errors=args.accept_errors,
        limit=args.limit,
        case_ids=cid_list,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
