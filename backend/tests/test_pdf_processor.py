"""Tests for PDF text extraction, real PNG page rendering, and table extraction."""

from __future__ import annotations

from pathlib import Path

from backend.acquisition.pdf_processor import extract_pdf_evidence
from backend.tests.conftest import make_pdf_bytes


def test_pdf_text_png_and_table_extraction(tmp_path: Path, sample_contract_pdf: bytes) -> None:
    pages = extract_pdf_evidence(
        sample_contract_pdf,
        document_id="doc_test",
        pages_dir=tmp_path / "pages",
        render_dpi=96,
    )
    assert len(pages) == 2
    assert pages[0].has_text_layer is True
    assert "Joining Fee: Rs. 500" in pages[0].text
    assert pages[0].rendered_image_path is not None
    img_path = Path(pages[0].rendered_image_path)
    assert img_path.exists()
    assert img_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert pages[0].image_width and pages[0].image_height

    # Verify table row/column preservation via pdfplumber
    assert len(pages[0].tables) >= 1
    rows_flat = [r for t in pages[0].tables for r in t.rows]
    assert any("5001" in r[0] and "750" in r[1] for r in rows_flat if len(r) >= 2)


def test_blank_scanned_like_pdf_marks_no_text_layer(tmp_path: Path) -> None:
    blank_pdf = make_pdf_bytes([""])
    pages = extract_pdf_evidence(
        blank_pdf,
        document_id="doc_blank",
        pages_dir=tmp_path / "pages",
        render_dpi=72,
    )
    assert len(pages) == 1
    assert pages[0].has_text_layer is False
    assert pages[0].char_count == 0
    assert pages[0].rendered_image_path is not None
