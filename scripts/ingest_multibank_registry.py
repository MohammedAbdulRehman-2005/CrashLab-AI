"""Ingest genuine official multi-bank Credit & Debit card PDFs and compile live Gemini Helium rules.

Idempotent and non-destructive:
- Existing documents (matched by SHA-256) are NEVER overwritten (preserving FK-linked reports).
- Every newly ingested PDF is verified `%PDF-`, SHA-256 content-addressed in `data/documents/`,
  stored with portable POSIX relative paths (`data/documents/<sha>.pdf`), and tagged
  `provenance=live_official_fetch`.
- Compiles targeted fee schedule pages via real Google Gen AI Interactions API (`gemini-helium`,
  `v1`, `store=False`) and verifies every extracted quote against the full registered PDF text.
- Runs `PRAGMA wal_checkpoint(TRUNCATE);` on `data/registry.db` before exiting.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.acquisition.httpx_fetcher import safe_httpx_fetch
from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.compiler.pipeline import compile_from_envelope
from backend.config import get_settings
from backend.gemini.extractor import GeminiContractExtractor
from backend.schemas.common import AcquisitionMethod, CardType, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind, DocumentRecord


@dataclass(frozen=True)
class OfficialPdfSpec:
    key: str
    issuer: str
    product_name: str
    variant: str | None
    card_type: CardType
    document_kind: DocumentKind
    source_url: str
    source_mode: Literal["local_v2", "live_httpx"]
    local_v2_path: str | None = None
    expected_sha256: str | None = None
    compile_pages: tuple[int, ...] = ()
    include_pdf_bytes: bool = False


NEW_OFFICIAL_PDFS: tuple[OfficialPdfSpec, ...] = (
    # --- Multi-bank Official Credit Card PDFs ---
    OfficialPdfSpec(
        key="axis_sosc",
        issuer="Axis Bank",
        product_name="Axis Bank Credit Cards (Key Fact Sheet / Schedule of Charges)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        source_url="https://www.axis.bank.in/docs/default-source/default-document-library/credit-card/sosc-credit-cards.pdf",
        source_mode="local_v2",
        local_v2_path="data/documents_v2/8bf05569166accafa2b8f8b987050bbeadd09cf27dd199acd0c8f51c56163ddd.pdf",
        expected_sha256="8bf05569166accafa2b8f8b987050bbeadd09cf27dd199acd0c8f51c56163ddd",
        compile_pages=(1, 2),
        include_pdf_bytes=False,
    ),
    OfficialPdfSpec(
        key="axis_flipkart_tnc",
        issuer="Axis Bank",
        product_name="Flipkart Axis Bank Credit Card",
        variant="Flipkart",
        card_type="credit",
        document_kind=DocumentKind.REVISION_NOTICE,
        source_url="https://www.axis.bank.in/docs/default-source/default-document-library/terms-and-conditions-flipkart-axis-bank-credit-card.pdf",
        source_mode="local_v2",
        local_v2_path="data/documents_v2/c192cebe5dd57be5841f382d40e13289c117dc67bb6bf88a7fc3364e258c4f5a.pdf",
        expected_sha256="c192cebe5dd57be5841f382d40e13289c117dc67bb6bf88a7fc3364e258c4f5a",
        compile_pages=(1, 2),
        include_pdf_bytes=True,
    ),
    OfficialPdfSpec(
        key="sc_csd_mitc",
        issuer="Standard Chartered Bank India",
        product_name="Standard Chartered Credit Cards (Master MITC & Tariff of Charges)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.MITC,
        source_url="https://av.sc.com/in/content/docs/my-sc-estatement-csd-mitc.pdf",
        source_mode="local_v2",
        local_v2_path="data/documents_v2/701d3b6171b1466519af5abacd8407d00787643f4198632f0538f944308d0b60.pdf",
        expected_sha256="701d3b6171b1466519af5abacd8407d00787643f4198632f0538f944308d0b60",
        compile_pages=(1, 2, 5, 6),
        include_pdf_bytes=False,
    ),
    OfficialPdfSpec(
        key="au_soc_standalone",
        issuer="AU Small Finance Bank",
        product_name="AU Small Finance Bank Retail Credit Cards (Schedule of Charges)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        source_url="https://www.au.bank.in/pdf/credit-card/Schedule-of-Charges-CC.pdf",
        source_mode="local_v2",
        local_v2_path="data/documents_v2/07b4a72e30f99d87de8333a051e05ea55a0bdc34b5e1f04a4721759c295b3f37.pdf",
        expected_sha256="07b4a72e30f99d87de8333a051e05ea55a0bdc34b5e1f04a4721759c295b3f37",
        compile_pages=(2, 3, 4, 5),
        include_pdf_bytes=False,
    ),
    OfficialPdfSpec(
        key="kotak_kfs_league",
        issuer="Kotak Mahindra Bank",
        product_name="Kotak Mahindra Bank Credit Cards (Key Fact Statement)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.KEY_FACT_STATEMENT,
        source_url="https://www.kotak.bank.in/content/dam/Kotak/files/key-fact-statement/key-fact-statement-kfs-league-platinum.pdf",
        source_mode="live_httpx",
        compile_pages=(1,),
        include_pdf_bytes=True,
    ),
    OfficialPdfSpec(
        key="idfc_mitc",
        issuer="IDFC FIRST Bank",
        product_name="IDFC FIRST Bank Credit Cards (Master MITC)",
        variant=None,
        card_type="credit",
        document_kind=DocumentKind.MITC,
        source_url="https://www.idfcfirst.bank.in/MITC.pdf",
        source_mode="live_httpx",
        compile_pages=(3, 4, 6, 8, 12, 15),
        include_pdf_bytes=False,
    ),
    # --- Official Indian Debit Card Schedules ---
    OfficialPdfSpec(
        key="hdfc_debit_soc",
        issuer="HDFC Bank",
        product_name="HDFC Bank Debit Cards (Schedule of Fees & Charges)",
        variant=None,
        card_type="debit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        source_url="https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/personal-banking/discover-products/cards/debit-cards/membership-kit/pdfs/soc.pdf",
        source_mode="live_httpx",
        compile_pages=(1, 2, 3),
        include_pdf_bytes=True,
    ),
    OfficialPdfSpec(
        key="axis_debit_soc",
        issuer="Axis Bank",
        product_name="Axis Bank Debit Cards (Schedule of Fees & Charges)",
        variant=None,
        card_type="debit",
        document_kind=DocumentKind.SCHEDULE_OF_CHARGES,
        source_url="https://www.axis.bank.in/docs/default-source/default-document-library/cards/fees-and-charges-for-debit-card.pdf",
        source_mode="live_httpx",
        compile_pages=(1, 2, 3),
        include_pdf_bytes=True,
    ),
)

# Existing Master MITC / KFS documents in `data/registry.db` to compile if they lack reports.
EXISTING_DOC_COMPILE_TARGETS: dict[str, tuple[tuple[int, ...], bool]] = {
    # HDFC Master MITC: Page 10 (Finance 3.75%/45% w.e.f 1 Aug 24), Page 13 (Late Payment Slabs
    # w.e.f 1 Aug 24), Page 36 (GST @ 18% on interest & late payment charges w.e.f 1 Oct 25).
    "doc_b8e7729995fc_34eef3": ((10, 13, 36), False),
    # SBI Card KFS: Pages 7-9 (Interest/Late fee/Forex/Cash advance + Page 9 Applicable Taxes w.e.f 1 Jul 2017)
    "doc_77bbcbd6703c_8bbfbc": ((7, 8, 9), False),
    # ICICI Bank Master MITC: Pages 10-13 (Forex/Cash advance/Late payment fees)
    "doc_036ce3493aad_b5e84f": ((10, 11, 12, 13), False),
}


async def _load_spec_bytes(spec: OfficialPdfSpec, settings) -> tuple[bytes, str, list[str]]:
    if spec.source_mode == "local_v2":
        assert spec.local_v2_path is not None
        pdf_path = REPO_ROOT / spec.local_v2_path
        data = pdf_path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if spec.expected_sha256 and sha != spec.expected_sha256:
            raise ValueError(
                f"SHA-256 mismatch for {spec.key}: expected {spec.expected_sha256}, got {sha}"
            )
        return data, spec.source_url, [spec.source_url]

    fetched = await safe_httpx_fetch(
        spec.source_url,
        allowed_domains=settings.allowed_issuer_domains,
        max_bytes=settings.crashlab_max_pdf_bytes,
        timeout_seconds=max(30, settings.crashlab_fetch_timeout_seconds),
        max_redirects=settings.crashlab_max_redirects,
    )
    if not fetched.body.startswith(b"%PDF-"):
        raise ValueError(f"Live URL for {spec.key} did not return a PDF header.")
    return fetched.body, fetched.final_url, fetched.redirect_chain


def _compile_target(
    doc: DocumentRecord,
    page_numbers: tuple[int, ...],
    include_pdf_bytes: bool,
    registry: ContractRegistry,
    extractor: GeminiContractExtractor,
) -> None:
    all_pages = registry.get_pages(doc.document_id)
    selected_pages = (
        [p for p in all_pages if p.page_number in set(page_numbers)]
        if page_numbers
        else all_pages
    )
    if not selected_pages:
        selected_pages = all_pages

    t0 = time.perf_counter()
    extraction = extractor.extract(
        doc,
        selected_pages,
        include_pdf_bytes=include_pdf_bytes,
    )
    report = compile_from_envelope(
        extraction.envelope,
        doc,
        all_pages,
        origin=RuleOrigin.LIVE_GEMINI_EXTRACTED,
        model_id=extraction.model_id,
        api_version=extraction.api_version,
        registry=registry,
    )
    dt = time.perf_counter() - t0
    print(
        f"  [COMPILED] {doc.document_id} ({doc.issuer} | {doc.card_type}) in {dt:.1f}s -> "
        f"{report.report_id} counts={report.summary_counts} eff_from={report.document_effective_from}"
    )


def _checkpoint_and_audit_db(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        bad_docs: list[tuple[str, str]] = []
        for doc_id, rec_json in conn.execute("SELECT document_id, record_json FROM documents").fetchall():
            fp = str(json.loads(rec_json).get("file_path") or "")
            if "\\" in fp or ":" in fp:
                bad_docs.append((doc_id, fp))
        bad_pages: list[tuple[str, str]] = []
        for ev_id, p_json in conn.execute("SELECT evidence_id, page_json FROM pages").fetchall():
            rip = json.loads(p_json).get("rendered_image_path")
            if rip and ("\\" in str(rip) or ":" in str(rip)):
                bad_pages.append((ev_id, str(rip)))
    if bad_docs or bad_pages:
        raise RuntimeError(
            f"Non-portable Windows path found in registry.db: docs={bad_docs}, pages={bad_pages}"
        )
    print("[DB AUDIT] PRAGMA wal_checkpoint(TRUNCATE) OK; 0 Windows/absolute paths in registry.db.")


async def run_ingestion(*, skip_compile: bool = False, recompile_ids: set[str] | None = None) -> None:
    settings = get_settings()
    settings.ensure_dirs()
    registry = ContractRegistry(settings.registry_db_path)
    acq = EvidenceAcquisitionService(settings, registry)
    extractor = GeminiContractExtractor(settings)
    recompile_ids = recompile_ids or set()

    existing_by_sha: dict[str, DocumentRecord] = {
        d.document_sha256: d for d in registry.list_documents()
    }

    compile_queue: list[tuple[DocumentRecord, tuple[int, ...], bool]] = []

    # 1. Ingest new official PDFs idempotently
    for spec in NEW_OFFICIAL_PDFS:
        pdf_bytes, final_url, redirect_chain = await _load_spec_bytes(spec, settings)
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        existing = existing_by_sha.get(sha)
        if existing is not None:
            print(
                f"[EXISTS]   {spec.key:<18} -> {existing.document_id} "
                f"({existing.issuer} | {existing.card_type} | {existing.page_count}p | sha={sha[:12]})"
            )
            doc = existing
        else:
            doc, pages = acq.ingest_pdf_bytes(
                pdf_bytes,
                issuer=spec.issuer,
                product_name=spec.product_name,
                variant=spec.variant,
                card_type=spec.card_type,
                document_kind=spec.document_kind,
                source_url=final_url,
                redirect_chain=redirect_chain,
                acquisition_method=AcquisitionMethod.HTTPX,
                provenance=ProvenanceKind.LIVE_OFFICIAL_FETCH,
                filename=f"{spec.key}.pdf",
                title_override=spec.product_name,
                render_images=False,
            )
            existing_by_sha[sha] = doc
            print(
                f"[INGESTED] {spec.key:<18} -> {doc.document_id} "
                f"({doc.issuer} | {doc.card_type} | {len(pages)}p | sha={sha[:12]} | path={doc.file_path})"
            )

        if not skip_compile:
            reps = registry.list_reports(doc.document_id)
            if not reps or doc.document_id in recompile_ids or spec.key in recompile_ids:
                compile_queue.append((doc, spec.compile_pages, spec.include_pdf_bytes))

    # 2. Queue existing Master MITCs / KFS lacking reports
    if not skip_compile:
        for doc_id, (page_nums, inc_pdf) in EXISTING_DOC_COMPILE_TARGETS.items():
            doc = registry.get_document(doc_id)
            if doc is None:
                continue
            reps = registry.list_reports(doc_id)
            if not reps or doc_id in recompile_ids:
                compile_queue.append((doc, page_nums, inc_pdf))

    # 3. Compile queued documents via live Gemini Helium
    if compile_queue:
        print(f"\n=== Compiling {len(compile_queue)} official document(s) via live gemini-helium ===")
        for doc, page_nums, inc_pdf in compile_queue:
            try:
                _compile_target(doc, page_nums, inc_pdf, registry, extractor)
            except Exception as exc:
                print(f"  [ERROR] Failed compiling {doc.document_id} ({doc.issuer}): {exc}")

    # 4. Checkpoint WAL and audit portable POSIX paths
    _checkpoint_and_audit_db(settings.registry_db_path)

    # 5. Summary dump
    docs = registry.list_documents()
    print(f"\n=== FINAL REGISTRY SUMMARY ({len(docs)} documents) ===")
    summary_rows = []
    for d in docs:
        reps = registry.list_reports(d.document_id)
        best = reps[0] if reps else None
        counts = best.summary_counts if best else {}
        summary_rows.append(
            {
                "document_id": d.document_id,
                "issuer": d.issuer,
                "card_type": d.card_type,
                "product_name": d.product_name,
                "variant": d.variant,
                "document_kind": d.document_kind.value,
                "pages": d.page_count,
                "sha256": d.document_sha256,
                "report_id": best.report_id if best else None,
                "summary_counts": counts,
            }
        )
        print(
            f"  {d.document_id} | {d.card_type:<6} | {d.issuer:<30} | {d.page_count:>2}p | "
            f"sha={d.document_sha256[:12]} | counts={counts}"
        )
    print(f"TOTAL_DOCS={len(summary_rows)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest multi-bank official Credit & Debit PDFs.")
    parser.add_argument("--skip-compile", action="store_true", help="Ingest PDFs only without Gemini extraction.")
    parser.add_argument(
        "--recompile",
        nargs="*",
        default=[],
        help="Optional document_ids or spec keys to force recompile even if a report exists.",
    )
    args = parser.parse_args()
    asyncio.run(run_ingestion(skip_compile=args.skip_compile, recompile_ids=set(args.recompile)))


if __name__ == "__main__":
    main()
