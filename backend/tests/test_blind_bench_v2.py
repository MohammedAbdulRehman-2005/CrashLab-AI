"""Independent dataset & ground-truth integrity test suite for CFCR-Bench-v2-Blind.

Verifies:
1. Official PDF manifest & on-disk SHA-256 / %PDF- magic / non-encrypted PyMuPDF +
   pdfplumber readability across >= 3 unseen Indian issuers.
2. Strict out-of-distribution disjointness vs benchmark_v1.json (0 issuer overlap,
   0 document SHA-256 overlap), case count bounds (45 <= N <= 65), >= 30% abstention
   ratio, all 5 required categories represented across all 3 issuers, zero synthetic
   bank names, and zero gold-answer leakage into scenarios.
3. Exact PyMuPDF page text grounding for every case's `document_pages` against its
   on-disk PDF in `data/documents_v2/<sha256>.pdf`.
4. Exact/normalized verbatim grounding of EVERY cited `source_quote` on its exact
   1-indexed PDF page via CrashLab's `verify_textual_quote`.
5. Independent first-principles Python `Decimal` recomputation (ROUND_HALF_UP to
   0.01 INR) for EVERY answerable case's base, GST, total, waiver, and discrepancy.
6. End-to-end schema compatibility with `eval.baselines.build_doc_and_pages`.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any

import pdfplumber
import pymupdf
import pytest

from backend.compiler.verifier import verify_textual_quote
from backend.schemas.common import TextualMatchStatus
from backend.schemas.evidence import PageEvidence
from backend.schemas.rules import RuleType
from eval.baselines import build_doc_and_pages

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "data" / "documents_v2" / "manifest.json"
V1_DATASET_PATH = ROOT / "eval" / "dataset" / "benchmark_v1.json"
V2_DATASET_PATH = ROOT / "eval" / "dataset" / "benchmark_test_v2.json"

FORBIDDEN_V1_ISSUERS = {
    "HDFC Bank",
    "ICICI Bank",
    "SBI Card",
    "Reserve Bank of India",
}

REQUIRED_CATEGORIES = {
    "numerical_fee_slab_gst",
    "forex_dcc_cashback_exclusions",
    "historical_version_shift",
    "missing_info_ambiguous_abstention",
    "adversarial_layout_stress",
}

ALLOWED_OFFICIAL_DOMAINS = (
    "https://www.axis.bank.in/",
    "https://av.sc.com/",
    "https://av.sc.bank.in/",
    "https://www.au.bank.in/",
)

PAISE = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


def _q2(val: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 28
        return val.quantize(PAISE, rounding=ROUND_HALF_UP)


def _fmt2(val: Decimal) -> str:
    return format(_q2(val), "f")


@pytest.fixture(scope="module")
def v2_manifest() -> dict[str, Any]:
    assert MANIFEST_PATH.is_file(), f"Missing manifest: {MANIFEST_PATH}"
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def v2_dataset() -> dict[str, Any]:
    assert V2_DATASET_PATH.is_file(), f"Missing dataset: {V2_DATASET_PATH}"
    return json.loads(V2_DATASET_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pdf_text_cache(v2_manifest: dict[str, Any]) -> dict[str, dict[int, str]]:
    """Extract PyMuPDF page text once per real PDF on disk for fast verification."""
    cache: dict[str, dict[int, str]] = {}
    for entry in v2_manifest["documents"]:
        pdf_abs = ROOT / entry["pdf_path"]
        pages: dict[int, str] = {}
        with pymupdf.open(pdf_abs) as doc:
            for idx in range(len(doc)):
                pages[idx + 1] = doc[idx].get_text("text") or ""
        cache[entry["sha256"]] = pages
    return cache


# ==================== 1. MANIFEST & GENUINE OFFICIAL PDF INTEGRITY ====================


def test_manifest_and_official_pdfs_on_disk(v2_manifest: dict[str, Any]) -> None:
    docs = v2_manifest["documents"]
    assert len(docs) >= 3, "Manifest must contain official PDFs from at least 3 unseen issuers"

    issuers = {d["issuer"] for d in docs}
    assert len(issuers) >= 3, f"Expected >= 3 distinct unseen issuers, got {issuers}"
    assert issuers.isdisjoint(FORBIDDEN_V1_ISSUERS), f"Issuer overlap with v1: {issuers & FORBIDDEN_V1_ISSUERS}"

    seen_shas: set[str] = set()
    for entry in docs:
        sha = entry["sha256"]
        assert len(sha) == 64 and all(ch in "0123456789abcdef" for ch in sha)
        assert sha not in seen_shas, f"Duplicate SHA-256 in manifest: {sha}"
        seen_shas.add(sha)

        rel_path = entry["pdf_path"]
        assert rel_path == f"data/documents_v2/{sha}.pdf"
        pdf_abs = ROOT / rel_path
        assert pdf_abs.is_file(), f"PDF file missing on disk: {pdf_abs}"

        raw = pdf_abs.read_bytes()
        assert raw.startswith(b"%PDF-"), f"File {pdf_abs} lacks %PDF- magic header"
        assert hashlib.sha256(raw).hexdigest() == sha
        assert len(raw) == entry["file_size_bytes"]

        url = entry["source_url"]
        assert url.startswith("https://"), f"Non-HTTPS URL: {url}"
        assert any(url.startswith(dom) for dom in ALLOWED_OFFICIAL_DOMAINS), (
            f"URL not on verified official issuer domain: {url}"
        )
        assert entry["retrieved_at_utc"]
        assert entry["provenance_kind"] == "live_official_fetch"

        with pymupdf.open(pdf_abs) as fdoc:
            assert not fdoc.is_encrypted, f"PDF {pdf_abs} is encrypted"
            assert len(fdoc) == entry["page_count"]
            assert len(fdoc) >= 1
            assert (fdoc[0].get_text("text") or "").strip(), f"Page 1 of {pdf_abs} has no text"

        with pdfplumber.open(pdf_abs) as pdoc:
            assert len(pdoc.pages) == entry["page_count"]


# ==================== 2. DATASET INVARIANTS, OOD DISJOINTNESS & LEAKAGE GUARD ====================


def test_blind_bench_v2_dataset_invariants_and_ood_disjointness(
    v2_dataset: dict[str, Any],
) -> None:
    raw_text = V2_DATASET_PATH.read_text(encoding="utf-8")
    for forbidden_mock in (
        "Horizon Reference Bank",
        "Meridian Reference Bank",
        "Cascade Reference Bank",
        "Vanguard Reference Bank",
        "Pinnacle Reference Bank",
        "Sample Test Bank",
        "Dummy Bank",
        "Mock Bank",
    ):
        assert forbidden_mock not in raw_text, f"Synthetic bank found: {forbidden_mock}"

    assert v2_dataset["dataset_id"] == "CFCR-Bench-v2-Blind"
    assert v2_dataset["dataset_version"] == "2.0.0"

    cases = v2_dataset["cases"]
    assert 45 <= len(cases) <= 65, f"Case count {len(cases)} outside [45, 65]"
    assert 48 <= len(cases) <= 60, f"Case count {len(cases)} outside target [48, 60]"

    case_ids = [c["case_id"] for c in cases]
    assert len(case_ids) == len(set(case_ids)), "Duplicate case_ids found"

    v2_issuers = {c["issuer"] for c in cases}
    assert len(v2_issuers) >= 3, f"Expected >= 3 unseen issuers, got {v2_issuers}"
    assert v2_issuers.isdisjoint(FORBIDDEN_V1_ISSUERS), (
        f"Overlap with forbidden v1 issuers: {v2_issuers & FORBIDDEN_V1_ISSUERS}"
    )

    # Cross-check against actual benchmark_v1.json issuers and SHA-256 hashes
    if V1_DATASET_PATH.is_file():
        v1 = json.loads(V1_DATASET_PATH.read_text(encoding="utf-8"))
        v1_issuers = {d["issuer"] for c in v1["cases"] for d in c["documents"]}
        v1_shas = {d["document_sha256"] for c in v1["cases"] for d in c["documents"]}
        v2_shas = {d["document_sha256"] for c in cases for d in c["documents"]}
        assert v1_issuers.isdisjoint(v2_issuers), f"Issuer leakage vs v1: {v1_issuers & v2_issuers}"
        assert v1_shas.isdisjoint(v2_shas), f"PDF SHA-256 overlap vs v1: {v1_shas & v2_shas}"

    # Per-issuer balance (16-20 cases per unseen issuer)
    counts_by_issuer: dict[str, int] = {}
    cats_by_issuer: dict[str, set[str]] = {}
    for c in cases:
        iss = c["issuer"]
        counts_by_issuer[iss] = counts_by_issuer.get(iss, 0) + 1
        cats_by_issuer.setdefault(iss, set()).add(c["category"])
    for iss, cnt in counts_by_issuer.items():
        assert 16 <= cnt <= 20, f"Issuer {iss} has {cnt} cases (expected 16-20)"
        assert cats_by_issuer[iss] == REQUIRED_CATEGORIES, (
            f"Issuer {iss} missing required categories: {REQUIRED_CATEGORIES - cats_by_issuer[iss]}"
        )

    # Category representation & abstention ratio >= 0.30
    all_cats = {c["category"] for c in cases}
    assert REQUIRED_CATEGORIES.issubset(all_cats), f"Missing categories: {REQUIRED_CATEGORIES - all_cats}"

    abstain_cases = [c for c in cases if c["gold"]["expects_abstention"]]
    abstain_ratio = Decimal(len(abstain_cases)) / Decimal(len(cases))
    assert abstain_ratio >= Decimal("0.30"), (
        f"Abstention ratio {abstain_ratio:.4f} < 0.30 ({len(abstain_cases)}/{len(cases)})"
    )

    valid_rule_types = {rt.value for rt in RuleType}
    forbidden_scenario_keys = {
        "gold",
        "expected",
        "expected_total_inr",
        "expected_total_amount_inr",
        "expected_base_inr",
        "expected_base_amount_inr",
        "calculation_notes",
        "ground_truth_decimal_formula",
    }

    for c in cases:
        assert c["split"] == "blind_test_v2"
        assert c["provenance_kind"] == "live_official_fetch"
        assert c["independent_validation_status"] == "verified_decimal_script"
        assert c["charge_type"] in valid_rule_types, f"Invalid charge_type: {c['charge_type']}"
        assert c["ground_truth_decimal_formula"], f"Empty formula in {c['case_id']}"
        assert c["source_url"].startswith("https://")
        assert c["pdf_path"].startswith("data/documents_v2/") and c["pdf_path"].endswith(".pdf")

        # Strict gold/expected parity
        gold = c["gold"]
        exp = c["expected"]
        assert gold["expected_status"] == exp["status"]
        assert gold["expects_abstention"] == exp["expects_abstention"]
        assert gold["expects_abstention"] == (gold["expected_status"] == "abstain")
        assert gold["expected_base_amount_inr"] == exp["expected_base_inr"]
        assert gold["expected_gst_amount_inr"] == exp["expected_gst_inr"]
        assert gold["expected_total_amount_inr"] == exp["expected_total_inr"]
        assert gold["expected_waived"] == exp["expected_waived"]
        assert gold["expected_discrepancy"] == exp["expected_discrepancy"]

        # Zero leakage into scenario
        scen = c["scenario"]
        assert forbidden_scenario_keys.isdisjoint(scen.keys()), (
            f"Gold leakage in scenario of {c['case_id']}"
        )


# ==================== 3. PDF PATH, SHA-256 & REAL EXTRACTED PAGES ====================


def test_every_case_pdf_path_sha256_and_real_extracted_pages(
    v2_dataset: dict[str, Any],
    pdf_text_cache: dict[str, dict[int, str]],
) -> None:
    cases_with_tables = 0
    for c in v2_dataset["cases"]:
        cid = c["case_id"]
        pdf_abs = ROOT / c["pdf_path"]
        assert pdf_abs.is_file(), f"{cid}: pdf_path does not exist: {pdf_abs}"
        sha = c["source_document_sha256"]
        assert c["pdf_path"] == f"data/documents_v2/{sha}.pdf"
        assert sha in pdf_text_cache, f"{cid}: SHA-256 not in manifest"

        page_nums = [p["page_number"] for p in c["document_pages"]]
        assert page_nums == c["source_page_numbers"], f"{cid}: source_page_numbers mismatch"

        has_table = False
        for doc in c["documents"]:
            d_sha = doc["document_sha256"]
            d_pdf = ROOT / doc["pdf_path"]
            assert d_pdf.is_file(), f"{cid}: doc pdf_path missing: {d_pdf}"
            assert doc["pdf_path"] == f"data/documents_v2/{d_sha}.pdf"
            assert doc["provenance"] == "live_official_fetch"
            assert doc["source_url"].startswith("https://")
            assert d_sha in pdf_text_cache

            for pg in doc["pages"]:
                pno = pg["page_number"]
                assert pno in pdf_text_cache[d_sha], f"{cid}: invalid page {pno}"
                assert pg["text"] == pdf_text_cache[d_sha][pno], (
                    f"{cid}: page {pno} text diverged from real on-disk PDF!"
                )
                if pg.get("tables"):
                    has_table = True
        if has_table:
            cases_with_tables += 1

    assert cases_with_tables >= 30, (
        f"Expected >= 30 cases with real pdfplumber tables, got {cases_with_tables}"
    )


# ==================== 4. VERBATIM SOURCE QUOTE GROUNDING ON CITED PDF PAGES ====================


def test_every_source_quote_grounded_on_cited_pdf_page(
    v2_dataset: dict[str, Any],
) -> None:
    for c in v2_dataset["cases"]:
        cid = c["case_id"]
        quotes = c["gold"]["source_quotes"]
        assert len(quotes) >= 1, f"{cid}: must have >= 1 grounded source_quote"

        pages_by_doc: dict[str, dict[int, PageEvidence]] = {}
        for doc in c["documents"]:
            did = doc["document_id"]
            pages_by_doc[did] = {
                p["page_number"]: PageEvidence(
                    evidence_id=f"{did}_p{p['page_number']:03d}",
                    document_id=did,
                    page_number=p["page_number"],
                    text=p["text"],
                    char_count=len(p["text"]),
                    has_text_layer=bool(p["text"].strip()),
                )
                for p in doc["pages"]
            }

        for q in quotes:
            did = q["document_id"]
            pno = int(q["page_number"])
            qtext = q["source_quote"]
            assert did in pages_by_doc, f"{cid}: quote cites unknown doc {did}"
            status, matched_pg, _span, issues = verify_textual_quote(
                qtext, pno, pages_by_doc[did]
            )
            assert status in {
                TextualMatchStatus.EXACT_MATCH,
                TextualMatchStatus.NORMALIZED_MATCH,
            }, f"{cid} p{pno}: quote grounding failed ({status}, issues={issues}): {qtext!r}"
            assert matched_pg == pno


# ==================== 5. INDEPENDENT FIRST-PRINCIPLES DECIMAL MATH VERIFICATION ====================


def _independent_recompute(case: dict[str, Any]) -> tuple[str | None, str | None, str | None, bool | None, bool | None]:
    """Independently compute (base, gst, total, waived, discrepancy) purely from scenario + contractual rate."""
    cid = case["case_id"]
    rt = case["charge_type"]
    scen = case["scenario"]
    ctx = scen["context"]
    ef = case["gold"]["expected_fields"]

    base: Decimal | None = None
    gst: Decimal | None = None
    total: Decimal | None = None
    waived: bool | None = None

    with localcontext() as dctx:
        dctx.prec = 28
        if rt in {"joining_fee", "renewal_fee"}:
            base = _q2(Decimal(ef["base_fee_or_rate"]))
            gst_pct = Decimal(ctx["gst_rate_percent"])
            gst = _q2(base * gst_pct / HUNDRED)
            total = _q2(base + gst)

        elif rt == "tax_rule":
            base = _q2(Decimal(ctx["taxable_amount_inr"]))
            gst_pct = Decimal(ef["base_fee_or_rate"])
            gst = _q2(base * gst_pct / HUNDRED)
            total = _q2(base + gst)

        elif rt == "interest_rate":
            bal = Decimal(ctx["revolved_balance_inr"])
            days = Decimal(ctx["days"])
            monthly = Decimal(ef["base_fee_or_rate"])
            gst_pct = Decimal(ctx["gst_rate_percent"])
            base = _q2(bal * (monthly * Decimal("12") / HUNDRED / Decimal("365")) * days)
            gst = _q2(base * gst_pct / HUNDRED)
            total = _q2(base + gst)

        elif rt == "late_fee_slab":
            bal = Decimal(ctx["statement_balance_inr"])
            gst_pct = Decimal(ctx["gst_rate_percent"])
            pay = Decimal(ctx["payment_amount_inr"]) if "payment_amount_inr" in ctx else None
            mad = Decimal(ctx["minimum_amount_due_inr"]) if "minimum_amount_due_inr" in ctx else None
            if pay is not None and mad is not None and pay >= mad:
                base = ZERO
            else:
                eff = max(ZERO, bal - pay) if pay is not None else bal
                # Standard Chartered MITC P5 (w.e.f. 1 May 2024)
                if eff <= Decimal("100"):
                    base = ZERO
                elif eff <= Decimal("500"):
                    base = Decimal("100.00")
                elif eff <= Decimal("5000"):
                    base = Decimal("500.00")
                elif eff <= Decimal("10000"):
                    base = Decimal("700.00")
                else:
                    base = Decimal("1200.00")
            gst = _q2(base * gst_pct / HUNDRED)
            total = _q2(base + gst)

        elif rt == "foreign_transaction_fee":
            tx = Decimal(ctx["foreign_tx_inr"])
            rate = Decimal(ef["base_fee_or_rate"])
            gst_pct = Decimal(ctx["gst_rate_percent"])
            base = _q2(tx * rate / HUNDRED)
            gst = _q2(base * gst_pct / HUNDRED)
            total = _q2(base + gst)

        elif rt == "cashback_limit":
            spend = Decimal(ctx["cashback_spend_inr"])
            cat = str(ctx.get("spend_category", "")).strip().lower()
            if cat in {"rent", "fuel"}:
                base = ZERO
                total = ZERO
            else:
                rate = Decimal(ef["base_fee_or_rate"])
                raw = _q2(spend * rate / HUNDRED)
                cap = Decimal(ef["cap_inr"]) if ef.get("cap_inr") is not None else None
                prior = Decimal(ctx.get("prior_period_cashback_inr", "0"))
                if cap is not None:
                    earned = min(raw, max(ZERO, cap - prior))
                else:
                    earned = raw
                base = _q2(earned)
                total = _q2(earned)
            gst = None

        elif rt == "annual_fee_waiver":
            spend = Decimal(ctx["annual_spend_inr"])
            excl = Decimal(ctx.get("excluded_spend_inr", "0"))
            thresh = Decimal(ef["base_fee_or_rate"])
            eligible = _q2(max(ZERO, spend - excl))
            waived = eligible >= thresh
            if waived:
                base = ZERO
                gst = ZERO
                total = ZERO
            else:
                base = None
                gst = None
                total = None
        else:
            raise AssertionError(f"Unhandled rule type in independent verifier for {cid}: {rt}")

    disc: bool | None = None
    rep = scen.get("reported_charge_inr")
    if rep is not None:
        rep_d = _q2(Decimal(rep))
        cmp_d = total if scen.get("reported_tax_included", True) else base
        if cmp_d is not None:
            disc = rep_d != _q2(cmp_d)

    return (
        _fmt2(base) if base is not None else None,
        _fmt2(gst) if gst is not None else None,
        _fmt2(total) if total is not None else None,
        waived,
        disc,
    )


def test_independent_decimal_math_verification_all_answerable_cases(
    v2_dataset: dict[str, Any],
) -> None:
    computed_checked = 0
    abstain_checked = 0

    for c in v2_dataset["cases"]:
        cid = c["case_id"]
        gold = c["gold"]
        if gold["expected_status"] == "abstain":
            abstain_checked += 1
            assert gold["expects_abstention"] is True
            assert gold["expected_version_id"] is None
            assert gold["expected_base_amount_inr"] is None
            assert gold["expected_gst_amount_inr"] is None
            assert gold["expected_total_amount_inr"] is None
            assert gold["expected_discrepancy"] is None
            assert len(gold["expected_abstention_categories"]) >= 1, (
                f"{cid}: abstain case must list >= 1 expected_abstention_categories"
            )
            continue

        computed_checked += 1
        assert gold["expects_abstention"] is False
        assert gold["expected_version_id"] in {d["document_id"] for d in c["documents"]}
        assert len(gold["gold_evidence_pages"]) >= 1

        exp_base, exp_gst, exp_total, exp_waived, exp_disc = _independent_recompute(c)

        for field_name, got, want in (
            ("expected_base_amount_inr", gold["expected_base_amount_inr"], exp_base),
            ("expected_gst_amount_inr", gold["expected_gst_amount_inr"], exp_gst),
            ("expected_total_amount_inr", gold["expected_total_amount_inr"], exp_total),
        ):
            if want is None:
                assert got is None, f"{cid}: {field_name} expected None, got {got}"
            else:
                assert got is not None, f"{cid}: {field_name} missing (expected {want})"
                diff = abs(Decimal(got) - Decimal(want))
                assert diff <= PAISE, f"{cid}: {field_name} diff {diff} > 0.01 ({got} vs {want})"
                assert got == want, f"{cid}: {field_name} exact mismatch ({got} vs {want})"

        assert gold["expected_waived"] == exp_waived, (
            f"{cid}: waived mismatch ({gold['expected_waived']} vs {exp_waived})"
        )
        assert gold["expected_discrepancy"] == exp_disc, (
            f"{cid}: discrepancy mismatch ({gold['expected_discrepancy']} vs {exp_disc})"
        )

    assert computed_checked >= 30
    assert abstain_checked >= 16


# ==================== 6. BASELINE PIPELINE COMPATIBILITY ====================


def test_baselines_document_loader_compatibility(v2_dataset: dict[str, Any]) -> None:
    for c in v2_dataset["cases"]:
        for raw_doc in c["documents"]:
            doc, pages = build_doc_and_pages(raw_doc, variant_override=c["scenario"].get("variant"))
            assert doc.document_id == raw_doc["document_id"]
            assert doc.issuer == raw_doc["issuer"]
            assert doc.document_sha256 == raw_doc["document_sha256"]
            assert len(pages) == len(raw_doc["pages"])
            assert all(p.has_text_layer for p in pages)
