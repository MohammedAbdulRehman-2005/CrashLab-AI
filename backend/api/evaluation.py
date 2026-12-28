"""AI Evaluation Lab API routes — 100% real-data, zero-mock policy.

Strictly reads measured artifacts from `eval/results/` and real official PDF
metadata from `eval/dataset/benchmark_v1.json` and `data/registry.db`.
Never fabricates metrics or falls back to hardcoded fee schedules.
"""

from __future__ import annotations

import importlib.metadata
import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.config import get_settings
from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError, build_genai_client
from backend.schemas.common import ProvenanceKind
from eval import DATASET_VERSION, PROMPT_VERSION, RESEARCH_QUESTION
from eval.baselines import (
    extract_case_documents,
    run_system_a,
    run_system_c,
    run_system_d,
)
from eval.metrics import (
    PRICING_TABLE,
    compute_dataset_sha256,
    decimal_percentile,
    estimate_cost_usd,
    q2,
    q6,
    safe_decimal,
)

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_RESULTS_DIR = _REPO_ROOT / "eval" / "results"
_DEFAULT_DATASET_PATH = _REPO_ROOT / "eval" / "dataset" / "benchmark_v1.json"

# Real held-out ICICI Bank Master MITC Page 10 case where Direct Gemini (System A)
# fabricated Rs. 2,065.00 (`false_positive`) while CrashLab (System C/D) correctly abstained.
DEFAULT_LIVE_SHOWCASE_CASE_ID = "ho_06_icici_mmt_pre_nov2026_historical_abstain"


def _get_results_dir(request: Request) -> Path:
    override = getattr(request.app.state, "eval_results_dir", None)
    return Path(override) if override is not None else _DEFAULT_RESULTS_DIR


def _get_dataset_path(request: Request) -> Path:
    override = getattr(request.app.state, "eval_dataset_path", None)
    return Path(override) if override is not None else _DEFAULT_DATASET_PATH


def _genai_sdk_version() -> str:
    try:
        return importlib.metadata.version("google-genai")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


class LiveSideBySideRequest(BaseModel):
    """Request payload for running a real live side-by-side comparison (System A vs System C/D)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str | None = Field(
        default=None,
        description="Optional case_id from eval/dataset/benchmark_v1.json (backed by a real ingested PDF).",
    )
    document_id: str | None = Field(
        default=None,
        description="Optional live_official_fetch document_id from data/registry.db.",
    )
    page_numbers: list[int] | None = Field(
        default=None,
        description="Optional 1-indexed pages from the real registry PDF to evaluate (defaults to key schedule pages up to 6 pages).",
    )
    charge_type: str | None = Field(default=None, description="RuleType (e.g. foreign_transaction_fee, tax_rule, cash_advance_charge, late_fee_slab).")
    variant: str | None = Field(default=None, description="Specific card variant name.")
    as_of_date: str | None = Field(default=None, description="ISO YYYY-MM-DD assessment date.")
    context: dict[str, str | int | bool | None] = Field(default_factory=dict)
    reported_charge_inr: str | None = Field(default=None)
    reported_tax_included: bool = True
    question: str | None = Field(default=None)
    include_carbon: bool = False


@router.get("/latest")
def get_latest_evaluation_summary(request: Request) -> dict[str, Any]:
    """Return latest measured benchmark summary, or honest `pending_measurement`."""
    results_dir = _get_results_dir(request)
    summary_path = results_dir / "latest_summary.json"
    if summary_path.is_file():
        return json.loads(summary_path.read_text(encoding="utf-8"))

    dataset_path = _get_dataset_path(request)
    dataset_sha: str | None = None
    dataset_ver = DATASET_VERSION
    total_cases = 0
    dev_cases = 0
    held_out_cases = 0
    if dataset_path.is_file():
        dataset_sha = compute_dataset_sha256(dataset_path)
        ds = json.loads(dataset_path.read_text(encoding="utf-8"))
        dataset_ver = str(ds.get("dataset_version", DATASET_VERSION))
        cases = ds.get("cases", [])
        total_cases = len(cases)
        dev_cases = sum(1 for c in cases if c.get("split") == "dev")
        held_out_cases = sum(1 for c in cases if c.get("split") == "held_out")

    return {
        "status": "pending_measurement",
        "message": (
            "No live evaluation benchmark results have been recorded yet. "
            "Run `python -m eval.runner --systems A,B,C,D --output-dir eval/results` "
            "to generate measured metrics."
        ),
        "research_question": RESEARCH_QUESTION,
        "run_id": None,
        "run_timestamp_utc": None,
        "dataset_version": dataset_ver,
        "dataset_sha256": dataset_sha,
        "sdk_version": None,
        "prompt_version": None,
        "total_cases": total_cases,
        "dev_cases": dev_cases,
        "held_out_cases": held_out_cases,
        "models": {},
        "pricing_table": PRICING_TABLE,
        "systems": {},
        "splits": {},
        "failure_categories": {},
        "unsupported_cases": [],
    }


@router.get("/cases")
def get_evaluation_cases(
    request: Request,
    system: str | None = Query(default=None, description="Filter by system_id (A, B, C, or D)."),
    split: str | None = Query(default=None, description="Filter by split (dev or held_out)."),
    outcome: str | None = Query(
        default=None,
        description="Filter by outcome_classification (correct, incorrect, abstained_correctly, false_positive, false_negative, error).",
    ),
    category: str | None = Query(default=None, description="Filter by scenario category."),
) -> dict[str, Any]:
    """Return measured per-case evaluation records with optional filters."""
    results_dir = _get_results_dir(request)
    runs_path = results_dir / "latest_runs.json"
    if not runs_path.is_file():
        return {
            "status": "pending_measurement",
            "run_id": None,
            "dataset_version": DATASET_VERSION,
            "total": 0,
            "cases": [],
        }

    payload = json.loads(runs_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(payload.get("cases", []))

    if system:
        sys_u = system.strip().upper()
        cases = [c for c in cases if str(c.get("system_id", "")).upper() == sys_u]
    if split:
        sp_l = split.strip().lower()
        cases = [c for c in cases if str(c.get("split", "")).lower() == sp_l]
    if outcome:
        out_l = outcome.strip().lower()
        cases = [c for c in cases if str(c.get("outcome_classification", "")).lower() == out_l]
    if category:
        cat_l = category.strip().lower()
        cases = [c for c in cases if str(c.get("category", "")).lower() == cat_l]

    compact = [{k: v for k, v in c.items() if k != "safe_raw_output"} for c in cases]
    return {
        "status": "measured",
        "run_id": payload.get("run_id"),
        "dataset_version": payload.get("dataset_version", DATASET_VERSION),
        "total": len(compact),
        "cases": compact,
    }


@router.get("/export.csv")
def export_evaluation_csv(request: Request) -> FileResponse:
    """Stream measured per-case evaluation CSV, or 404 when pending."""
    results_dir = _get_results_dir(request)
    csv_path = results_dir / "latest_cases.csv"
    if not csv_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Evaluation CSV export is pending measurement; run eval.runner first.",
        )
    return FileResponse(
        path=str(csv_path),
        media_type="text/csv",
        filename="crashlab_evaluation_cases.csv",
    )


@router.get("/dataset")
def get_evaluation_dataset_metadata(request: Request) -> dict[str, Any]:
    """Return benchmark dataset metadata, splits, hashes, and categories (without gold answers)."""
    dataset_path = _get_dataset_path(request)
    if not dataset_path.is_file():
        raise HTTPException(status_code=404, detail="Benchmark dataset file not found.")

    ds = json.loads(dataset_path.read_text(encoding="utf-8"))
    ds_sha = compute_dataset_sha256(dataset_path)
    raw_cases: list[dict[str, Any]] = ds.get("cases", [])

    categories: dict[str, int] = {}
    provenance_counts: dict[str, int] = {}
    split_counts: dict[str, int] = {"dev": 0, "held_out": 0}
    safe_cases: list[dict[str, Any]] = []

    for c in raw_cases:
        sp = str(c.get("split", ""))
        if sp in split_counts:
            split_counts[sp] += 1
        cat = str(c.get("category", "other"))
        categories[cat] = categories.get(cat, 0) + 1
        prov = str(c.get("provenance_kind", "unknown"))
        provenance_counts[prov] = provenance_counts.get(prov, 0) + 1

        docs = c.get("documents", [])
        primary_doc = docs[0] if docs else {}
        scen = c.get("scenario", {})
        gold = c.get("gold", {})
        safe_cases.append(
            {
                "case_id": c["case_id"],
                "split": sp,
                "category": cat,
                "title": c.get("title"),
                "issuer": scen.get("issuer"),
                "product_name": scen.get("product_name"),
                "variant": scen.get("variant"),
                "charge_type": scen.get("charge_type"),
                "as_of_date": scen.get("as_of_date"),
                "provenance_kind": prov,
                "independent_validation_status": c.get("independent_validation_status"),
                "source_document_sha256": primary_doc.get("document_sha256"),
                "source_url": primary_doc.get("source_url"),
                "registry_document_id": primary_doc.get("registry_document_id"),
                "document_count": len(docs),
                "expects_abstention": gold.get("expected_status") == "abstain",
            }
        )

    return {
        "dataset_version": str(ds.get("dataset_version", DATASET_VERSION)),
        "dataset_sha256": ds_sha,
        "default_showcase_case_id": DEFAULT_LIVE_SHOWCASE_CASE_ID,
        "name": ds.get("name"),
        "research_question": ds.get("research_question", RESEARCH_QUESTION),
        "leakage_policy": ds.get("leakage_policy"),
        "provenance_notes": ds.get("provenance_notes"),
        "total_cases": len(raw_cases),
        "splits": split_counts,
        "split_document_ids": {
            k: v.get("document_ids", []) for k, v in ds.get("splits", {}).items()
        },
        "categories": dict(sorted(categories.items())),
        "provenance_counts": dict(sorted(provenance_counts.items())),
        "cases": safe_cases,
    }


@router.get("/side-by-side/latest")
def get_latest_side_by_side(request: Request) -> dict[str, Any]:
    """Return ONLY real persisted live side-by-side run JSON, or `pending_measurement`."""
    results_dir = _get_results_dir(request)
    latest_path = results_dir / "live_side_by_side_latest.json"
    if latest_path.is_file():
        payload = json.loads(latest_path.read_text(encoding="utf-8"))
        payload.setdefault("default_showcase_case_id", DEFAULT_LIVE_SHOWCASE_CASE_ID)
        return payload
    return {
        "status": "pending_measurement",
        "message": (
            "No live side-by-side run has been recorded yet. "
            "Invoke POST /api/evaluation/run-live on a real ingested official PDF."
        ),
        "default_showcase_case_id": DEFAULT_LIVE_SHOWCASE_CASE_ID,
        "run_id": None,
        "run_timestamp_utc": None,
        "history_count": 0,
        "direct_gemini": None,
        "crashlab_compiler": None,
        "carbon_synthesis": None,
    }


def _select_default_pages(all_pages: list[Any], requested: list[int] | None) -> list[Any]:
    if requested:
        req_set = set(requested)
        chosen = [p for p in all_pages if p.page_number in req_set]
        if chosen:
            return chosen[:8]
    # Score pages by fee/tax/schedule density so large 50-60p MITCs pass relevant schedule pages cleanly
    keywords = ("late payment", "foreign currency", "cash advance", "gst", "applicable taxes", "schedule of charges", "finance charge", "annual fee", "renewal fee")
    scored = []
    for p in all_pages:
        low = p.text.lower()
        score = sum(1 for kw in keywords if kw in low)
        scored.append((score, p.page_number, p))
    scored.sort(key=lambda x: (-x[0], x[1]))
    top = [x[2] for x in scored[:6] if x[0] > 0]
    if not top:
        top = all_pages[:6]
    top.sort(key=lambda p: p.page_number)
    return top


@router.post("/run-live")
def run_live_side_by_side(req: LiveSideBySideRequest, request: Request) -> dict[str, Any]:
    """Run a REAL live side-by-side comparison: Direct Gemini (A) vs CrashLab Compiler (C/D).

    Runs strictly on genuine ingested official PDFs (`live_official_fetch`), calls live
    Gemini Interactions API (`v1`, `store=False`), records actual tokens, wall-clock
    latency, cumulative P50/P95 latency, exact INR error, raw extracted JSON, compiled
    Pydantic rule schemas, and step-by-step Python `Decimal` trace to JSON.
    NEVER fabricates results or falls back to hardcoded fees.
    """
    settings = getattr(request.app.state, "settings", None) or get_settings()
    injected_client = getattr(request.app.state, "eval_genai_client", None)
    try:
        client = injected_client if injected_client is not None else build_genai_client(settings)
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    dataset_path = _get_dataset_path(request)
    results_dir = _get_results_dir(request)

    documents_spec: list[dict[str, Any]] = []
    scenario: dict[str, Any] = {}
    expected_amount_inr: Decimal | None = None
    expected_outcome: str | None = None
    selected_case_id: str | None = None

    if req.case_id or (not req.document_id):
        if not dataset_path.is_file():
            raise HTTPException(status_code=404, detail="Benchmark dataset file not found.")
        ds = json.loads(dataset_path.read_text(encoding="utf-8"))
        cases: list[dict[str, Any]] = ds.get("cases", [])
        chosen_case = None
        if req.case_id:
            for c in cases:
                if c["case_id"] == req.case_id:
                    chosen_case = c
                    break
            if chosen_case is None:
                raise HTTPException(status_code=404, detail=f"Benchmark case {req.case_id!r} not found.")
        else:
            # Prefer the real benchmark showcase case where Direct Gemini (A) fails and CrashLab (C/D) wins
            for c in cases:
                if c.get("case_id") == DEFAULT_LIVE_SHOWCASE_CASE_ID:
                    chosen_case = c
                    break
            if chosen_case is None:
                for c in cases:
                    if c.get("provenance_kind") == "real_official_pdf_excerpt" and c.get("gold", {}).get("expected_status") == "computed":
                        chosen_case = c
                        break
            if chosen_case is None and cases:
                chosen_case = cases[0]
        if chosen_case is None:
            raise HTTPException(status_code=404, detail="No benchmark case available.")

        for d in chosen_case["documents"]:
            if d.get("provenance") != ProvenanceKind.LIVE_OFFICIAL_FETCH.value:
                raise HTTPException(
                    status_code=400,
                    detail=f"Case {chosen_case['case_id']!r} is not backed by a real live_official_fetch PDF.",
                )
        selected_case_id = chosen_case["case_id"]
        documents_spec = chosen_case["documents"]
        scenario = dict(chosen_case["scenario"])
        gold = chosen_case.get("gold", {})
        expected_outcome = gold.get("expected_status")
        expected_amount_inr = safe_decimal(
            gold.get("expected_total_amount_inr") or gold.get("expected_base_amount_inr")
        )
    else:
        registry = getattr(request.app.state, "registry", None)
        if registry is None:
            raise HTTPException(status_code=503, detail="Document registry unavailable.")
        doc = registry.get_document(req.document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Document {req.document_id!r} not found in registry.")
        if doc.provenance != ProvenanceKind.LIVE_OFFICIAL_FETCH:
            raise HTTPException(
                status_code=400,
                detail="Live side-by-side runner only permits genuine live_official_fetch PDFs.",
            )
        all_pages = registry.get_pages(req.document_id)
        picked_pages = _select_default_pages(all_pages, req.page_numbers)
        documents_spec = [
            {
                "document_id": doc.document_id,
                "registry_document_id": doc.document_id,
                "issuer": doc.issuer,
                "product_name": doc.product_name,
                "variant": req.variant or doc.variant,
                "document_kind": doc.document_kind.value,
                "document_sha256": doc.document_sha256,
                "source_url": doc.source_url,
                "provenance": doc.provenance.value,
                "pages": [
                    {
                        "page_number": p.page_number,
                        "text": p.text,
                        "tables": [t.model_dump(mode="json") for t in p.tables],
                    }
                    for p in picked_pages
                ],
            }
        ]
        charge_type = req.charge_type or "foreign_transaction_fee"
        scenario = {
            "issuer": doc.issuer,
            "product_name": doc.product_name,
            "variant": req.variant or doc.variant,
            "charge_type": charge_type,
            "as_of_date": req.as_of_date,
            "context": req.context or ({"foreign_tx_inr": "25000.00"} if charge_type == "foreign_transaction_fee" else {}),
            "reported_charge_inr": req.reported_charge_inr,
            "reported_tax_included": req.reported_tax_included,
            "question": req.question or f"Determine and calculate the {charge_type} for {doc.issuer} {doc.product_name}.",
        }

    # Execute System A (Direct Gemini QA) and System C (CrashLab Compiler) LIVE
    try:
        out_a = run_system_a(client, settings, documents=documents_spec, scenario=scenario)
        bundles = extract_case_documents(client, settings, documents=documents_spec, scenario=scenario)
        out_c, c_handoff = run_system_c(bundles, settings, scenario=scenario)
        out_d = (
            run_system_d(client, settings, c_output=out_c, c_handoff=c_handoff)
            if req.include_carbon
            else None
        )
    except GeminiInvocationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Live evaluation failed: {exc}") from exc

    if out_a.actual_outcome == "error" and out_c.actual_outcome == "error":
        raise HTTPException(
            status_code=502,
            detail=f"Live Gemini calls failed (A: {out_a.abstention_reason}; C: {out_c.abstention_reason})",
        )

    def _inr_error(actual: Decimal | None, expected: Decimal | None) -> str | None:
        if actual is None or expected is None:
            return None
        return q2(abs(actual - expected).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    amt_a = out_a.actual_total_amount_inr if out_a.actual_total_amount_inr is not None else out_a.actual_base_amount_inr
    amt_c = out_c.actual_total_amount_inr if out_c.actual_total_amount_inr is not None else out_c.actual_base_amount_inr

    # Persist real history to compute true observed P50 / P95 across live side-by-side runs
    results_dir.mkdir(parents=True, exist_ok=True)
    history_path = results_dir / "live_side_by_side_history.json"
    history: list[dict[str, Any]] = []
    if history_path.is_file():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except Exception:
            history = []

    lat_a_list = [Decimal(str(h["direct_gemini"]["latency_ms"])) for h in history if h.get("direct_gemini", {}).get("latency_ms")]
    lat_c_list = [Decimal(str(h["crashlab_compiler"]["latency_ms"])) for h in history if h.get("crashlab_compiler", {}).get("latency_ms")]
    lat_a_list.append(out_a.latency_ms)
    lat_c_list.append(out_c.latency_ms)

    primary_doc = documents_spec[0]
    reg_doc_id = primary_doc.get("registry_document_id") or primary_doc.get("document_id")

    # Attach live rendered full-page AND real PyMuPDF cropped PNG URLs to verified citations
    enriched_c_citations = []
    for cit in out_c.verified_citations:
        cit_reg_id = cit.get("registry_document_id") or reg_doc_id
        enriched_c_citations.append(
            {
                **cit,
                "registry_document_id": cit_reg_id,
                "page_image_url": f"/api/registry/documents/{cit_reg_id}/pages/{cit['page_number']}/image",
                "quote_bbox": cit.get("quote_bbox"),
                "crop_image_url": cit.get("crop_image_url"),
                "match_strategy": cit.get("match_strategy"),
                "is_approximate_match": bool(cit.get("is_approximate_match", False)),
            }
        )

    run_ts = datetime.now(timezone.utc)
    run_id = f"live_sbs_{run_ts.strftime('%Y%m%dT%H%M%SZ')}"

    cost_a = estimate_cost_usd(out_a.model_id, out_a.input_tokens, out_a.output_tokens, out_a.thought_tokens)
    cost_c = estimate_cost_usd(out_c.model_id, out_c.input_tokens, out_c.output_tokens, out_c.thought_tokens)

    result_payload: dict[str, Any] = {
        "status": "measured",
        "run_id": run_id,
        "run_timestamp_utc": run_ts.isoformat(),
        "sdk_version": _genai_sdk_version(),
        "prompt_version": PROMPT_VERSION,
        "default_showcase_case_id": DEFAULT_LIVE_SHOWCASE_CASE_ID,
        "case_id": selected_case_id,
        "source_document": {
            "document_id": primary_doc["document_id"],
            "registry_document_id": reg_doc_id,
            "issuer": primary_doc["issuer"],
            "product_name": primary_doc["product_name"],
            "variant": scenario.get("variant"),
            "document_sha256": primary_doc["document_sha256"],
            "source_url": primary_doc.get("source_url"),
            "provenance": primary_doc.get("provenance"),
            "pages_evaluated": [p["page_number"] for p in primary_doc.get("pages", [])],
        },
        "scenario": scenario,
        "expected_outcome": expected_outcome,
        "expected_amount_inr": q2(expected_amount_inr) if expected_amount_inr is not None else None,
        "history_count": len(history) + 1,
        "direct_gemini": {
            "system_id": "A",
            "model_id": out_a.model_id,
            "outcome": out_a.actual_outcome,
            "selected_document_id": out_a.actual_version_id,
            "base_amount_inr": q2(out_a.actual_base_amount_inr) if out_a.actual_base_amount_inr is not None else None,
            "gst_amount_inr": q2(out_a.actual_gst_amount_inr) if out_a.actual_gst_amount_inr is not None else None,
            "total_amount_inr": q2(amt_a) if amt_a is not None else None,
            "waived": out_a.actual_waived,
            "discrepancy_detected": out_a.actual_discrepancy,
            "exact_inr_error": _inr_error(amt_a, expected_amount_inr),
            "evidence_verified_count": out_a.evidence_verified_count,
            "evidence_total_count": out_a.evidence_total_count,
            "latency_ms": q2(out_a.latency_ms),
            "latency_p50_ms": q2(decimal_percentile(lat_a_list, 50)),
            "latency_p95_ms": q2(decimal_percentile(lat_a_list, 95)),
            "input_tokens": out_a.input_tokens,
            "output_tokens": out_a.output_tokens,
            "thought_tokens": out_a.thought_tokens,
            "total_tokens": out_a.total_tokens,
            "estimated_cost_usd": q6(cost_a),
            "abstention_reason": out_a.abstention_reason,
            "validation_failures": out_a.validation_failures,
            "raw_response": out_a.safe_raw_output,
        },
        "crashlab_compiler": {
            "system_id": "C",
            "model_id": out_c.model_id,
            "outcome": out_c.actual_outcome,
            "selected_document_id": out_c.actual_version_id,
            "base_amount_inr": q2(out_c.actual_base_amount_inr) if out_c.actual_base_amount_inr is not None else None,
            "gst_amount_inr": q2(out_c.actual_gst_amount_inr) if out_c.actual_gst_amount_inr is not None else None,
            "total_amount_inr": q2(amt_c) if amt_c is not None else None,
            "waived": out_c.actual_waived,
            "discrepancy_detected": out_c.actual_discrepancy,
            "exact_inr_error": _inr_error(amt_c, expected_amount_inr),
            "delta_vs_direct_gemini_inr": _inr_error(amt_c, amt_a),
            "evidence_verified_count": out_c.evidence_verified_count,
            "evidence_total_count": out_c.evidence_total_count,
            "latency_ms": q2(out_c.latency_ms),
            "latency_p50_ms": q2(decimal_percentile(lat_c_list, 50)),
            "latency_p95_ms": q2(decimal_percentile(lat_c_list, 95)),
            "input_tokens": out_c.input_tokens,
            "output_tokens": out_c.output_tokens,
            "thought_tokens": out_c.thought_tokens,
            "total_tokens": out_c.total_tokens,
            "estimated_cost_usd": q6(cost_c),
            "abstention_reason": out_c.abstention_reason,
            "validation_failures": out_c.validation_failures,
            "conflicting_clauses": out_c.conflicting_clauses,
            "raw_extracted_json": out_c.raw_extracted_json,
            "compiled_rule_schemas": out_c.compiled_rule_schemas,
            "compiled_pydantic_rules": out_c.compiled_rule_schemas,
            "decimal_calculation_trace": out_c.decimal_calculation_trace,
            "decimal_trace": out_c.decimal_calculation_trace,
            "verified_citations": enriched_c_citations,
        },
        "carbon_synthesis": (
            {
                "system_id": "D",
                "model_id": out_d.synthesis_model_id,
                "plain_language_assessment": out_d.carbon_summary,
                "synthesis_latency_ms": q2(out_d.synthesis_latency_ms),
                "synthesis_total_tokens": out_d.synthesis_total_tokens,
                "raw_synthesis": out_d.safe_raw_output.get("carbon"),
            }
            if out_d is not None
            else None
        ),
    }

    history.append(
        {
            "run_id": run_id,
            "run_timestamp_utc": result_payload["run_timestamp_utc"],
            "case_id": selected_case_id,
            "document_sha256": primary_doc["document_sha256"],
            "direct_gemini": {
                "outcome": result_payload["direct_gemini"]["outcome"],
                "total_amount_inr": result_payload["direct_gemini"]["total_amount_inr"],
                "exact_inr_error": result_payload["direct_gemini"]["exact_inr_error"],
                "latency_ms": result_payload["direct_gemini"]["latency_ms"],
                "total_tokens": result_payload["direct_gemini"]["total_tokens"],
            },
            "crashlab_compiler": {
                "outcome": result_payload["crashlab_compiler"]["outcome"],
                "total_amount_inr": result_payload["crashlab_compiler"]["total_amount_inr"],
                "exact_inr_error": result_payload["crashlab_compiler"]["exact_inr_error"],
                "latency_ms": result_payload["crashlab_compiler"]["latency_ms"],
                "total_tokens": result_payload["crashlab_compiler"]["total_tokens"],
            },
        }
    )

    (results_dir / "live_side_by_side_latest.json").write_text(
        json.dumps(result_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    history_path.write_text(
        json.dumps(history[-50:], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result_payload
