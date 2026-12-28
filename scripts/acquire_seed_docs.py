"""Acquire real official public Indian credit card MITC/SOC PDFs via CrashLab's safe pipeline.

Usage:
    d:\\crashai\\.venv\\Scripts\\python.exe scripts/acquire_seed_docs.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.config import get_settings
from backend.schemas.evidence import AcquireUrlRequest, DocumentKind

SEED_TARGETS: list[AcquireUrlRequest] = [
    AcquireUrlRequest(
        url="https://www.hdfcbank.com/content/bbp/repositories/7rat/pdf/mitc-in-english.pdf",
        issuer="HDFC Bank",
        product_name="HDFC Personal Credit Cards (Master MITC)",
        variant="General Personal",
        document_kind=DocumentKind.MITC,
    ),
    AcquireUrlRequest(
        url="https://www.icicibank.com/managed-assets/docs/personal/cards/mitc_cc.pdf",
        issuer="ICICI Bank",
        product_name="ICICI Credit Cards (Master MITC)",
        variant="General Personal",
        document_kind=DocumentKind.MITC,
    ),
    AcquireUrlRequest(
        url="https://www.sbicard.com/en/most-important-terms-and-conditions.page",
        issuer="SBI Card",
        product_name="SBI Card (MITC Portal)",
        variant="Portal Discovery",
        document_kind=DocumentKind.MITC,
        prefer_playwright=False,
        follow_first_pdf_link=True,
    ),
    AcquireUrlRequest(
        url="https://www.axisbank.com/mitnc",
        issuer="Axis Bank",
        product_name="Axis Bank Credit Cards (MITC Portal)",
        variant="Portal Discovery",
        document_kind=DocumentKind.MITC,
        prefer_playwright=False,
        follow_first_pdf_link=True,
    ),
]


async def main() -> int:
    settings = get_settings()
    settings.ensure_dirs()
    registry = ContractRegistry(settings.registry_db_path)
    service = EvidenceAcquisitionService(settings, registry)
    results = []
    for req in SEED_TARGETS:
        try:
            resp = await service.acquire_from_url(req)
            results.append(
                {
                    "url": req.url,
                    "issuer": req.issuer,
                    "status": resp.status,
                    "method": resp.acquisition_method_used.value if resp.acquisition_method_used else None,
                    "document_id": resp.document.document_id if resp.document else None,
                    "sha256": resp.document.document_sha256 if resp.document else None,
                    "page_count": resp.document.page_count if resp.document else None,
                    "discovered_link_count": len(resp.discovered_links),
                    "message": resp.message,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "url": req.url,
                    "issuer": req.issuer,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
