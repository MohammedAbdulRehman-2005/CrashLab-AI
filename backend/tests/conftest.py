"""Shared pytest fixtures. Synthetic PDFs are explicitly labeled test_fixture."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


def make_pdf_bytes(
    pages: list[str],
    *,
    table_rows: list[list[str]] | None = None,
    title: str | None = None,
    encrypt_password: str | None = None,
) -> bytes:
    """Create a real multi-page PDF with optional drawn grid table using PyMuPDF."""
    doc = pymupdf.open()
    if title:
        doc.set_metadata({"title": title})
    for idx, text in enumerate(pages):
        page = doc.new_page(width=595, height=842)
        if text:
            page.insert_textbox(pymupdf.Rect(50, 50, 545, 360), text, fontsize=10.5)
        if idx == 0 and table_rows:
            x0, y0 = 50, 390
            col_widths = [210, 140, 140]
            row_h = 28
            for r_i, row in enumerate(table_rows):
                y = y0 + r_i * row_h
                x = x0
                for c_i, cell in enumerate(row):
                    w = col_widths[c_i] if c_i < len(col_widths) else 100
                    rect = pymupdf.Rect(x, y, x + w, y + row_h)
                    page.draw_rect(rect, color=(0, 0, 0), width=0.8)
                    page.insert_textbox(
                        pymupdf.Rect(x + 4, y + 6, x + w - 4, y + row_h - 4),
                        cell,
                        fontsize=9,
                    )
                    x += w
    if encrypt_password:
        return doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw=encrypt_password,
            user_pw=encrypt_password,
        )
    return doc.tobytes()


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    static_dir = tmp_path / "empty_static"
    return Settings(
        crashlab_env="test",
        crashlab_data_dir=data_dir,
        crashlab_static_dir=static_dir,
        GEMINI_API_KEY="",
        GOOGLE_API_KEY="",
        crashlab_enable_playwright=False,
    )


@pytest.fixture()
def client(test_settings: Settings) -> TestClient:
    app = create_app(settings_override=test_settings)
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def sample_contract_pdf() -> bytes:
    """Synthetic Indian credit card MITC test fixture (NOT a real bank rate schedule)."""
    page1 = (
        "TEST FIXTURE - SYNTHETIC CREDIT CARD MITC\n"
        "Issuer: Sample Test Bank\n"
        "Product: Sample Test Card\n"
        "Effective from: 2025-04-01\n"
        "Joining Fee: Rs. 500 plus applicable GST.\n"
        "Renewal Membership Fee: Rs. 500 per annum plus applicable GST.\n"
        "Annual fee waiver applies on annual retail spend of Rs. 100000 or more.\n"
        "Finance charges: 3.50% per month (42.00% per annum) on daily reducing balance.\n"
        "Foreign Currency Markup Fee: 3.50% of transaction value plus GST.\n"
        "Cash Advance Fee: 2.50% of amount withdrawn or Rs. 500 whichever is higher.\n"
        "Goods and Services Tax (GST): 18% applicable on all fees and charges.\n"
    )
    page2 = (
        "Minimum Amount Due (MAD): 5% of total retail balance or Rs. 200 whichever is higher.\n"
        "Cashback: 5% on online spends capped at Rs. 1000 per month.\n"
        "Revision Note: Replaces prior schedule dated 2024-01-01.\n"
    )
    table = [
        ["Statement Balance Slab", "Late Fee (INR)", "Remarks"],
        ["Rs. 0 to Rs. 500", "0", "No fee"],
        ["Rs. 501 to Rs. 5000", "500", "Plus GST"],
        ["Rs. 5001 to Rs. 10000", "750", "Plus GST"],
        ["Above Rs. 10000", "1300", "Plus GST"],
    ]
    return make_pdf_bytes([page1, page2], table_rows=table, title="Synthetic Test MITC v2")
