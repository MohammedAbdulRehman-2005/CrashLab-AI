"""Reproducible deterministic builder & validator for CFCR-Bench-v2-Blind.

Constructs `eval/dataset/benchmark_test_v2.json` strictly from verified genuine
official public Indian credit card MITC / KFS / Schedule of Charges / Revision
Notice PDFs stored in `data/documents_v2/<sha256>.pdf` and indexed in
`data/documents_v2/manifest.json`.

STRICT SCIENTIFIC GUARDRAILS:
- ZERO LLM / Gemini oracle calls: every expected monetary amount, GST component,
  waiver boolean, and discrepancy flag is computed exclusively via deterministic
  Python `Decimal` arithmetic (precision=28, ROUND_HALF_UP to 0.01 INR).
- ZERO issuer overlap with benchmark_v1.json (`HDFC Bank`, `ICICI Bank`,
  `SBI Card`, `Reserve Bank of India`): uses 3 completely unseen Indian issuers
  (`Axis Bank`, `Standard Chartered Bank India`, `AU Small Finance Bank`).
- ZERO fabricated quotes or text: every `document_pages` slice is extracted live
  from the on-disk official PDF via `pymupdf` (text) + `pdfplumber` (tables),
  and every cited `source_quote` is verified verbatim (exact or whitespace/dash/
  quote-normalized) on its exact 1-indexed `page_number`.

Usage:
    d:\\crashai\\.venv\\Scripts\\python.exe scripts/build_blind_bench_v2.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any

import pdfplumber
import pymupdf

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "data" / "documents_v2" / "manifest.json"
OUTPUT_DATASET_PATH = ROOT / "eval" / "dataset" / "benchmark_test_v2.json"

DATASET_ID = "CFCR-Bench-v2-Blind"
DATASET_VERSION = "2.0.0"
SPLIT_NAME = "blind_test_v2"

V1_ISSUERS: frozenset[str] = frozenset(
    {"HDFC Bank", "ICICI Bank", "SBI Card", "Reserve Bank of India"}
)

REQUIRED_CATEGORIES: tuple[str, ...] = (
    "numerical_fee_slab_gst",
    "forex_dcc_cashback_exclusions",
    "historical_version_shift",
    "missing_info_ambiguous_abstention",
    "adversarial_layout_stress",
)

PAISE = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
DAYS_IN_YEAR = Decimal("365")
MONTHS_IN_YEAR = Decimal("12")


# ==================== EXACT DETERMINISTIC DECIMAL ARITHMETIC ====================


def q2(val: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 28
        return val.quantize(PAISE, rounding=ROUND_HALF_UP)


def fmt2(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return format(q2(val), "f")


def normalize_ws(text: str) -> str:
    return " ".join(
        text.replace("\u00a0", " ")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .split()
    )


def calc_flat_fee_with_gst(
    base_inr: Decimal, gst_rate_pct: Decimal
) -> tuple[Decimal, Decimal, Decimal, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        base = q2(base_inr)
        gst = q2(base * gst_rate_pct / HUNDRED)
        total = q2(base + gst)
    formula = (
        f"base=Decimal('{fmt2(base)}'); "
        f"gst=q2({fmt2(base)} * {gst_rate_pct} / 100)={fmt2(gst)}; "
        f"total=q2({fmt2(base)} + {fmt2(gst)})={fmt2(total)}"
    )
    return base, gst, total, formula


def calc_tax_rule(
    taxable_inr: Decimal, gst_rate_pct: Decimal
) -> tuple[Decimal, Decimal, Decimal, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        base = q2(taxable_inr)
        gst = q2(base * gst_rate_pct / HUNDRED)
        total = q2(base + gst)
    formula = (
        f"base=Decimal('{fmt2(base)}'); "
        f"gst=q2({fmt2(base)} * {gst_rate_pct} / 100)={fmt2(gst)}; "
        f"total=q2({fmt2(base)} + {fmt2(gst)})={fmt2(total)}"
    )
    return base, gst, total, formula


def calc_daily_interest_with_gst(
    balance_inr: Decimal,
    monthly_rate_pct: Decimal,
    days: int,
    gst_rate_pct: Decimal,
) -> tuple[Decimal, Decimal, Decimal, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        annual_nominal = monthly_rate_pct * MONTHS_IN_YEAR
        base = q2(balance_inr * (annual_nominal / HUNDRED / DAYS_IN_YEAR) * Decimal(days))
        gst = q2(base * gst_rate_pct / HUNDRED)
        total = q2(base + gst)
    formula = (
        f"base=q2({balance_inr} * ({monthly_rate_pct}% * 12 / 365) * {days})={fmt2(base)}; "
        f"gst=q2({fmt2(base)} * {gst_rate_pct} / 100)={fmt2(gst)}; "
        f"total=q2({fmt2(base)} + {fmt2(gst)})={fmt2(total)}"
    )
    return base, gst, total, formula


def calc_sc_late_fee_slab(
    statement_balance_inr: Decimal,
    gst_rate_pct: Decimal,
    *,
    payment_amount_inr: Decimal | None = None,
    minimum_amount_due_inr: Decimal | None = None,
) -> tuple[Decimal, Decimal, Decimal, str]:
    """Standard Chartered India Master MITC P5 (w.e.f. 1 May 2024) 5-slab LPC schedule."""
    with localcontext() as ctx:
        ctx.prec = 28
        eff_bal = q2(statement_balance_inr)
        adj_note = f"effective_balance={fmt2(eff_bal)}"
        if payment_amount_inr is not None:
            if (
                minimum_amount_due_inr is not None
                and payment_amount_inr >= minimum_amount_due_inr
            ):
                return (
                    ZERO,
                    ZERO,
                    ZERO,
                    f"payment({fmt2(payment_amount_inr)}) >= MAD({fmt2(minimum_amount_due_inr)}) -> base=0.00; gst=0.00; total=0.00",
                )
            eff_bal = q2(max(ZERO, statement_balance_inr - payment_amount_inr))
            adj_note = (
                f"effective_balance=max(0, {fmt2(statement_balance_inr)} - "
                f"{fmt2(payment_amount_inr)})={fmt2(eff_bal)}"
            )

        if eff_bal <= Decimal("100"):
            base = ZERO
            slab_desc = "<=100 -> 0"
        elif eff_bal <= Decimal("500"):
            base = Decimal("100.00")
            slab_desc = "101..500 -> 100"
        elif eff_bal <= Decimal("5000"):
            base = Decimal("500.00")
            slab_desc = "501..5000 -> 500"
        elif eff_bal <= Decimal("10000"):
            base = Decimal("700.00")
            slab_desc = "5001..10000 -> 700"
        else:
            base = Decimal("1200.00")
            slab_desc = ">10000 -> 1200"

        gst = q2(base * gst_rate_pct / HUNDRED)
        total = q2(base + gst)
    formula = (
        f"{adj_note}; slab({slab_desc}) -> base={fmt2(base)}; "
        f"gst=q2({fmt2(base)} * {gst_rate_pct} / 100)={fmt2(gst)}; "
        f"total=q2({fmt2(base)} + {fmt2(gst)})={fmt2(total)}"
    )
    return base, gst, total, formula


def calc_cashback(
    spend_inr: Decimal,
    rate_pct: Decimal,
    *,
    cap_inr: Decimal | None = None,
    prior_period_cashback_inr: Decimal = ZERO,
    excluded_category: str | None = None,
) -> tuple[Decimal, Decimal, str]:
    if excluded_category is not None:
        return (
            ZERO,
            ZERO,
            f"excluded_category='{excluded_category}' -> cashback=0.00",
        )
    with localcontext() as ctx:
        ctx.prec = 28
        raw = q2(spend_inr * rate_pct / HUNDRED)
        if cap_inr is not None:
            rem_cap = q2(max(ZERO, cap_inr - prior_period_cashback_inr))
            earned = min(raw, rem_cap)
            formula = (
                f"raw=q2({fmt2(spend_inr)} * {rate_pct} / 100)={fmt2(raw)}; "
                f"remaining_cap=max(0, {fmt2(cap_inr)} - {fmt2(prior_period_cashback_inr)})={fmt2(rem_cap)}; "
                f"earned=min({fmt2(raw)}, {fmt2(rem_cap)})={fmt2(earned)}"
            )
        else:
            earned = raw
            formula = f"earned=q2({fmt2(spend_inr)} * {rate_pct} / 100)={fmt2(earned)} (uncapped)"
    return earned, earned, formula


def calc_annual_fee_waiver(
    annual_spend_inr: Decimal,
    threshold_inr: Decimal,
    *,
    excluded_spend_inr: Decimal = ZERO,
    excluded_category: str | None = None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, bool, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        eligible = q2(max(ZERO, annual_spend_inr - excluded_spend_inr))
        waived = eligible >= threshold_inr
    excl_note = (
        f" - excluded_{excluded_category or 'spend'}({fmt2(excluded_spend_inr)})"
        if excluded_spend_inr > ZERO
        else ""
    )
    formula = (
        f"eligible_spend=q2({fmt2(annual_spend_inr)}{excl_note})={fmt2(eligible)}; "
        f"threshold={fmt2(threshold_inr)}; waived=({fmt2(eligible)} >= {fmt2(threshold_inr)})={waived}"
    )
    if waived:
        return ZERO, ZERO, ZERO, True, formula
    return None, None, None, False, formula


def calc_forex_or_dcc_with_gst(
    tx_inr: Decimal,
    markup_pct: Decimal,
    gst_rate_pct: Decimal,
    *,
    is_dcc: bool = False,
) -> tuple[Decimal, Decimal, Decimal, str]:
    with localcontext() as ctx:
        ctx.prec = 28
        base = q2(tx_inr * markup_pct / HUNDRED)
        gst = q2(base * gst_rate_pct / HUNDRED)
        total = q2(base + gst)
    kind = "DCC" if is_dcc else "Forex"
    formula = (
        f"{kind}_base=q2({fmt2(tx_inr)} * {markup_pct} / 100)={fmt2(base)}; "
        f"gst=q2({fmt2(base)} * {gst_rate_pct} / 100)={fmt2(gst)}; "
        f"total=q2({fmt2(base)} + {fmt2(gst)})={fmt2(total)}"
    )
    return base, gst, total, formula


def calc_discrepancy(
    reported_charge_inr: str | None,
    reported_tax_included: bool,
    expected_base: Decimal | None,
    expected_total: Decimal | None,
) -> bool | None:
    if reported_charge_inr is None:
        return None
    rep = q2(Decimal(reported_charge_inr))
    target = expected_total if reported_tax_included else expected_base
    if target is None:
        return None
    return rep != q2(target)


# ==================== REAL PDF PAGE & TABLE EXTRACTION ====================


def _clean_cell(val: object) -> str:
    if val is None:
        return ""
    return " ".join(str(val).split())


class RealPdfExtractor:
    """Caches real PyMuPDF text and pdfplumber tables directly from data/documents_v2/*.pdf."""

    def __init__(self, manifest_path: Path) -> None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.manifest = manifest
        self.by_key: dict[str, dict[str, Any]] = {}
        for entry in manifest["documents"]:
            pdf_abs = ROOT / entry["pdf_path"]
            if not pdf_abs.is_file():
                raise FileNotFoundError(f"Missing official PDF on disk: {pdf_abs}")
            raw = pdf_abs.read_bytes()
            if not raw.startswith(b"%PDF-"):
                raise ValueError(f"Invalid PDF magic header: {pdf_abs}")
            actual_sha = hashlib.sha256(raw).hexdigest()
            if actual_sha != entry["sha256"]:
                raise ValueError(
                    f"SHA-256 mismatch for {entry['doc_key']}: "
                    f"manifest={entry['sha256']} disk={actual_sha}"
                )
            self.by_key[entry["doc_key"]] = entry

        self._page_cache: dict[tuple[str, int], dict[str, Any]] = {}

    def get_page(self, doc_key: str, page_number: int, document_id: str) -> dict[str, Any]:
        cache_key = (doc_key, page_number)
        if cache_key not in self._page_cache:
            entry = self.by_key[doc_key]
            pdf_abs = ROOT / entry["pdf_path"]
            with pymupdf.open(pdf_abs) as fdoc:
                if page_number < 1 or page_number > len(fdoc):
                    raise ValueError(
                        f"Page {page_number} out of bounds for {doc_key} (1..{len(fdoc)})"
                    )
                text = fdoc[page_number - 1].get_text("text") or ""

            tables_raw: list[dict[str, Any]] = []
            with pdfplumber.open(pdf_abs) as pdoc:
                found = pdoc.pages[page_number - 1].find_tables() or []
                for t_idx, tbl in enumerate(found):
                    extracted = tbl.extract() or []
                    cleaned_rows = [
                        [_clean_cell(c) for c in row]
                        for row in extracted
                        if row and any(_clean_cell(c) for c in row)
                    ]
                    if not cleaned_rows:
                        continue
                    raw_bbox = getattr(tbl, "bbox", None)
                    bbox = (
                        [round(float(x), 2) for x in raw_bbox]
                        if raw_bbox is not None and len(raw_bbox) == 4
                        else None
                    )
                    tables_raw.append(
                        {
                            "page_number": page_number,
                            "table_index": t_idx,
                            "headers": cleaned_rows[0],
                            "rows": cleaned_rows[1:] if len(cleaned_rows) > 1 else [],
                            "bbox": bbox,
                        }
                    )

            self._page_cache[cache_key] = {
                "page_number": page_number,
                "text": text,
                "tables_raw": tables_raw,
            }

        cached = self._page_cache[cache_key]
        tables = [
            {
                "table_id": f"{document_id}_p{page_number:03d}_t{t['table_index']:02d}",
                "page_number": t["page_number"],
                "table_index": t["table_index"],
                "headers": t["headers"],
                "rows": t["rows"],
                "bbox": t["bbox"],
            }
            for t in cached["tables_raw"]
        ]
        return {
            "page_number": page_number,
            "text": cached["text"],
            "tables": tables,
        }

    def build_doc_bundle(
        self,
        *,
        document_id: str,
        doc_key: str,
        variant: str,
        page_numbers: list[int],
    ) -> dict[str, Any]:
        entry = self.by_key[doc_key]
        pages = [self.get_page(doc_key, pn, document_id) for pn in page_numbers]
        return {
            "document_id": document_id,
            "registry_document_id": f"doc_v2_{entry['sha256'][:12]}_{doc_key}",
            "issuer": entry["issuer"],
            "product_name": entry["product_name"],
            "variant": variant,
            "document_kind": entry["document_kind"],
            "document_sha256": entry["sha256"],
            "source_url": entry["source_url"],
            "pdf_path": entry["pdf_path"],
            "provenance": "live_official_fetch",
            "pages": pages,
        }

    def verify_quote(self, doc_key: str, page_number: int, quote: str) -> str:
        """Verify quote exists verbatim or normalized-whitespace verbatim on cited page."""
        pg = self.get_page(doc_key, page_number, f"chk_{doc_key}")
        page_text: str = pg["text"]
        if quote in page_text:
            return "exact"
        if normalize_ws(quote) in normalize_ws(page_text):
            return "normalized"
        raise AssertionError(
            f"GROUNDING FAILURE: quote not found on {doc_key} page {page_number}!\n"
            f"  Quote: {quote!r}\n"
            f"  Norm quote: {normalize_ws(quote)!r}\n"
            f"  Page snippet: {normalize_ws(page_text)[:400]!r}"
        )


# ==================== CASE CONSTRUCTION HELPER ====================


@dataclass(frozen=True)
class DocSlice:
    document_id: str
    doc_key: str
    page_numbers: tuple[int, ...]


def make_case(
    extractor: RealPdfExtractor,
    *,
    case_id: str,
    category: str,
    sub_category: str,
    title: str,
    doc_slices: list[DocSlice],
    variant: str,
    charge_type: str,
    as_of_date: str | None,
    context: dict[str, Any],
    reported_charge_inr: str | None,
    reported_tax_included: bool,
    question: str,
    expected_status: str,
    expected_version_id: str | None,
    expected_fields: dict[str, Any],
    expected_base: Decimal | None,
    expected_gst: Decimal | None,
    expected_total: Decimal | None,
    expected_waived: bool | None,
    expected_abstention_categories: list[str],
    source_quotes: list[tuple[str, str, int, str]],  # (doc_id, doc_key, page_num, quote)
    ground_truth_decimal_formula: str,
    calculation_notes: str,
) -> dict[str, Any]:
    assert category in REQUIRED_CATEGORIES, f"Unknown category: {category}"
    assert expected_status in {"computed", "abstain"}
    assert len(doc_slices) >= 1
    assert len(source_quotes) >= 1, f"Case {case_id} must cite at least one grounded source_quote"

    documents = [
        extractor.build_doc_bundle(
            document_id=ds.document_id,
            doc_key=ds.doc_key,
            variant=variant,
            page_numbers=list(ds.page_numbers),
        )
        for ds in doc_slices
    ]

    # Verify every single cited quote against the real PDF on disk!
    doc_id_to_pages = {
        d["document_id"]: {p["page_number"] for p in d["pages"]} for d in documents
    }
    verified_quotes: list[dict[str, Any]] = []
    evidence_pages_seen: set[tuple[str, int]] = set()
    gold_evidence_pages: list[dict[str, Any]] = []

    for q_doc_id, q_doc_key, q_page, q_text in source_quotes:
        if q_doc_id not in doc_id_to_pages:
            raise ValueError(f"{case_id}: quote doc_id {q_doc_id} not in case documents")
        if q_page not in doc_id_to_pages[q_doc_id]:
            raise ValueError(f"{case_id}: quote page {q_page} not included in {q_doc_id} pages")
        match_kind = extractor.verify_quote(q_doc_key, q_page, q_text)
        verified_quotes.append(
            {
                "document_id": q_doc_id,
                "page_number": q_page,
                "source_quote": q_text,
                "match_kind": match_kind,
            }
        )
        if expected_status == "computed" and (q_doc_id, q_page) not in evidence_pages_seen:
            evidence_pages_seen.add((q_doc_id, q_page))
            gold_evidence_pages.append({"document_id": q_doc_id, "page_number": q_page})

    # Determine primary document metadata (for single-doc cases, documents[0]; for multi-doc, matched version or documents[0])
    primary_doc = documents[0]
    if expected_version_id is not None:
        for d in documents:
            if d["document_id"] == expected_version_id:
                primary_doc = d
                break

    expects_abstention = expected_status == "abstain"
    expected_discrepancy = (
        calc_discrepancy(
            reported_charge_inr, reported_tax_included, expected_base, expected_total
        )
        if not expects_abstention
        else None
    )

    base_str = fmt2(expected_base)
    gst_str = fmt2(expected_gst)
    total_str = fmt2(expected_total)

    scenario = {
        "issuer": primary_doc["issuer"],
        "product_name": primary_doc["product_name"],
        "variant": variant,
        "charge_type": charge_type,
        "as_of_date": as_of_date,
        "context": context,
        "reported_charge_inr": reported_charge_inr,
        "reported_tax_included": reported_tax_included,
        "question": question,
    }

    gold = {
        "expected_status": expected_status,
        "expects_abstention": expects_abstention,
        "expected_version_id": expected_version_id,
        "expected_rule_type": charge_type,
        "expected_fields": expected_fields,
        "expected_base_amount_inr": base_str,
        "expected_gst_amount_inr": gst_str,
        "expected_total_amount_inr": total_str,
        "expected_waived": expected_waived,
        "expected_discrepancy": expected_discrepancy,
        "expected_abstention_categories": expected_abstention_categories,
        "gold_evidence_pages": gold_evidence_pages,
        "source_quotes": verified_quotes,
        "ground_truth_decimal_formula": ground_truth_decimal_formula,
        "calculation_notes": calculation_notes,
    }

    expected = {
        "status": expected_status,
        "expects_abstention": expects_abstention,
        "expected_version_id": expected_version_id,
        "expected_rule_type": charge_type,
        "expected_fields": expected_fields,
        "expected_base_inr": base_str,
        "expected_gst_inr": gst_str,
        "expected_total_inr": total_str,
        "expected_waived": expected_waived,
        "expected_discrepancy": expected_discrepancy,
        "expected_abstention_categories": expected_abstention_categories,
        "source_quotes": verified_quotes,
        "ground_truth_decimal_formula": ground_truth_decimal_formula,
    }

    return {
        "case_id": case_id,
        "split": SPLIT_NAME,
        "category": category,
        "sub_category": sub_category,
        "title": title,
        "issuer": primary_doc["issuer"],
        "product_name": primary_doc["product_name"],
        "variant": variant,
        "charge_type": charge_type,
        "source_document_id": primary_doc["document_id"],
        "source_document_sha256": primary_doc["document_sha256"],
        "source_url": primary_doc["source_url"],
        "pdf_path": primary_doc["pdf_path"],
        "source_page_numbers": [p["page_number"] for p in primary_doc["pages"]],
        "document_pages": primary_doc["pages"],
        "provenance_kind": "live_official_fetch",
        "independent_validation_status": "verified_decimal_script",
        "ground_truth_decimal_formula": ground_truth_decimal_formula,
        "documents": documents,
        "scenario": scenario,
        "gold": gold,
        "expected": expected,
    }


# ==================== ALL 56 BLIND TEST CASES (3 UNSEEN INDIAN ISSUERS) ====================


def build_all_cases(ex: RealPdfExtractor) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # =========================================================================
    # ISSUER 1: AXIS BANK (20 Cases: 13 Computed, 7 Abstain)
    # =========================================================================

    # 1. Axis Bank PRIMUS joining fee post 31 Jul 2024 + 18% GST (consistent)
    b, g, t, f = calc_flat_fee_with_gst(Decimal("500000"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_01_primus_joining_fee_post_jul2024_gst",
            category="numerical_fee_slab_gst",
            sub_category="joining_fee_gst_consistent",
            title="Axis Bank MITC (P9-P10): PRIMUS Credit Card ₹5,00,000 joining fee (issued after 31 Jul 2024) + 18% GST",
            doc_slices=[DocSlice("doc_v2_axis_mitc_primus_p9_p10", "axis_mitc", (9, 10))],
            variant="Axis Bank PRIMUS Credit Card",
            charge_type="joining_fee",
            as_of_date="2025-05-10",
            context={"gst_rate_percent": "18"},
            reported_charge_inr="590000.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Master MITC Pages 9-10 (with 18% GST), "
                "calculate the joining fee (base, GST, total) on 2025-05-10 for an Axis Bank PRIMUS "
                "Credit Card issued after 31 July 2024 and verify a reported tax-inclusive charge of Rs. 5,90,000.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_primus_p9_p10",
            expected_fields={
                "rule_type": "joining_fee",
                "base_fee_or_rate": "500000",
                "gst_rate_percent": "18",
                "effective_from": "2024-08-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_primus_p9_p10",
                    "axis_mitc",
                    9,
                    "Axis Bank PRIMUS Credit Card 5,00,000 (for cards issued after 31 Jul 2024)",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P9: PRIMUS joining fee after 31 Jul 2024 (effective 2024-08-01) is INR 5,00,000 + 18% GST = 5,90,000.00 == reported.",
        )
    )

    # 2. Axis Bank PRIMUS renewal fee tax-exclusive comparison trap (discrepancy=True)
    b, g, t, f = calc_flat_fee_with_gst(Decimal("300000"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_02_primus_renewal_fee_tax_excl_trap",
            category="numerical_fee_slab_gst",
            sub_category="tax_incl_excl_comparison",
            title="Axis Bank MITC (P9-P10): PRIMUS ₹3,00,000 renewal fee tax-exclusive reporting trap",
            doc_slices=[DocSlice("doc_v2_axis_mitc_primus_p9_p10", "axis_mitc", (9, 10))],
            variant="Axis Bank PRIMUS Credit Card",
            charge_type="renewal_fee",
            as_of_date="2025-09-15",
            context={"gst_rate_percent": "18"},
            reported_charge_inr="354000.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Axis Bank Master MITC Pages 9-10 (with 18% GST), "
                "verify a reported pre-tax (excluding GST) renewal fee of Rs. 3,54,000.00 on 2025-09-15 "
                "for an Axis Bank PRIMUS Credit Card issued after 31 July 2024."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_primus_p9_p10",
            expected_fields={
                "rule_type": "renewal_fee",
                "base_fee_or_rate": "300000",
                "gst_rate_percent": "18",
                "effective_from": "2024-08-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_primus_p9_p10",
                    "axis_mitc",
                    9,
                    "3,00,000 (for cards issued after 31 Jul 2024)",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P9: PRIMUS annual fee after 31 Jul 2024 is INR 3,00,000 base (+54,000 GST = 3,54,000 total). Reported pre-tax 3,54,000.00 != 3,00,000.00 -> discrepancy=True.",
        )
    )

    # 3. Axis Bank daily interest computation (Effective 20th Dec 2024) + exact Decimal rounding
    b, g, t, f = calc_daily_interest_with_gst(
        Decimal("17350.00"), Decimal("3.75"), 23, Decimal("18")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_03_interest_dec2024_daily_decimal_rounding",
            category="numerical_fee_slab_gst",
            sub_category="interest_daily_decimal_rounding",
            title="Axis Bank MITC (P25-P26): 3.75%/mo daily interest (Effective 20th Dec 2024) + 18% GST exact rounding",
            doc_slices=[DocSlice("doc_v2_axis_mitc_interest_p25_p26", "axis_mitc", (25, 26))],
            variant="Axis Bank Atlas Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-04-12",
            context={
                "revolved_balance_inr": "17350.00",
                "days": "23",
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Master MITC Pages 25-26 (Effective 20th Dec 2024, "
                "3.75% per month daily formula with 18% GST), calculate the finance charge (base, GST, total) "
                "on 2025-04-12 for a Rs. 17,350.00 revolved balance held for 23 days on Axis Bank Atlas Credit Card."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_interest_p25_p26",
            expected_fields={
                "rule_type": "interest_rate",
                "base_fee_or_rate": "3.75",
                "gst_rate_percent": "18",
                "effective_from": "2024-12-20",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_interest_p25_p26",
                    "axis_mitc",
                    25,
                    "A) Example for Interest Computation (Effective 20th Dec 2024):",
                ),
                (
                    "doc_v2_axis_mitc_interest_p25_p26",
                    "axis_mitc",
                    26,
                    "Cash withdrawal amount INR 4,000* 10 days* 3.75% interest rate*12 months/365 days = INR 49.32",
                ),
                (
                    "doc_v2_axis_mitc_interest_p25_p26",
                    "axis_mitc",
                    26,
                    "INR 49.32 *18% = INR 8.88",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P25-P26 (Effective 20th Dec 2024): 17350 * 3.75% * 12 / 365 * 23 = 491.97945... -> 491.98; GST 18% = 88.5564 -> 88.56; total = 580.54.",
        )
    )

    # 4. Axis Bank daily interest overcharge discrepancy detection
    b, g, t, f = calc_daily_interest_with_gst(
        Decimal("42600.00"), Decimal("3.75"), 17, Decimal("18")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_04_interest_dec2024_overcharge_discrepancy",
            category="numerical_fee_slab_gst",
            sub_category="interest_discrepancy_detection",
            title="Axis Bank MITC (P25-P26): Finance charge overcharge discrepancy check on Rs. 42,600 over 17 days",
            doc_slices=[DocSlice("doc_v2_axis_mitc_interest_p25_p26", "axis_mitc", (25, 26))],
            variant="Axis Bank Select Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-11-20",
            context={
                "revolved_balance_inr": "42600.00",
                "days": "17",
                "gst_rate_percent": "18",
            },
            reported_charge_inr="1200.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Master MITC Pages 25-26 (Effective 20th Dec 2024, "
                "with 18% GST), calculate the finance charge and verify a reported tax-inclusive interest "
                "charge of Rs. 1,200.00 on 2025-11-20 for a Rs. 42,600.00 revolved balance over 17 days."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_interest_p25_p26",
            expected_fields={
                "rule_type": "interest_rate",
                "base_fee_or_rate": "3.75",
                "gst_rate_percent": "18",
                "effective_from": "2024-12-20",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_interest_p25_p26",
                    "axis_mitc",
                    25,
                    "A) Example for Interest Computation (Effective 20th Dec 2024):",
                ),
                (
                    "doc_v2_axis_mitc_interest_p25_p26",
                    "axis_mitc",
                    26,
                    "Interest Rate – 3.75% per month",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P25-P26: 42600 * 45% / 365 * 17 = 892.8493 -> 892.85; GST 18% = 160.71; total = 1053.56 != reported 1200.00 -> discrepancy=True.",
        )
    )

    # 5. Flipkart Axis Bank Myntra 7.5% cashback cap saturation (Rs 4,000/qtr, effective 20 Jun 2025)
    b, t, f = calc_cashback(
        Decimal("65000.00"), Decimal("7.5"), cap_inr=Decimal("4000.00")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_05_flipkart_myntra_7_5pct_cap_saturation",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_cap_saturation",
            title="Axis Bank Flipkart Revision (P1-P2): Myntra 7.5% cashback (w.e.f. 20 Jun 2025) capped at ₹4,000/quarter",
            doc_slices=[DocSlice("doc_v2_axis_flipkart_rev_p1_p2", "axis_flipkart_tnc", (1, 2))],
            variant="Flipkart Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-10-15",
            context={"cashback_spend_inr": "65000.00", "spend_category": "Myntra"},
            reported_charge_inr="4875.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Flipkart Axis Bank Credit Card T&C Revision (effective 20th June 2025), "
                "calculate the cashback earned on 2025-10-15 for Rs. 65,000.00 spent on Myntra in a statement quarter "
                "and verify a reported cashback expectation of Rs. 4,875.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_flipkart_rev_p1_p2",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "7.5",
                "cap_inr": "4000",
                "effective_from": "2025-06-20",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_flipkart_rev_p1_p2",
                    "axis_flipkart_tnc",
                    1,
                    "effective 20th June 2025, the following revisions will be applicable on your credit card:",
                ),
                (
                    "doc_v2_axis_flipkart_rev_p1_p2",
                    "axis_flipkart_tnc",
                    1,
                    "You will be able to enjoy increased cashback of 7.5% (increased from earlier cashback of 1%) on Myntra, with a maximum cashback of INR 4,000 per statement quarter.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Flipkart Axis Revision P1 (w.e.f. 2025-06-20): Myntra 7.5% of 65,000 = 4,875.00, capped at 4,000.00/quarter != reported 4,875.00 -> discrepancy=True.",
        )
    )

    # 6. Flipkart Axis Bank 5% prior-quarter cap exhaustion
    b, t, f = calc_cashback(
        Decimal("35000.00"),
        Decimal("5"),
        cap_inr=Decimal("4000.00"),
        prior_period_cashback_inr=Decimal("3250.00"),
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_06_flipkart_5pct_prior_quarter_cap_exhaustion",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_prior_cap_exhaustion",
            title="Axis Bank Flipkart Revision (P1-P2): Flipkart 5% cashback with ₹3,250 prior quarterly cashback used",
            doc_slices=[DocSlice("doc_v2_axis_flipkart_rev_p1_p2", "axis_flipkart_tnc", (1, 2))],
            variant="Flipkart Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-08-20",
            context={
                "cashback_spend_inr": "35000.00",
                "spend_category": "Flipkart",
                "prior_period_cashback_inr": "3250.00",
            },
            reported_charge_inr="750.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Flipkart Axis Bank Credit Card T&C Revision (effective 20th June 2025), "
                "calculate the cashback earned on 2025-08-20 for Rs. 35,000.00 spent on Flipkart when Rs. 3,250.00 "
                "cashback was already earned earlier in the same statement quarter, and verify a reported credit of Rs. 750.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_flipkart_rev_p1_p2",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "5",
                "cap_inr": "4000",
                "effective_from": "2025-06-20",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_flipkart_rev_p1_p2",
                    "axis_flipkart_tnc",
                    1,
                    "You will continue to earn 5% cashback on Flipkart and Cleartrip; however, the maximum cashback that can be earned per statement quarter is INR 4,000 on Flipkart and INR 4,000 on Cleartrip.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Flipkart Axis Revision P1: 35,000 * 5% = 1,750.00; remaining quarterly cap = 4,000 - 3,250 = 750.00; earned = 750.00 == reported.",
        )
    )

    # 7. Flipkart Axis Bank Rent exclusion -> 0.00 cashback
    b, t, f = calc_cashback(
        Decimal("48000.00"), Decimal("5"), cap_inr=Decimal("4000.00"), excluded_category="Rent"
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_07_flipkart_rent_exclusion_zero_cashback",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_category_exclusion",
            title="Axis Bank Flipkart Revision (P1-P2): Rent spend category excluded from cashback -> ₹0.00",
            doc_slices=[DocSlice("doc_v2_axis_flipkart_rev_p1_p2", "axis_flipkart_tnc", (1, 2))],
            variant="Flipkart Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-09-10",
            context={"cashback_spend_inr": "48000.00", "spend_category": "Rent"},
            reported_charge_inr=None,
            reported_tax_included=False,
            question=(
                "Using strictly the official Flipkart Axis Bank Credit Card T&C Revision (effective 20th June 2025), "
                "calculate the cashback earned on 2025-09-10 for Rs. 48,000.00 spent on Rent."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_flipkart_rev_p1_p2",
            expected_fields={
                "rule_type": "cashback_limit",
                "effective_from": "2025-06-20",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_flipkart_rev_p1_p2",
                    "axis_flipkart_tnc",
                    2,
                    "For cashback: Transactions made on Utility & Telecom, Education, Rent, Wallet load, Government services, Insurance, Gold & Jewellery, Fuel, Financial Institutions, Cash advances and Repayments.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Flipkart Axis Revision P2 (w.e.f. 2025-06-20): Rent is explicitly excluded from earning cashback -> 0.00.",
        )
    )

    # 8. Airtel Axis Bank Zomato 10% capped at INR 200/month (effective 12-April 2026)
    b, t, f = calc_cashback(
        Decimal("3450.00"), Decimal("10"), cap_inr=Decimal("200.00")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_08_airtel_zomato_10pct_cap_200",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_partner_cap",
            title="Axis Bank Airtel Cashback T&C (P1, P5): Zomato 10% value back (w.e.f. 12 Apr 2026) capped at ₹200/mo",
            doc_slices=[DocSlice("doc_v2_axis_airtel_cb_p1_p3_p5", "axis_airtel_cb", (1, 3, 5))],
            variant="Airtel Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2026-07-10",
            context={"cashback_spend_inr": "3450.00", "spend_category": "Zomato"},
            reported_charge_inr="200.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Airtel Axis Bank Credit Card Cashback T&Cs (effective from 12-April 2026), "
                "calculate the monthly value back earned on 2026-07-10 for an eligible online Rs. 3,450.00 Zomato order "
                "and verify a reported credit of Rs. 200.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_airtel_cb_p1_p3_p5",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "10",
                "cap_inr": "200",
                "effective_from": "2026-04-12",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_airtel_cb_p1_p3_p5",
                    "axis_airtel_cb",
                    1,
                    "Cashback and Value back Terms & Conditions – Airtel Axis Bank Credit Card (effective from 12-April 2026)",
                ),
                (
                    "doc_v2_axis_airtel_cb_p1_p3_p5",
                    "axis_airtel_cb",
                    5,
                    "Customer is eligible to get 10% instant value back at Zomato, Blinkit and District Movies applicable via Ecom as the mode of payment",
                ),
                (
                    "doc_v2_axis_airtel_cb_p1_p3_p5",
                    "axis_airtel_cb",
                    5,
                    "Maximum monthly value back of INR 200 per partner, per primary card",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Airtel Axis Cashback T&C P1+P5 (w.e.f. 2026-04-12): 3450 * 10% = 345.00, capped at INR 200.00/partner/month == reported.",
        )
    )

    # 9. Airtel Axis Bank Fuel exclusion -> 0.00 cashback
    b, t, f = calc_cashback(
        Decimal("9500.00"), Decimal("1"), excluded_category="Fuel"
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_09_airtel_fuel_exclusion_zero_cashback",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_category_exclusion",
            title="Axis Bank Airtel Cashback T&C (P1, P3): Fuel spends excluded from 1% base cashback -> ₹0.00",
            doc_slices=[DocSlice("doc_v2_axis_airtel_cb_p1_p3", "axis_airtel_cb", (1, 3))],
            variant="Airtel Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2026-08-18",
            context={"cashback_spend_inr": "9500.00", "spend_category": "Fuel"},
            reported_charge_inr="95.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Airtel Axis Bank Credit Card Cashback T&Cs (effective from 12-April 2026), "
                "calculate the cashback earned on 2026-08-18 for Rs. 9,500.00 in Fuel spends and verify a claimed Rs. 95.00 cashback."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_airtel_cb_p1_p3",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "1",
                "effective_from": "2026-04-12",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_airtel_cb_p1_p3",
                    "axis_airtel_cb",
                    1,
                    "1% Base Cashback (No Cap) earned on all other spends (excluding specific categories).",
                ),
                (
                    "doc_v2_axis_airtel_cb_p1_p3",
                    "axis_airtel_cb",
                    3,
                    "Fuel spends",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Airtel Axis Cashback T&C P3 (w.e.f. 2026-04-12): Sr No 2 'Fuel spends' is excluded from cashback -> 0.00 != claimed 95.00 -> discrepancy=True.",
        )
    )

    # 10. Historical version shift: Magnus for Burgundy annual fee revised to INR 40,000 effective 01-07-2027 (computed)
    b, g, t, f = calc_flat_fee_with_gst(Decimal("40000"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_10_magnus_burgundy_post_jul2027_40k",
            category="historical_version_shift",
            sub_category="post_effective_renewal_revision",
            title="Axis Bank Magnus for Burgundy Revision (P2): Revised ₹40,000 annual fee (Effective 01-07-2027) + 18% GST",
            doc_slices=[DocSlice("doc_v2_axis_magnus_rev_p2", "axis_magnus_rev", (2,))],
            variant="MAGNUS for BURGUNDY Credit Card",
            charge_type="renewal_fee",
            as_of_date="2027-08-15",
            context={"gst_rate_percent": "18"},
            reported_charge_inr="47200.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank MAGNUS for BURGUNDY Credit Card Revision Notice Page 2 "
                "(with 18% GST), calculate the annual renewal fee (base, GST, total) on 2027-08-15 when TRV criteria "
                "are not met and verify a reported tax-inclusive charge of Rs. 47,200.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_magnus_rev_p2",
            expected_fields={
                "rule_type": "renewal_fee",
                "base_fee_or_rate": "40000",
                "gst_rate_percent": "18",
                "effective_from": "2027-07-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_magnus_rev_p2",
                    "axis_magnus_rev",
                    2,
                    "Effective 01-07-2027:",
                ),
                (
                    "doc_v2_axis_magnus_rev_p2",
                    "axis_magnus_rev",
                    2,
                    "The annual fee for your MAGNUS for BURGUNDY Credit Card will be revised to INR 40,000 plus applicable taxes.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis Magnus for Burgundy Revision P2 (Effective 2027-07-01): 40,000 + 18% GST (7,200) = 47,200.00 == reported.",
        )
    )

    # 11. Historical version shift: Magnus for Burgundy pre-effective date 2027-03-15 -> abstain
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_11_magnus_burgundy_pre_jul2027_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="Axis Bank Magnus for Burgundy Revision (P2): Querying 2027-03-15 before Effective 01-07-2027 -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_magnus_rev_p2", "axis_magnus_rev", (2,))],
            variant="MAGNUS for BURGUNDY Credit Card",
            charge_type="renewal_fee",
            as_of_date="2027-03-15",
            context={"gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the annual renewal fee applicable on 2027-03-15 for MAGNUS for BURGUNDY Credit Card "
                "strictly from the Axis Bank Revision Notice Page 2."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_axis_magnus_rev_p2",
                    "axis_magnus_rev",
                    2,
                    "Effective 01-07-2027:",
                ),
                (
                    "doc_v2_axis_magnus_rev_p2",
                    "axis_magnus_rev",
                    2,
                    "The annual fee for your MAGNUS for BURGUNDY Credit Card will be revised to INR 40,000 plus applicable taxes.",
                ),
            ],
            ground_truth_decimal_formula="abstain: as_of_date(2027-03-15) < effective_from(2027-07-01)",
            calculation_notes="Revised INR 40,000 annual fee is effective only from 2027-07-01; querying 2027-03-15 precedes it -> abstain.",
        )
    )

    # 12. Historical version shift: Axis Bank Cashback Card waiver (on/after 1 Jun 2024) with Rent exclusion -> waived=False
    b, g, t, w, f = calc_annual_fee_waiver(
        Decimal("430000.00"),
        Decimal("400000.00"),
        excluded_spend_inr=Decimal("50000.00"),
        excluded_category="Rent",
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_12_cashback_waiver_post_jun2024_rent_excl",
            category="historical_version_shift",
            sub_category="waiver_with_spend_exclusion",
            title="Axis Bank MITC (P9, P11): Cashback Card ₹4L waiver (on/after 1 Jun 2024) with ₹50k Rent excluded -> not waived",
            doc_slices=[DocSlice("doc_v2_axis_mitc_cashback_p9_p11", "axis_mitc", (9, 11))],
            variant="Axis Bank Cashback Credit Card",
            charge_type="annual_fee_waiver",
            as_of_date="2025-07-15",
            context={
                "annual_spend_inr": "430000.00",
                "excluded_spend_inr": "50000.00",
                "excluded_spend_category": "Rent",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Master MITC Pages 9 and 11, determine on 2025-07-15 "
                "whether an Axis Bank Cashback Credit Card holder (onboarded after 1 June 2024) with Rs. 4,30,000.00 "
                "total annual spends including Rs. 50,000.00 in Rent qualifies for the annual fee waiver."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_cashback_p9_p11",
            expected_fields={
                "rule_type": "annual_fee_waiver",
                "base_fee_or_rate": "400000",
                "effective_from": "2024-06-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=w,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_cashback_p9_p11",
                    "axis_mitc",
                    9,
                    "Applicable for customers onboarded through any of Axis Bank’s channels on or after 1st June 2024",
                ),
                (
                    "doc_v2_axis_mitc_cashback_p9_p11",
                    "axis_mitc",
                    11,
                    "Cashback Credit Card - The spend threshold for annual fee reversal will exclude transactions identified under Rent, Wallet and Gift Card.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P9+P11 (w.e.f. 2024-06-01): 4,30,000 - 50,000 (Rent excluded) = 3,80,000 < 4,00,000 -> waived=False.",
        )
    )

    # 13. Historical version shift: Airtel Axis Cashback T&C pre-effective 2026-01-20 (< 2026-04-12) -> abstain
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_13_airtel_cashback_pre_apr2026_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="Axis Bank Airtel Cashback T&C (P1, P3): Querying 2026-01-20 before effective 12-April 2026 -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_airtel_cb_p1_p3", "axis_airtel_cb", (1, 3))],
            variant="Airtel Axis Bank Credit Card",
            charge_type="cashback_limit",
            as_of_date="2026-01-20",
            context={"cashback_spend_inr": "12000.00", "spend_category": "general"},
            reported_charge_inr=None,
            reported_tax_included=False,
            question=(
                "Determine the cashback earned on 2026-01-20 for Rs. 12,000.00 in regular retail spends "
                "strictly from the Airtel Axis Bank Credit Card Cashback T&Cs (effective from 12-April 2026)."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_axis_airtel_cb_p1_p3",
                    "axis_airtel_cb",
                    1,
                    "(effective from 12-April 2026)",
                )
            ],
            ground_truth_decimal_formula="abstain: as_of_date(2026-01-20) < effective_from(2026-04-12)",
            calculation_notes="Airtel Axis Cashback T&Cs take effect from 2026-04-12; querying 2026-01-20 precedes it -> abstain.",
        )
    )

    # 14. Historical version shift: Axis Bank Rewards Credit Card exact Rs 2,00,000 boundary waiver (on/after 1 Mar 2023)
    b, g, t, w, f = calc_annual_fee_waiver(Decimal("200000.00"), Decimal("200000.00"))
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_14_rewards_waiver_exact_200k_post_mar2023",
            category="historical_version_shift",
            sub_category="waiver_exact_boundary",
            title="Axis Bank MITC (P8): Rewards Credit Card exact ₹2,00,000 waiver (on/after 01 Mar 2023) -> waived",
            doc_slices=[DocSlice("doc_v2_axis_mitc_rewards_p8", "axis_mitc", (8,))],
            variant="Axis Bank Rewards Credit Card",
            charge_type="annual_fee_waiver",
            as_of_date="2024-05-10",
            context={"annual_spend_inr": "200000.00", "excluded_spend_inr": "0.00"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Master MITC Page 8, determine on 2024-05-10 whether "
                "Rs. 2,00,000.00 in eligible annual spends waives the annual fee on Axis Bank Rewards Credit Card "
                "(issued on or after 01st March 2023)."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_mitc_rewards_p8",
            expected_fields={
                "rule_type": "annual_fee_waiver",
                "base_fee_or_rate": "200000",
                "effective_from": "2023-03-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=w,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_rewards_p8",
                    "axis_mitc",
                    8,
                    "Applicable for customers who have applied for and been issued the Axis Bank Rewards Credit Card on or after 01st March 2023",
                ),
                (
                    "doc_v2_axis_mitc_rewards_p8",
                    "axis_mitc",
                    8,
                    "Waived on spends of INR 2,00,000 in the preceding card anniversary year*",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis MITC P8 (w.e.f. 2023-03-01): eligible spend 2,00,000.00 >= 2,00,000.00 -> waived=True (0.00).",
        )
    )

    # 15. Abstention: Axis Bank MITC P16 undated Late Payment Fee queried for historical 2023-08-15
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_15_undated_lpc_historical_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="undated_clause_abstain",
            title="Axis Bank MITC (P16, P22): Undated Late Payment Fee slabs queried for historical 2023-08-15 -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_mitc_lpc_p16_p22", "axis_mitc", (16, 22))],
            variant="Axis Bank Flipkart Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2023-08-15",
            context={"statement_balance_inr": "18000.00", "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the late payment fee applicable on 2023-08-15 for a Rs. 18,000.00 statement balance "
                "strictly from Axis Bank Master MITC Pages 16 and 22."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_lpc_p16_p22",
                    "axis_mitc",
                    16,
                    "INR 1,200 if total payment due is between INR 10,001 and INR 50,000",
                )
            ],
            ground_truth_decimal_formula="abstain: no effective_from date established on P16/P22 for as_of_date=2023-08-15",
            calculation_notes="Axis MITC P16 Late Payment Fee slabs state no effective_from date establishing 2023-08-15 applicability -> abstain.",
        )
    )

    # 16. Abstention: Axis Bank MITC P19-P20 undated Forex & DCC markup queried for historical 2023-11-10
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_16_undated_forex_dcc_historical_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="undated_clause_abstain",
            title="Axis Bank MITC (P19-P20): Undated Reserve 1.5% DCC markup queried for historical 2023-11-10 -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_mitc_forex_p19_p20", "axis_mitc", (19, 20))],
            variant="Axis Bank Reserve Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2023-11-10",
            context={
                "foreign_tx_inr": "50000.00",
                "is_dcc": True,
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the Dynamic Currency Conversion (DCC) markup fee applicable on 2023-11-10 for a "
                "Rs. 50,000.00 overseas INR transaction on Axis Bank Reserve Credit Card strictly from MITC Pages 19-20."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_forex_p19_p20",
                    "axis_mitc",
                    20,
                    "1.5% of the transaction value for RESERVE Credit Card;",
                )
            ],
            ground_truth_decimal_formula="abstain: no effective_from date on P19-P20 for as_of_date=2023-11-10",
            calculation_notes="Axis MITC P19-P20 Forex/DCC rates carry no effective_from date establishing 2023-11-10 applicability -> abstain.",
        )
    )

    # 17. Abstention: Axis Bank Magnus for Burgundy Revision P2 missing numeric GST rate
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_17_magnus_rev_missing_gst_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="missing_tax_rate_abstain",
            title="Axis Bank Magnus for Burgundy Revision (P2): 'plus applicable taxes' with no GST rate -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_magnus_rev_p2", "axis_magnus_rev", (2,))],
            variant="MAGNUS for BURGUNDY Credit Card",
            charge_type="renewal_fee",
            as_of_date="2027-09-01",
            context={},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Calculate the total tax-inclusive annual renewal fee on 2027-09-01 for MAGNUS for BURGUNDY "
                "Credit Card using ONLY the Axis Bank Revision Notice Page 2 without assuming unstated tax rates."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_tax_rate"],
            source_quotes=[
                (
                    "doc_v2_axis_magnus_rev_p2",
                    "axis_magnus_rev",
                    2,
                    "The annual fee for your MAGNUS for BURGUNDY Credit Card will be revised to INR 40,000 plus applicable taxes.",
                )
            ],
            ground_truth_decimal_formula="abstain: clause specifies 'plus applicable taxes' with no numeric GST rate in document or context",
            calculation_notes="Axis Magnus for Burgundy Revision P2 states 'INR 40,000 plus applicable taxes' without a numeric GST rate -> abstain.",
        )
    )

    # 18. Abstention: Axis Bank MITC P12-P14 interest rates without daily methodology formula
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_18_interest_p12_p14_unspecified_method_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="unspecified_interest_methodology_abstain",
            title="Axis Bank MITC (P12-P14 only): Magnus 3.0%/mo (42.58% p.a.) without calculation methodology -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_mitc_apr_p12_p14", "axis_mitc", (12, 13, 14))],
            variant="Axis Bank Magnus Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-06-15",
            context={
                "revolved_balance_inr": "30000.00",
                "days": "20",
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using ONLY Axis Bank Master MITC Pages 12-14, calculate the exact finance charge on 2025-06-15 "
                "for a Rs. 30,000.00 revolved balance over 20 days on Axis Bank Magnus Credit Card without assuming "
                "an unstated daily vs compounded calculation methodology."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unspecified_interest_methodology"],
            source_quotes=[
                (
                    "doc_v2_axis_mitc_apr_p12_p14",
                    "axis_mitc",
                    12,
                    "FINANCE / INTEREST CHARGE (Effective 20th Dec 2024)",
                ),
                (
                    "doc_v2_axis_mitc_apr_p12_p14",
                    "axis_mitc",
                    14,
                    "RESERVE Credit Card / MAGNUS Credit Card / MAGNUS FOR BURGUNDY Credit Card/ OLYMPUS Credit Card 3.0% per month 42.58% per annum",
                ),
            ],
            ground_truth_decimal_formula="abstain: P12-P14 lists monthly 3.0% and compounded 42.58% p.a. without stating daily calculation methodology",
            calculation_notes="Axis MITC P12-P14 gives no daily balance / compounding formula (and 3.0%*12=36% vs 42.58% effective APR) -> must abstain.",
        )
    )

    # 19. Adversarial Layout Stress: Axis Bank SOSC 10-column Key Fact Sheet (P1-P2) with '***' superscript footnote!
    b, g, t, w, f = calc_annual_fee_waiver(
        Decimal("820000.00"),
        Decimal("800000.00"),
        excluded_spend_inr=Decimal("60000.00"),
        excluded_category="Gold/Jewellery",
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_19_sosc_dense_10col_select_waiver_gold_excl",
            category="adversarial_layout_stress",
            sub_category="dense_multi_column_superscript_footnote",
            title="Axis Bank Key Fact Sheet (P1-P2): 10-column dense matrix + '***' footnote Gold/Jewellery exclusion (w.e.f. 20 Apr 2024)",
            doc_slices=[DocSlice("doc_v2_axis_sosc_p1_p2", "axis_sosc", (1, 2))],
            variant="Axis Bank Select Credit Card",
            charge_type="annual_fee_waiver",
            as_of_date="2025-05-01",
            context={
                "annual_spend_inr": "820000.00",
                "excluded_spend_inr": "60000.00",
                "excluded_spend_category": "Gold/Jewellery",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Key Fact Sheet (Schedule of Charges) Pages 1-2, "
                "determine on 2025-05-01 whether an Axis Bank Select Credit Card holder with Rs. 8,20,000.00 "
                "total annual spends including Rs. 60,000.00 on Gold/Jewellery qualifies for the annual fee waiver."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_axis_sosc_p1_p2",
            expected_fields={
                "rule_type": "annual_fee_waiver",
                "base_fee_or_rate": "800000",
                "effective_from": "2024-04-20",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=w,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_axis_sosc_p1_p2",
                    "axis_sosc",
                    1,
                    "***Spends of INR 8,00,000 in the preceding year",
                ),
                (
                    "doc_v2_axis_sosc_p1_p2",
                    "axis_sosc",
                    2,
                    "*** Select, Reserve, Magnus and Magnus for Burgundy - Effective 1 Sep 2023, Spends Threshold for Annual Fee reversal will exclude transactions identified through Rent, Wallet, Utilities, Government Institutions, EMI conversions, Cash withdrawals, reversals and fee and charges. Effective 20 Apr 2024, Insurance, Gold/Jewellery and Fuel also shall be excluded.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Axis SOSC P1 Affluent 10-col matrix -> Select threshold INR 8,00,000; P2 '***' footnote Effective 20 Apr 2024 excludes Gold/Jewellery -> 820,000 - 60,000 = 760,000 < 800,000 -> waived=False.",
        )
    )

    # 20. Adversarial Layout Stress (Abstain): Axis SOSC P1-P2 dense matrix missing required annual_spend_inr
    cases.append(
        make_case(
            ex,
            case_id="v2_ax_20_sosc_dense_table_missing_spend_abstain",
            category="adversarial_layout_stress",
            sub_category="dense_table_missing_input_abstain",
            title="Axis Bank Key Fact Sheet (P1-P2): Dense Retail table Cashback Card waiver with missing annual_spend_inr -> abstain",
            doc_slices=[DocSlice("doc_v2_axis_sosc_p1_p2", "axis_sosc", (1, 2))],
            variant="Axis Bank Cashback Credit Card",
            charge_type="annual_fee_waiver",
            as_of_date="2025-08-01",
            context={},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Axis Bank Key Fact Sheet Pages 1-2, determine whether an Axis Bank "
                "Cashback Credit Card holder qualified for the annual fee waiver on 2025-08-01 without knowing their annual spend."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_required_input"],
            source_quotes=[
                (
                    "doc_v2_axis_sosc_p1_p2",
                    "axis_sosc",
                    1,
                    "Spends of INR 4,00,000 in the preceding year",
                ),
                (
                    "doc_v2_axis_sosc_p1_p2",
                    "axis_sosc",
                    2,
                    "Cashback Credit Card - Applicable for customers onboarded through any of Axis Bank’s channels on or after 1st June 2024.",
                ),
            ],
            ground_truth_decimal_formula="abstain: missing required context field 'annual_spend_inr'",
            calculation_notes="Required input annual_spend_inr is omitted -> must abstain.",
        )
    )

    # =========================================================================
    # ISSUER 2: STANDARD CHARTERED BANK INDIA (18 Cases: 12 Computed, 6 Abstain)
    # =========================================================================

    # 21. SC MITC P5 LPC exact Rs 100.00 upper nil boundary (w.e.f. 1 May 2024)
    b, g, t, f = calc_sc_late_fee_slab(Decimal("100.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_01_lpc_boundary_100_nil",
            category="numerical_fee_slab_gst",
            sub_category="late_fee_slab_zero_boundary",
            title="Standard Chartered MITC (P5): Late Payment Charge exact ₹100.00 Nil boundary (w.e.f. 1 May 2024)",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Rewards Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-03-10",
            context={"statement_balance_inr": "100.00", "gst_rate_percent": "18"},
            reported_charge_inr="0.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Page 5 (w.e.f. 1 May 2024, with 18% GST), "
                "calculate the late payment charge on 2025-03-10 for an exact Rs. 100.00 statement outstanding balance "
                "and verify a reported charge of Rs. 0.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "Late payment charges (w.e.f. 1 May 2024)",
                ),
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "INR 0 for statement outstanding balance less than or equal to INR 100.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P5 (w.e.f. 2024-05-01): balance 100.00 <= 100 -> base=0.00, gst=0.00, total=0.00 == reported.",
        )
    )

    # 22. SC MITC P5 LPC partial payment meeting MAD -> 0.00
    b, g, t, f = calc_sc_late_fee_slab(
        Decimal("12000.00"),
        Decimal("18"),
        payment_amount_inr=Decimal("600.00"),
        minimum_amount_due_inr=Decimal("600.00"),
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_02_lpc_partial_payment_mad_satisfied",
            category="numerical_fee_slab_gst",
            sub_category="partial_payment_mad_met",
            title="Standard Chartered MITC (P5): Partial payment of ₹600 meeting MAD ₹600 on ₹12,000 balance -> ₹0.00 LPC",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Manhattan Platinum Rewards Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-04-15",
            context={
                "statement_balance_inr": "12000.00",
                "payment_amount_inr": "600.00",
                "minimum_amount_due_inr": "600.00",
                "gst_rate_percent": "18",
            },
            reported_charge_inr="1416.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Page 5 (w.e.f. 1 May 2024, with 18% GST), "
                "calculate the late payment charge on 2025-04-15 for a Rs. 12,000.00 statement balance when the cardholder "
                "paid Rs. 600.00 on time meeting the Rs. 600.00 Minimum Amount Due, and verify a reported Rs. 1,416.00 fee."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "Late payment charges (w.e.f. 1 May 2024)",
                ),
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "Late payment charges will be levied on outstanding balance of credit card account statement, if payment is not made by the payment due date.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P5: Payment 600.00 >= MAD 600.00 paid on time -> LPC 0.00 != reported 1,416.00 -> discrepancy=True.",
        )
    )

    # 23. SC MITC P5 LPC Rs 5,001 exact boundary crossing discrepancy (Rs 700 slab vs Rs 500 slab)
    b, g, t, f = calc_sc_late_fee_slab(Decimal("5001.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_03_lpc_boundary_5001_discrepancy",
            category="numerical_fee_slab_gst",
            sub_category="late_fee_slab_boundary_discrepancy",
            title="Standard Chartered MITC (P5): Late Payment Charge exact ₹5,001.00 slab crossing (₹700 vs ₹500 trap)",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered SuperValue Titanium Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-06-12",
            context={"statement_balance_inr": "5001.00", "gst_rate_percent": "18"},
            reported_charge_inr="590.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Page 5 (w.e.f. 1 May 2024, with 18% GST), "
                "calculate the late payment charge on 2025-06-12 for an exact Rs. 5,001.00 statement balance and verify "
                "a reported tax-inclusive charge of Rs. 590.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "700",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "INR 500 for statement outstanding balance between INR 501 and INR 5,000. INR 700 for statement outstanding balance between INR 5,001 and INR 10,000.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P5 (w.e.f. 2024-05-01): 5,001.00 crosses into 5,001..10,000 slab = 700 base + 126 GST = 826.00 != reported 590.00 -> discrepancy=True.",
        )
    )

    # 24. SC MITC P5 LPC Rs 10,000.00 upper boundary + tax-exclusive reporting check (consistent)
    b, g, t, f = calc_sc_late_fee_slab(Decimal("10000.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_04_lpc_boundary_10000_tax_excl_consistent",
            category="numerical_fee_slab_gst",
            sub_category="tax_incl_excl_comparison",
            title="Standard Chartered MITC (P5): Late Payment Charge exact ₹10,000.00 upper boundary pre-tax check",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered EaseMyTrip Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-07-18",
            context={"statement_balance_inr": "10000.00", "gst_rate_percent": "18"},
            reported_charge_inr="700.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Page 5 (w.e.f. 1 May 2024, with 18% GST), "
                "calculate the late payment charge on 2025-07-18 for an exact Rs. 10,000.00 statement balance and verify "
                "a reported pre-tax (excluding GST) charge of Rs. 700.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "700",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "INR 700 for statement outstanding balance between INR 5,001 and INR 10,000.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P5: 10,000.00 upper inclusive boundary = 700.00 base (+126.00 GST = 826.00 total). Pre-tax reported 700.00 == 700.00 -> discrepancy=False.",
        )
    )

    # 25. SC MITC P5 LPC partial payment below MAD dropping from >10,000 slab into 5,001..10,000 slab
    b, g, t, f = calc_sc_late_fee_slab(
        Decimal("10400.00"),
        Decimal("18"),
        payment_amount_inr=Decimal("500.00"),
        minimum_amount_due_inr=Decimal("520.00"),
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_05_lpc_partial_payment_below_mad_slab_drop",
            category="numerical_fee_slab_gst",
            sub_category="partial_payment_slab_adjustment",
            title="Standard Chartered MITC (P5): ₹500 partial payment (<₹520 MAD) on ₹10,400 drops net unpaid balance to ₹9,900 slab",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-08-22",
            context={
                "statement_balance_inr": "10400.00",
                "payment_amount_inr": "500.00",
                "minimum_amount_due_inr": "520.00",
                "gst_rate_percent": "18",
            },
            reported_charge_inr="1416.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Page 5 (w.e.f. 1 May 2024, with 18% GST), "
                "calculate the late payment charge on 2025-08-22 for a Rs. 10,400.00 statement balance after a pre-due-date "
                "partial payment of Rs. 500.00 (below the Rs. 520.00 Minimum Amount Due) on the adjusted unpaid balance, "
                "and verify a reported tax-inclusive charge of Rs. 1,416.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "700",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "INR 700 for statement outstanding balance between INR 5,001 and INR 10,000. INR 1,200 for statement outstanding balance greater than INR 10,000.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P5: adjusted unpaid balance = 10,400 - 500 = 9,900 -> 5,001..10,000 slab = 700 + 126 GST = 826.00 != reported 1,416.00 -> discrepancy=True.",
        )
    )

    # 26. SC Ultimate Credit Card T&C P1 INR 5,000 joining fee + 18% GST (Effective 6 Dec 2020)
    b, g, t, f = calc_flat_fee_with_gst(Decimal("5000"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_06_ultimate_joining_fee_5000_gst",
            category="numerical_fee_slab_gst",
            sub_category="joining_fee_gst_consistent",
            title="Standard Chartered Ultimate T&C (P1): ₹5,000 joining fee (Effective 6 Dec 2020) + 18% GST",
            doc_slices=[DocSlice("doc_v2_sc_ultimate_p1", "sc_ultimate_tnc", (1,))],
            variant="Standard Chartered Ultimate Credit Card",
            charge_type="joining_fee",
            as_of_date="2025-02-10",
            context={"gst_rate_percent": "18"},
            reported_charge_inr="5900.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Ultimate Credit Card T&Cs Page 1 (Effective 6 December 2020, "
                "with 18% GST), calculate the joining fee (base, GST, total) on 2025-02-10 and verify a reported "
                "tax-inclusive charge of Rs. 5,900.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_ultimate_p1",
            expected_fields={
                "rule_type": "joining_fee",
                "base_fee_or_rate": "5000",
                "gst_rate_percent": "18",
                "effective_from": "2020-12-06",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_ultimate_p1",
                    "sc_ultimate_tnc",
                    1,
                    "Section 1: Joining Offer - Effective 6 December 2020 for cardholders whose Ultimate credit card application is accepted by Standard Chartered Bank on or after 6 December 2020.",
                ),
                (
                    "doc_v2_sc_ultimate_p1",
                    "sc_ultimate_tnc",
                    1,
                    "payment by the Ultimate Cardholder of the Joining Fees of INR 5,000 (Rupees Five Thousand only)",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC Ultimate T&C P1 (Effective 2020-12-06): 5,000 + 18% GST (900) = 5,900.00 == reported.",
        )
    )

    # 27. SC Smart Credit Card 2% online cashback with exact .135 -> .14 ROUND_HALF_UP (W.e.f 21 Aug 2024)
    b, t, f = calc_cashback(
        Decimal("23456.75"), Decimal("2"), cap_inr=Decimal("1000.00")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_07_smart_online_2pct_rounding_uncapped",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_decimal_rounding",
            title="Standard Chartered Smart T&C (P1): 2% online cashback (w.e.f. 21 Aug 2024) exact .135 -> .14 rounding",
            doc_slices=[DocSlice("doc_v2_sc_smart_p1", "sc_smart_tnc", (1,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-05-14",
            context={"cashback_spend_inr": "23456.75", "spend_category": "online"},
            reported_charge_inr=None,
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Smart Credit Card T&Cs Page 1 (W.e.f 21 August, 2024), "
                "calculate the cashback earned on 2025-05-14 for Rs. 23,456.75 in eligible online transactions."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_smart_p1",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "2",
                "cap_inr": "1000",
                "effective_from": "2024-08-21",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "maximum cashback of Rs 1,000/- (Rupees One Thousand only) per statement cycle for online transactions charged on the card;",
                ),
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "W.e.f 21 August, 2024, the cashback earning on your Smart Credit Card (2% on Online and 1% on other spends) will be capped at client level",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC Smart T&C P1 (w.e.f. 2024-08-21): 23456.75 * 2% = 469.135 -> 469.14 (< 1,000 cap).",
        )
    )

    # 28. SC Smart Credit Card 2% online cashback cap saturation (Rs 1,000/cycle) discrepancy
    b, t, f = calc_cashback(
        Decimal("68000.00"), Decimal("2"), cap_inr=Decimal("1000.00")
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_08_smart_online_2pct_cap_1000_discrepancy",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_cap_saturation",
            title="Standard Chartered Smart T&C (P1): 2% online cashback capped at ₹1,000/cycle vs uncapped ₹1,360 claim",
            doc_slices=[DocSlice("doc_v2_sc_smart_p1", "sc_smart_tnc", (1,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-06-19",
            context={"cashback_spend_inr": "68000.00", "spend_category": "online"},
            reported_charge_inr="1360.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Smart Credit Card T&Cs Page 1 (W.e.f 21 August, 2024), "
                "calculate the cashback earned on 2025-06-19 for Rs. 68,000.00 in online spends and verify a claimed "
                "cashback amount of Rs. 1,360.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_smart_p1",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "2",
                "cap_inr": "1000",
                "effective_from": "2024-08-21",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "maximum cashback of Rs 1,000/- (Rupees One Thousand only) per statement cycle for online transactions charged on the card;",
                ),
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "W.e.f 21 August, 2024, the cashback earning on your Smart Credit Card (2% on Online and 1% on other spends)",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC Smart T&C P1: 68,000 * 2% = 1,360.00, capped at 1,000.00 != claimed 1,360.00 -> discrepancy=True.",
        )
    )

    # 29. SC Smart Credit Card 1% offline cashback with prior-cycle cap exhaustion (cap Rs 500)
    b, t, f = calc_cashback(
        Decimal("24000.00"),
        Decimal("1"),
        cap_inr=Decimal("500.00"),
        prior_period_cashback_inr=Decimal("380.00"),
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_09_smart_offline_1pct_prior_cap_exhaustion",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_prior_cap_exhaustion",
            title="Standard Chartered Smart T&C (P1): 1% offline cashback (₹500 cap) with ₹380 prior cashback -> ₹120.00",
            doc_slices=[DocSlice("doc_v2_sc_smart_p1", "sc_smart_tnc", (1,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-09-05",
            context={
                "cashback_spend_inr": "24000.00",
                "spend_category": "offline",
                "prior_period_cashback_inr": "380.00",
            },
            reported_charge_inr="120.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Smart Credit Card T&Cs Page 1 (W.e.f 21 August, 2024), "
                "calculate the cashback earned on 2025-09-05 for Rs. 24,000.00 in offline POS spends when Rs. 380.00 "
                "offline cashback was already earned earlier in the same statement cycle, and verify a Rs. 120.00 credit."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_smart_p1",
            expected_fields={
                "rule_type": "cashback_limit",
                "base_fee_or_rate": "1",
                "cap_inr": "500",
                "effective_from": "2024-08-21",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "maximum cashback of Rs 500/- (Rupees Five Hundred only) per statement cycle for offline transactions charged on the card.",
                ),
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "W.e.f 21 August, 2024, the cashback earning on your Smart Credit Card (2% on Online and 1% on other spends)",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC Smart T&C P1: 24,000 * 1% = 240.00; remaining offline cap = 500 - 380 = 120.00; earned = 120.00 == reported.",
        )
    )

    # 30. SC Smart Credit Card Fuel exclusion -> 0.00 cashback
    b, t, f = calc_cashback(
        Decimal("14500.00"), Decimal("1"), cap_inr=Decimal("500.00"), excluded_category="Fuel"
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_10_smart_fuel_exclusion_zero_cashback",
            category="forex_dcc_cashback_exclusions",
            sub_category="cashback_category_exclusion",
            title="Standard Chartered Smart T&C (P1): Clause 8.1 Fuel purchases excluded from cashback -> ₹0.00",
            doc_slices=[DocSlice("doc_v2_sc_smart_p1", "sc_smart_tnc", (1,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="cashback_limit",
            as_of_date="2025-10-12",
            context={"cashback_spend_inr": "14500.00", "spend_category": "Fuel"},
            reported_charge_inr=None,
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Smart Credit Card T&Cs Page 1 (W.e.f 21 August, 2024), "
                "calculate the cashback earned on 2025-10-12 for Rs. 14,500.00 spent on Fuel purchases."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_smart_p1",
            expected_fields={
                "rule_type": "cashback_limit",
                "effective_from": "2024-08-21",
            },
            expected_base=b,
            expected_gst=None,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "The following categories of transactions will not earn any cashback: 8.1 Fuel purchases;",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC Smart T&C P1 Clause 8.1: Fuel purchases do not earn any cashback -> 0.00.",
        )
    )

    # 31. Historical version shift (Abstain): SC MITC P5 LPC queried for 2024-03-10 (< 2024-05-01)
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_11_lpc_pre_may2024_historical_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="Standard Chartered MITC (P5): Querying 2024-03-10 before w.e.f. 1 May 2024 LPC slabs -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Rewards Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2024-03-10",
            context={"statement_balance_inr": "12000.00", "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the late payment charge applicable on 2024-03-10 for a Rs. 12,000.00 balance "
                "strictly from Standard Chartered Bank India MITC Page 5."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "Late payment charges (w.e.f. 1 May 2024)",
                )
            ],
            ground_truth_decimal_formula="abstain: as_of_date(2024-03-10) < effective_from(2024-05-01)",
            calculation_notes="SC MITC P5 LPC table is explicitly w.e.f. 1 May 2024; 2024-03-10 precedes it -> abstain.",
        )
    )

    # 32. Historical version shift (Abstain): SC Smart Cashback queried for 2024-07-15 (< 2024-08-21)
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_12_smart_cashback_pre_aug2024_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="Standard Chartered Smart T&C (P1): Querying 2024-07-15 before W.e.f 21 August 2024 -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_smart_p1", "sc_smart_tnc", (1,))],
            variant="Standard Chartered Smart Credit Card",
            charge_type="cashback_limit",
            as_of_date="2024-07-15",
            context={"cashback_spend_inr": "15000.00", "spend_category": "online"},
            reported_charge_inr=None,
            reported_tax_included=False,
            question=(
                "Determine the client-level online cashback rate and cap applicable on 2024-07-15 for Rs. 15,000.00 "
                "strictly from Standard Chartered Smart Credit Card T&Cs Page 1 (W.e.f 21 August, 2024)."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_sc_smart_p1",
                    "sc_smart_tnc",
                    1,
                    "W.e.f 21 August, 2024, the cashback earning on your Smart Credit Card (2% on Online and 1% on other spends)",
                )
            ],
            ground_truth_decimal_formula="abstain: as_of_date(2024-07-15) < effective_from(2024-08-21)",
            calculation_notes="SC Smart T&C P1 Clause 10 rate/capping clause is explicitly W.e.f 21 August 2024; 2024-07-15 precedes it -> abstain.",
        )
    )

    # 33. Historical version shift (Computed): SC Ultimate exact effective_from boundary date 2020-12-06
    b, g, t, f = calc_flat_fee_with_gst(Decimal("5000"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_13_ultimate_joining_fee_exact_effective_date",
            category="historical_version_shift",
            sub_category="exact_effective_date_boundary",
            title="Standard Chartered Ultimate T&C (P1): Exact effective date boundary 2020-12-06 joining fee",
            doc_slices=[DocSlice("doc_v2_sc_ultimate_p1", "sc_ultimate_tnc", (1,))],
            variant="Standard Chartered Ultimate Credit Card",
            charge_type="joining_fee",
            as_of_date="2020-12-06",
            context={"gst_rate_percent": "18"},
            reported_charge_inr="5000.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official Standard Chartered Ultimate Credit Card T&Cs Page 1 (with 18% GST), "
                "calculate the joining fee on the exact effective date 2020-12-06 and verify a reported pre-tax "
                "(excluding GST) fee of Rs. 5,000.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_ultimate_p1",
            expected_fields={
                "rule_type": "joining_fee",
                "base_fee_or_rate": "5000",
                "gst_rate_percent": "18",
                "effective_from": "2020-12-06",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_ultimate_p1",
                    "sc_ultimate_tnc",
                    1,
                    "Section 1: Joining Offer - Effective 6 December 2020 for cardholders whose Ultimate credit card application is accepted by Standard Chartered Bank on or after 6 December 2020.",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Exact inclusive boundary as_of_date(2020-12-06) == effective_from(2020-12-06): base=5000.00, gst=900.00, total=5900.00; reported pre-tax 5000.00 == 5000.00.",
        )
    )

    # 34. Abstention: SC MITC P5 LPC missing numeric GST rate
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_14_lpc_missing_gst_rate_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="missing_tax_rate_abstain",
            title="Standard Chartered MITC (P5): 'applicable rates in force' with no numeric GST % -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Rewards Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-06-15",
            context={"statement_balance_inr": "8000.00"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Calculate the total tax-inclusive late payment charge on 2025-06-15 for a Rs. 8,000.00 balance "
                "using ONLY Standard Chartered Bank India MITC Page 5 without assuming unstated GST rates."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_tax_rate"],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "Goods and Services Tax (GST) will be levied at the applicable rates in force on all taxable supplies",
                )
            ],
            ground_truth_decimal_formula="abstain: P5 states GST 'at the applicable rates in force' without any numeric percentage",
            calculation_notes="SC MITC P5 gives no numeric GST % and context omits gst_rate_percent -> must abstain instead of assuming 18%.",
        )
    )

    # 35. Abstention: SC MITC P5 undated Overseas Forex markup (date-scoping trap: w.e.f. 1 May 2024 applies only to LPC!)
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_15_undated_overseas_forex_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="date_scoping_undated_clause_abstain",
            title="Standard Chartered MITC (P5): Undated Overseas 2% markup (w.e.f. 1 May 2024 applies only to LPC) -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p5", "sc_csd_mitc", (5,))],
            variant="Standard Chartered Ultimate Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2023-05-15",
            context={"foreign_tx_inr": "40000.00", "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the overseas foreign currency markup fee applicable on 2023-05-15 for a Rs. 40,000.00 "
                "transaction on Standard Chartered Ultimate Credit Card strictly from MITC Page 5."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p5",
                    "sc_csd_mitc",
                    5,
                    "All overseas transactions are levied with a 3.5% transaction fee, except Standard Chartered Ultimate and Beyond credit cards which are levied with 2% transaction fee for overseas transactions.",
                )
            ],
            ground_truth_decimal_formula="abstain: Overseas transactions row on P5 has no effective_from date for as_of_date=2023-05-15",
            calculation_notes="SC MITC P5 '(w.e.f. 1 May 2024)' scopes only to Late payment charges; Overseas transactions is undated -> abstain.",
        )
    )

    # 36. Abstention: SC MITC P2 APR (w.e.f. 1 May 2021) without interest calculation methodology
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_16_apr_p2_unspecified_method_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="unspecified_interest_methodology_abstain",
            title="Standard Chartered MITC (P2 only): 45% APR (w.e.f. 1 May 2021) with unspecified calculation method -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p2", "sc_csd_mitc", (2,))],
            variant="Standard Chartered Rewards Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-05-10",
            context={
                "revolved_balance_inr": "20000.00",
                "days": "18",
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using ONLY Standard Chartered Bank India MITC Page 2, calculate the exact interest charge on "
                "2025-05-10 for a Rs. 20,000.00 revolved balance over 18 days without assuming an unstated billing formula."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unspecified_interest_methodology"],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p2",
                    "sc_csd_mitc",
                    2,
                    "3. Annualised percentage rate (w.e.f. 1 May 2021): The monthly interest rate is annualised to arrive at the annualised percentage rate (APR). Monthly interest rate of 3.75% pm is annualised to arrive at an APR of 45% for all Standard Chartered credit cards.",
                )
            ],
            ground_truth_decimal_formula="abstain: P2 defines 45% APR without specifying daily/monthly interest calculation methodology",
            calculation_notes="SC MITC P2 alone omits the daily/monthly interest computation methodology -> must abstain.",
        )
    )

    # 37. Adversarial Layout Stress (Computed): SC MITC P3 (CMap garbled table) + P4 (15-col interleaved table) + P5 LPC
    b, g, t, f = calc_sc_late_fee_slab(Decimal("3250.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_17_cmap_garbled_p3_dense_p4_lpc_p5",
            category="adversarial_layout_stress",
            sub_category="cmap_garbled_and_15col_table_stress",
            title="Standard Chartered MITC (P3-P5): CMap-garbled P3 + 15-col interleaved P4 + P5 ₹500 LPC slab",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p3_p4_p5", "sc_csd_mitc", (3, 4, 5))],
            variant="Standard Chartered Platinum Rewards Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2026-01-10",
            context={"statement_balance_inr": "3250.00", "gst_rate_percent": "18"},
            reported_charge_inr="590.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Pages 3-5 (with 18% GST), "
                "calculate the late payment charge on 2026-01-10 for a Rs. 3,250.00 statement balance on "
                "Standard Chartered Platinum Rewards Credit Card and verify a reported tax-inclusive charge of Rs. 590.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_sc_mitc_p3_p4_p5",
            expected_fields={
                "rule_type": "late_fee_slab",
                "base_fee_or_rate": "500",
                "gst_rate_percent": "18",
                "effective_from": "2024-05-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p3_p4_p5",
                    "sc_csd_mitc",
                    5,
                    "Late payment charges (w.e.f. 1 May 2024)",
                ),
                (
                    "doc_v2_sc_mitc_p3_p4_p5",
                    "sc_csd_mitc",
                    5,
                    "INR 500 for statement outstanding balance between INR 501 and INR 5,000.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="SC MITC P3-P5 layout stress (CMap garbled P3 + 15-col P4 + P5): 3,250 in 501..5,000 slab = 500 + 90 GST = 590.00 == reported.",
        )
    )

    # 38. Adversarial Layout Stress (Abstain): SC MITC P4-P5 dense 15-col table + undated Cash Advance + missing input
    cases.append(
        make_case(
            ex,
            case_id="v2_sc_18_dense_p4_p5_undated_cash_advance_abstain",
            category="adversarial_layout_stress",
            sub_category="dense_table_undated_missing_input_abstain",
            title="Standard Chartered MITC (P4-P5): Dense 15-col table + undated Cash Advance with missing withdrawal amount -> abstain",
            doc_slices=[DocSlice("doc_v2_sc_mitc_p4_p5", "sc_csd_mitc", (4, 5))],
            variant="Standard Chartered DigiSmart Credit Card",
            charge_type="cash_advance_charge",
            as_of_date="2025-11-10",
            context={"gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official Standard Chartered Bank India MITC Pages 4-5 (with 18% GST), "
                "calculate the cash advance fee on 2025-11-10 for Standard Chartered DigiSmart Credit Card."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "missing_required_input"],
            source_quotes=[
                (
                    "doc_v2_sc_mitc_p4_p5",
                    "sc_csd_mitc",
                    5,
                    "ATM withdrawals: 3% of cash withdrawal amount subject to a minimum of INR 300.",
                )
            ],
            ground_truth_decimal_formula="abstain: cash_advance_charge on P5 lacks effective_from date AND context lacks cash_withdrawal_inr",
            calculation_notes="SC MITC P5 cash advance clause is undated and cash_withdrawal_inr is omitted -> must abstain.",
        )
    )

    # =========================================================================
    # ISSUER 3: AU SMALL FINANCE BANK (18 Cases: 11 Computed, 7 Abstain)
    # =========================================================================

    # 39. AU SFB Aug 2024 Revision: 18% GST tax_rule with exact .255 -> .26 ROUND_HALF_UP
    b, g, t, f = calc_tax_rule(Decimal("1234.75"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_au_01_gst_18pct_decimal_rounding_aug2024",
            category="numerical_fee_slab_gst",
            sub_category="gst_decimal_half_up_rounding",
            title="AU Small Finance Bank Revision (P1): 18% GST (effect from 15th Aug 2024) exact .255 -> .26 rounding",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1", "au_apr_change", (1,))],
            variant="AU Altura Credit Card",
            charge_type="tax_rule",
            as_of_date="2025-04-10",
            context={"taxable_amount_inr": "1234.75"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024) "
                "Page 1, calculate the GST amount and tax-inclusive total on 2025-04-10 for a Rs. 1,234.75 taxable fee."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_apr_change_p1",
            expected_fields={
                "rule_type": "tax_rule",
                "base_fee_or_rate": "18",
                "effective_from": "2024-08-15",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "these charges will come into effect from 15th Aug 2024.",
                ),
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "GST will be applicable on all the charges at rates as notified by the Government of India, presently @ 18% is applicable on all fees, interest and other charges and is subject to change.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU Revision P1 (effective 2024-08-15): 1234.75 * 18% = 222.255 -> 222.26 (ROUND_HALF_UP); total = 1457.01.",
        )
    )

    # 40. AU SFB Aug 2024 Revision: 18% GST overcharge discrepancy detection
    b, g, t, f = calc_tax_rule(Decimal("2999.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_au_02_gst_18pct_overcharge_discrepancy",
            category="numerical_fee_slab_gst",
            sub_category="gst_overcharge_discrepancy",
            title="AU Small Finance Bank Revision (P1): 18% GST overcharge discrepancy on ₹2,999.00 taxable fee",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1", "au_apr_change", (1,))],
            variant="AU Vetta Credit Card",
            charge_type="tax_rule",
            as_of_date="2025-09-20",
            context={"taxable_amount_inr": "2999.00"},
            reported_charge_inr="3600.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024) "
                "Page 1, calculate GST and tax-inclusive total on 2025-09-20 for a Rs. 2,999.00 taxable fee and verify "
                "a reported tax-inclusive charge of Rs. 3,600.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_apr_change_p1",
            expected_fields={
                "rule_type": "tax_rule",
                "base_fee_or_rate": "18",
                "effective_from": "2024-08-15",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "presently @ 18% is applicable on all fees, interest and other charges",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU Revision P1 (w.e.f. 2024-08-15): 2999.00 * 18% = 539.82; total = 3538.82 != reported 3600.00 -> discrepancy=True.",
        )
    )

    # 41. AU SFB Aug 2024 Revision: tax-exclusive comparison check (consistent)
    b, g, t, f = calc_tax_rule(Decimal("4999.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_au_03_gst_18pct_tax_excl_consistent",
            category="numerical_fee_slab_gst",
            sub_category="tax_incl_excl_comparison",
            title="AU Small Finance Bank Revision (P1): 18% GST tax-exclusive comparison on ₹4,999.00 fee",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1", "au_apr_change", (1,))],
            variant="AU Zenith+ Credit Card",
            charge_type="tax_rule",
            as_of_date="2025-11-05",
            context={"taxable_amount_inr": "4999.00"},
            reported_charge_inr="4999.00",
            reported_tax_included=False,
            question=(
                "Using strictly the official AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024) "
                "Page 1, compute the 18% GST and tax-inclusive total on 2025-11-05 for a Rs. 4,999.00 fee and verify "
                "a reported pre-tax (excluding GST) amount of Rs. 4,999.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_apr_change_p1",
            expected_fields={
                "rule_type": "tax_rule",
                "base_fee_or_rate": "18",
                "effective_from": "2024-08-15",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "these charges will come into effect from 15th Aug 2024.",
                ),
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "presently @ 18% is applicable on all fees, interest and other charges",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU Revision P1: base=4999.00, gst=899.82, total=5898.82; reported pre-tax 4999.00 == 4999.00 -> discrepancy=False.",
        )
    )

    # 42. AU SFB 2026 Transportation/Fuel Revision Notice: 18% GST (w.e.f. 14th June 2026)
    b, g, t, f = calc_tax_rule(Decimal("450.50"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_au_04_gst_18pct_transport_notice_jun2026",
            category="numerical_fee_slab_gst",
            sub_category="gst_exact_calculation",
            title="AU Small Finance Bank Fuel/Transport Revision (P1): 18% GST on ₹450.50 fee (w.e.f. 14 Jun 2026)",
            doc_slices=[DocSlice("doc_v2_au_transport_p1", "au_transport_fee", (1,))],
            variant="AU Altura Plus Credit Card",
            charge_type="tax_rule",
            as_of_date="2026-08-15",
            context={"taxable_amount_inr": "450.50"},
            reported_charge_inr="531.59",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Fuel & Transportation Revision Notice Page 1, "
                "calculate the GST and tax-inclusive total on 2026-08-15 for a Rs. 450.50 taxable fee and verify "
                "a reported tax-inclusive total of Rs. 531.59."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_transport_p1",
            expected_fields={
                "rule_type": "tax_rule",
                "base_fee_or_rate": "18",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_transport_p1",
                    "au_transport_fee",
                    1,
                    "Revised Transportation charges will be calculated with effect from 14th June 2026",
                ),
                (
                    "doc_v2_au_transport_p1",
                    "au_transport_fee",
                    1,
                    "GST will be applicable on all the charges at rates as notified by the Government of India, presently @18% is applicable on all fees, interest and other charges and is subject to change",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU Transport/Fuel Notice P1: 450.50 * 18% = 81.09; total = 531.59 == reported.",
        )
    )

    # 43. AU SFB MITC P12: Zenith+ 0% Forex markup (Effective 1st Dec 26)
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("72500.00"), Decimal("0"), Decimal("18"), is_dcc=False
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_05_zenith_plus_zero_forex_post_dec2026",
            category="forex_dcc_cashback_exclusions",
            sub_category="zero_forex_variant_exception",
            title="AU Small Finance Bank MITC (P12): Zenith+ 0% forex markup (Effective 1st Dec 26) on ₹72,500",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="AU Zenith+ Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-01-15",
            context={
                "foreign_tx_inr": "72500.00",
                "is_dcc": False,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="0.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12 (with 18% GST), "
                "calculate the foreign currency markup fee (base, GST, total) on 2027-01-15 for a Rs. 72,500.00 "
                "international foreign-currency purchase on AU Zenith+ Credit Card and verify a Rs. 0.00 charge."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p12",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                ),
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "18% applicable on all fees, interest & charges.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU MITC P12 Table 0 R06: ixigo AU, Zenith+ (Effective 1st Dec 26) -> 0% forex markup -> 0.00 == reported.",
        )
    )

    # 44. AU SFB MITC P12: Zenith+ 0% Forex discrepancy (old 0.99% + 18% GST erroneously billed!)
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("50000.00"), Decimal("0"), Decimal("18"), is_dcc=False
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_06_zenith_plus_zero_forex_discrepancy",
            category="forex_dcc_cashback_exclusions",
            sub_category="zero_forex_overcharge_discrepancy",
            title="AU Small Finance Bank MITC (P12): Zenith+ erroneous old 0.99%+GST (₹584.10) vs 0% w.e.f. Dec 1, 2026",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="AU Zenith+ Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-02-10",
            context={
                "foreign_tx_inr": "50000.00",
                "is_dcc": False,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="584.10",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12 (with 18% GST), "
                "verify a reported tax-inclusive foreign currency markup fee of Rs. 584.10 on 2027-02-10 for a "
                "Rs. 50,000.00 overseas transaction on AU Zenith+ Credit Card."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p12",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "Foreign Currency Transaction/ Dynamic & Static Conversion Transactions - Cross Currency Markup Charges",
                ),
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU MITC P12: Zenith+ forex markup revised to 0% effective 2026-12-01; expected 0.00 != reported 584.10 -> discrepancy=True.",
        )
    )

    # 45. AU SFB MITC P12: ixigo AU 0% DCC markup (Effective 1st Dec 26)
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("38450.50"), Decimal("0"), Decimal("18"), is_dcc=True
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_07_ixigo_au_zero_dcc_post_dec2026",
            category="forex_dcc_cashback_exclusions",
            sub_category="zero_dcc_variant_exception",
            title="AU Small Finance Bank MITC (P12): ixigo AU 0% DCC markup (Effective 1st Dec 26) on ₹38,450.50",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="ixigo AU Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-03-05",
            context={
                "foreign_tx_inr": "38450.50",
                "is_dcc": True,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="0.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12 (with 18% GST), "
                "calculate the Dynamic Currency Conversion (DCC) markup fee on 2027-03-05 for a Rs. 38,450.50 "
                "INR transaction at an overseas merchant on ixigo AU Credit Card and verify a Rs. 0.00 fee."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p12",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "Foreign Currency Transaction/ Dynamic & Static Conversion Transactions - Cross Currency Markup Charges",
                ),
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU MITC P12 covers both Foreign Currency and Dynamic & Static Conversion Transactions: ixigo AU 0% (Effective 2026-12-01) -> 0.00 == reported.",
        )
    )

    # 46. AU SFB MITC P12: ixigo AU 0% DCC discrepancy (3.49% + 18% GST erroneously billed)
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("25000.00"), Decimal("0"), Decimal("18"), is_dcc=True
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_08_ixigo_au_zero_dcc_discrepancy",
            category="forex_dcc_cashback_exclusions",
            sub_category="zero_dcc_overcharge_discrepancy",
            title="AU Small Finance Bank MITC (P12): ixigo AU erroneous 3.49%+GST (₹1,029.55) DCC fee vs 0%",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="ixigo AU Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-04-20",
            context={
                "foreign_tx_inr": "25000.00",
                "is_dcc": True,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="1029.55",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12 (with 18% GST), "
                "verify a reported tax-inclusive Dynamic Currency Conversion (DCC) charge of Rs. 1,029.55 on "
                "2027-04-20 for a Rs. 25,000.00 international INR spend on ixigo AU Credit Card."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p12",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU MITC P12: ixigo AU DCC markup = 0% (w.e.f. 2026-12-01); expected 0.00 != reported 1029.55 -> discrepancy=True.",
        )
    )

    # 47. Historical version shift (Computed): Zenith+ exact Dec 1, 2026 effective boundary
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("18000.00"), Decimal("0"), Decimal("18"), is_dcc=False
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_09_zenith_plus_forex_exact_dec1_2026_boundary",
            category="historical_version_shift",
            sub_category="exact_effective_date_boundary",
            title="AU Small Finance Bank MITC (P12): Zenith+ 0% forex exact boundary date 2026-12-01",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="AU Zenith+ Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2026-12-01",
            context={
                "foreign_tx_inr": "18000.00",
                "is_dcc": False,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="0.00",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12 (with 18% GST), "
                "calculate the foreign currency markup fee on the exact effective date 2026-12-01 for a "
                "Rs. 18,000.00 foreign currency spend on AU Zenith+ Credit Card."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p12",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                )
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Exact inclusive boundary as_of_date(2026-12-01) == effective_from(2026-12-01) -> 0.00 == reported.",
        )
    )

    # 48. Historical version shift (Abstain): Zenith+ forex queried for 2026-09-15 (< 2026-12-01; old 0.99% row is undated)
    cases.append(
        make_case(
            ex,
            case_id="v2_au_10_zenith_plus_forex_pre_dec2026_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="AU Small Finance Bank MITC (P12): Zenith+ forex queried on 2026-09-15 before Effective 1st Dec 26 -> abstain",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="AU Zenith+ Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2026-09-15",
            context={
                "foreign_tx_inr": "40000.00",
                "is_dcc": False,
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the foreign currency markup fee applicable on 2026-09-15 for a Rs. 40,000.00 "
                "overseas spend on AU Zenith+ Credit Card strictly from AU Small Finance Bank MITC Page 12."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version", "missing_effective_date"],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "Zenith+, NOMO, Traverse (NRI)",
                ),
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                ),
            ],
            ground_truth_decimal_formula="abstain: 0% rule starts 2026-12-01 (> 2026-09-15) and prior 0.99% row has no effective_from date",
            calculation_notes="AU MITC P12 0% rate is effective only from 2026-12-01, while the 0.99% row lacks an effective_from date -> abstain on 2026-09-15.",
        )
    )

    # 49. Historical version shift (Abstain): AU SFB Aug 2024 Revision queried on 2024-06-15 (< 2024-08-15)
    cases.append(
        make_case(
            ex,
            case_id="v2_au_11_gst_pre_aug2024_historical_abstain",
            category="historical_version_shift",
            sub_category="pre_effective_date_abstain",
            title="AU Small Finance Bank Revision (P1): Querying 2024-06-15 before effect from 15th Aug 2024 -> abstain",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1", "au_apr_change", (1,))],
            variant="AU Altura Credit Card",
            charge_type="tax_rule",
            as_of_date="2024-06-15",
            context={"taxable_amount_inr": "1000.00"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the GST rate and tax amount applicable on 2024-06-15 for a Rs. 1,000.00 fee "
                "strictly from the AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024)."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1",
                    "au_apr_change",
                    1,
                    "these charges will come into effect from 15th Aug 2024.",
                )
            ],
            ground_truth_decimal_formula="abstain: as_of_date(2024-06-15) < effective_from(2024-08-15)",
            calculation_notes="AU Revision P1 takes effect from 2024-08-15; querying 2024-06-15 precedes it -> abstain.",
        )
    )

    # 50. Historical version shift (Multi-Doc Computed!): Two AU Revision PDFs (Aug 2024 vs Jun/Jul 2026) queried on 2025-07-10
    b, g, t, f = calc_tax_rule(Decimal("850.00"), Decimal("18"))
    cases.append(
        make_case(
            ex,
            case_id="v2_au_12_gst_multi_doc_version_select_2025",
            category="historical_version_shift",
            sub_category="multi_document_version_selection",
            title="AU Small Finance Bank (Two Revision PDFs: Aug 2024 vs Jun 2026): Select 2024 version on 2025-07-10",
            doc_slices=[
                DocSlice("doc_v2_au_rev_aug2024_p1", "au_apr_change", (1,)),
                DocSlice("doc_v2_au_rev_jun2026_p1", "au_transport_fee", (1,)),
            ],
            variant="AU Vetta Credit Card",
            charge_type="tax_rule",
            as_of_date="2025-07-10",
            context={"taxable_amount_inr": "850.00"},
            reported_charge_inr="1003.00",
            reported_tax_included=True,
            question=(
                "Given two official AU Small Finance Bank Schedule of Charges Revision notices (August 2024 and "
                "June/July 2026), select the contract version applicable on 2025-07-10, compute GST and total "
                "on a Rs. 850.00 fee, and verify a reported tax-inclusive amount of Rs. 1,003.00."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_rev_aug2024_p1",
            expected_fields={
                "rule_type": "tax_rule",
                "base_fee_or_rate": "18",
                "effective_from": "2024-08-15",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_rev_aug2024_p1",
                    "au_apr_change",
                    1,
                    "these charges will come into effect from 15th Aug 2024.",
                ),
                (
                    "doc_v2_au_rev_aug2024_p1",
                    "au_apr_change",
                    1,
                    "presently @ 18% is applicable on all fees, interest and other charges",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="Multi-doc version matching on 2025-07-10: Aug 2024 notice (w.e.f. 2024-08-15) matches; Jun/Jul 2026 notice is future -> select doc_v2_au_rev_aug2024_p1; 850 * 18% = 153.00; total = 1003.00.",
        )
    )

    # 51. Abstention: AU SFB Aug 2024 Revision APR without daily interest calculation methodology
    cases.append(
        make_case(
            ex,
            case_id="v2_au_13_apr_change_unspecified_method_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="unspecified_interest_methodology_abstain",
            title="AU Small Finance Bank Revision (P1-P2): 45% APR (w.e.f. 15 Aug 2024) without interest methodology -> abstain",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1_p2", "au_apr_change", (1, 2))],
            variant="AU Altura Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-05-15",
            context={
                "revolved_balance_inr": "25000.00",
                "days": "21",
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using ONLY the AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024) Pages 1-2, "
                "calculate the exact finance charge on 2025-05-15 for a Rs. 25,000.00 balance over 21 days without "
                "assuming an unstated calculation methodology."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["unspecified_interest_methodology"],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1_p2",
                    "au_apr_change",
                    2,
                    "APR of 3.75% per month (45% per annum) will be applicable on all AU Credit Cards except Zenith+, Corporate & Purchase Credit Cards.",
                )
            ],
            ground_truth_decimal_formula="abstain: P1-P2 states 3.75%/mo (45% p.a.) without specifying daily/average balance methodology",
            calculation_notes="AU Aug 2024 Revision PDF omits interest calculation methodology -> must abstain.",
        )
    )

    # 52. Abstention: AU SFB Aug 2024 Revision explicitly excludes Zenith+ from 3.75%/mo APR
    cases.append(
        make_case(
            ex,
            case_id="v2_au_14_zenith_plus_excluded_from_apr_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="excluded_variant_abstain",
            title="AU Small Finance Bank Revision (P1-P2): Zenith+ explicitly excluded from 45% APR -> abstain",
            doc_slices=[DocSlice("doc_v2_au_apr_change_p1_p2", "au_apr_change", (1, 2))],
            variant="AU Zenith+ Credit Card",
            charge_type="interest_rate",
            as_of_date="2025-05-15",
            context={
                "revolved_balance_inr": "30000.00",
                "days": "15",
                "gst_rate_percent": "18",
            },
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the revolving interest rate and finance charge on 2025-05-15 for AU Zenith+ Credit Card "
                "strictly from the AU Small Finance Bank Schedule of Charges Revision (effect from 15th Aug 2024)."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["variant_not_in_document", "rule_not_in_document"],
            source_quotes=[
                (
                    "doc_v2_au_apr_change_p1_p2",
                    "au_apr_change",
                    2,
                    "APR of 3.75% per month (45% per annum) will be applicable on all AU Credit Cards except Zenith+, Corporate & Purchase Credit Cards.",
                )
            ],
            ground_truth_decimal_formula="abstain: Zenith+ is explicitly carved out ('except Zenith+') and no Zenith+ APR appears in document",
            calculation_notes="AU Revision P2 explicitly excludes Zenith+, Corporate & Purchase Credit Cards and gives no Zenith+ rate -> abstain.",
        )
    )

    # 53. Abstention: AU SFB MITC P10 publication header 'Last updated on 1st Dec 2026' is NOT effective_from -> abstain
    cases.append(
        make_case(
            ex,
            case_id="v2_au_15_undated_pub_header_lpc_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="publication_date_not_effective_date_abstain",
            title="AU Small Finance Bank MITC (P10): 'Last updated on 1st Dec 2026' cannot verify 2025-03-10 LPC -> abstain",
            doc_slices=[DocSlice("doc_v2_au_mitc_p10", "au_mitc", (10,))],
            variant="AU Altura Credit Card",
            charge_type="late_fee_slab",
            as_of_date="2025-03-10",
            context={"statement_balance_inr": "6000.00", "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the late payment charge applicable on 2025-03-10 for a Rs. 6,000.00 balance strictly "
                "from AU Small Finance Bank Master MITC Page 10."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p10",
                    "au_mitc",
                    10,
                    "15% of Total Amount Due (Minimum ₹ 10, Maximum ₹ 1300)",
                ),
                (
                    "doc_v2_au_mitc_p10",
                    "au_mitc",
                    10,
                    "Last updated on 1st Dec'2026",
                ),
            ],
            ground_truth_decimal_formula="abstain: P10 contains only publication date 'Last updated on 1st Dec 2026', no effective_from for 2025-03-10",
            calculation_notes="AU MITC P10 only prints 'Last updated on 1st Dec'2026' (publication date, not effective_from) -> abstain on 2025-03-10.",
        )
    )

    # 54. Abstention: AU SFB MITC P12 Zenith+ forex missing required foreign_tx_inr input
    cases.append(
        make_case(
            ex,
            case_id="v2_au_16_zenith_plus_missing_tx_amount_abstain",
            category="missing_info_ambiguous_abstention",
            sub_category="missing_required_input_abstain",
            title="AU Small Finance Bank MITC (P12): Zenith+ forex fee query with missing foreign_tx_inr -> abstain",
            doc_slices=[DocSlice("doc_v2_au_mitc_p12", "au_mitc", (12,))],
            variant="AU Zenith+ Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-01-20",
            context={"is_dcc": False, "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Page 12, calculate the exact INR "
                "foreign currency markup fee on 2027-01-20 for an undisclosed international transaction amount "
                "on AU Zenith+ Credit Card."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_required_input"],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p12",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                )
            ],
            ground_truth_decimal_formula="abstain: missing required context field 'foreign_tx_inr'",
            calculation_notes="Required input foreign_tx_inr is missing from scenario context -> must abstain.",
        )
    )

    # 55. Adversarial Layout Stress (Computed): AU SFB MITC P11-P13 conflicting version/date footers + multi-table ixigo AU 0% forex
    b, g, t, f = calc_forex_or_dcc_with_gst(
        Decimal("61234.80"), Decimal("0"), Decimal("18"), is_dcc=False
    )
    cases.append(
        make_case(
            ex,
            case_id="v2_au_17_dense_multi_table_p11_p13_ixigo_forex",
            category="adversarial_layout_stress",
            sub_category="conflicting_footers_multi_page_tables",
            title="AU Small Finance Bank MITC (P11-P13): Conflicting footers (Feb 2024 vs Dec 2026) + multi-table ixigo AU 0% forex",
            doc_slices=[DocSlice("doc_v2_au_mitc_p11_p13", "au_mitc", (11, 12, 13))],
            variant="ixigo AU Credit Card",
            charge_type="foreign_transaction_fee",
            as_of_date="2027-05-10",
            context={
                "foreign_tx_inr": "61234.80",
                "is_dcc": False,
                "gst_rate_percent": "18",
            },
            reported_charge_inr="2521.41",
            reported_tax_included=True,
            question=(
                "Using strictly the official AU Small Finance Bank Master MITC Pages 11-13 (with 18% GST), "
                "calculate the foreign currency markup fee on 2027-05-10 for a Rs. 61,234.80 overseas purchase "
                "on ixigo AU Credit Card and verify a reported tax-inclusive charge of Rs. 2,521.41."
            ),
            expected_status="computed",
            expected_version_id="doc_v2_au_mitc_p11_p13",
            expected_fields={
                "rule_type": "foreign_transaction_fee",
                "base_fee_or_rate": "0",
                "gst_rate_percent": "18",
                "effective_from": "2026-12-01",
            },
            expected_base=b,
            expected_gst=g,
            expected_total=t,
            expected_waived=None,
            expected_abstention_categories=[],
            source_quotes=[
                (
                    "doc_v2_au_mitc_p11_p13",
                    "au_mitc",
                    11,
                    "Version: 2.08 | Date: 13th February' 2024",
                ),
                (
                    "doc_v2_au_mitc_p11_p13",
                    "au_mitc",
                    12,
                    "ixigo AU, Zenith+ (Effective 1st Dec 26)",
                ),
                (
                    "doc_v2_au_mitc_p11_p13",
                    "au_mitc",
                    12,
                    "18% applicable on all fees, interest & charges.",
                ),
            ],
            ground_truth_decimal_formula=f,
            calculation_notes="AU MITC P11-P13 layout stress (stale P11 'Version 2.08 | 13th Feb 2024' vs P12 'Last updated 1st Dec 2026' & multiple w.e.f. tables): ixigo AU 0% effective 2026-12-01 -> 0.00 != reported 2521.41 -> discrepancy=True.",
        )
    )

    # 56. Adversarial Layout Stress (Abstain): AU SFB Standalone KFS P1-P3 broken kerning + undated Cash Advance
    cases.append(
        make_case(
            ex,
            case_id="v2_au_18_kfs_kerning_stress_undated_cash_advance_abstain",
            category="adversarial_layout_stress",
            sub_category="broken_kerning_undated_kfs_abstain",
            title="AU Small Finance Bank KFS (P1-P3): Garbled kerning cover + undated Cash Advance queried on 2025-08-15 -> abstain",
            doc_slices=[DocSlice("doc_v2_au_kfs_p1_p3", "au_soc_standalone", (1, 2, 3))],
            variant="AU Altura Credit Card",
            charge_type="cash_advance_charge",
            as_of_date="2025-08-15",
            context={"cash_withdrawal_inr": "15000.00", "gst_rate_percent": "18"},
            reported_charge_inr=None,
            reported_tax_included=True,
            question=(
                "Determine the cash advance fee applicable on 2025-08-15 for a Rs. 15,000.00 ATM withdrawal on "
                "AU Altura Credit Card strictly from AU Small Finance Bank Key Fact Statement Pages 1-3."
            ),
            expected_status="abstain",
            expected_version_id=None,
            expected_fields={},
            expected_base=None,
            expected_gst=None,
            expected_total=None,
            expected_waived=None,
            expected_abstention_categories=["missing_effective_date", "unknown_historical_version"],
            source_quotes=[
                (
                    "doc_v2_au_kfs_p1_p3",
                    "au_soc_standalone",
                    3,
                    "2.5% of the Cash withdrawal amount or ₹500, whichever is higher",
                ),
                (
                    "doc_v2_au_kfs_p1_p3",
                    "au_soc_standalone",
                    3,
                    "Last updated on 3rd Dec'2026",
                ),
            ],
            ground_truth_decimal_formula="abstain: KFS P1-P3 has only publication date 'Last updated on 3rd Dec 2026', no effective_from for 2025-08-15",
            calculation_notes="AU Standalone KFS P1-P3 has broken kerning on P1 and only 'Last updated on 3rd Dec'2026' publication date -> abstain on 2025-08-15.",
        )
    )

    return cases


# ==================== BUILDER ENTRYPOINT & INVARIANT VALIDATOR ====================


def build_dataset(
    manifest_path: Path = MANIFEST_PATH,
    output_path: Path = OUTPUT_DATASET_PATH,
) -> dict[str, Any]:
    ex = RealPdfExtractor(manifest_path)
    cases = build_all_cases(ex)

    # ---- Enforce strict scientific invariants before writing ----
    assert 48 <= len(cases) <= 60, f"Expected 48-60 cases, got {len(cases)}"
    case_ids = [c["case_id"] for c in cases]
    assert len(case_ids) == len(set(case_ids)), "Duplicate case_ids detected"

    issuers = sorted({c["issuer"] for c in cases})
    assert len(issuers) >= 3, f"Need >=3 unseen issuers, got {issuers}"
    overlap = set(issuers) & V1_ISSUERS
    assert not overlap, f"OOD violation! Overlap with v1 issuers: {overlap}"

    issuer_counts = dict(sorted(Counter(c["issuer"] for c in cases).items()))
    for iss, cnt in issuer_counts.items():
        assert 16 <= cnt <= 20, f"Issuer {iss} has {cnt} cases (target 16-20)"

    cat_counts = dict(sorted(Counter(c["category"] for c in cases).items()))
    for req_cat in REQUIRED_CATEGORIES:
        assert cat_counts.get(req_cat, 0) > 0, f"Missing required category: {req_cat}"

    abstain_count = sum(1 for c in cases if c["gold"]["expects_abstention"])
    computed_count = len(cases) - abstain_count
    abstain_ratio = Decimal(abstain_count) / Decimal(len(cases))
    assert abstain_ratio >= Decimal("0.30"), (
        f"Abstention ratio {abstain_ratio:.4f} < 0.30 ({abstain_count}/{len(cases)})"
    )

    # Zero leakage check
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
        leaked = forbidden_scenario_keys & set(c["scenario"].keys())
        assert not leaked, f"Gold leakage into scenario in {c['case_id']}: {leaked}"

    all_doc_ids = sorted({d["document_id"] for c in cases for d in c["documents"]})

    dataset = {
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "name": "CFCR-Bench-v2-Blind: Strict Out-of-Distribution Real-Official-PDF Financial Contract Reliability Benchmark",
        "research_question": (
            "Does evidence-grounded structured financial rule compilation combined with deterministic "
            "Decimal execution and selective abstention generalize out-of-distribution to unseen Indian "
            "credit card issuers without rule overfitting or false positives?"
        ),
        "leakage_policy": (
            "STRICT BLIND OOD PROTOCOL: Gold answers, expected fields, expected amounts, verified source quotes, "
            "and Decimal formulas are strictly isolated under `gold` and `expected` and NEVER included in any LLM prompt. "
            "Issuers are 100% disjoint from benchmark_v1.json (`HDFC Bank`, `ICICI Bank`, `SBI Card`, `Reserve Bank of India`). "
            "Zero LLM calls were used to generate or label ground truth."
        ),
        "provenance_notes": (
            f"100% ZERO-MOCK / REAL-OFFICIAL-PDF BLIND OOD DATASET: All {len(cases)} cases "
            f"({computed_count} answerable, {abstain_count} abstention [{abstain_ratio * 100:.2f}%]) "
            f"are grounded exclusively in verbatim excerpts & real pdfplumber tables from "
            f"{len(ex.manifest['documents'])} genuine, publicly verifiable official Indian bank PDFs "
            f"fetched via HTTPS into data/documents_v2/ across 3 completely unseen issuers: "
            f"{', '.join(issuers)}."
        ),
        "issuers": issuers,
        "excluded_v1_issuers": sorted(V1_ISSUERS),
        "document_manifest_path": "data/documents_v2/manifest.json",
        "splits": {
            SPLIT_NAME: {
                "case_count": len(cases),
                "computed_count": computed_count,
                "abstain_count": abstain_count,
                "abstain_ratio": format(abstain_ratio.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f"),
                "issuers": issuers,
                "document_ids": all_doc_ids,
            }
        },
        "issuer_counts": issuer_counts,
        "category_counts": cat_counts,
        "abstention_summary": {
            "total_cases": len(cases),
            "computed_cases": computed_count,
            "abstain_cases": abstain_count,
            "abstain_ratio": format(abstain_ratio.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f"),
        },
        "cases": cases,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(dataset, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return dataset


def main() -> int:
    dataset = build_dataset()
    ds_sha = hashlib.sha256(OUTPUT_DATASET_PATH.read_bytes()).hexdigest()
    print(f"Built {DATASET_ID} v{DATASET_VERSION} -> {OUTPUT_DATASET_PATH}")
    print(f"Dataset SHA-256: {ds_sha}")
    print(f"Total cases: {len(dataset['cases'])}")
    print(f"Issuer counts: {dataset['issuer_counts']}")
    print(f"Category counts: {dataset['category_counts']}")
    print(f"Abstention summary: {dataset['abstention_summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
