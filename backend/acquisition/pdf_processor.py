"""PDF text extraction, bounded PNG page rendering, and table row/column + bbox capture."""

from __future__ import annotations

import io
import os
import uuid
from pathlib import Path

import pdfplumber
import pymupdf

from backend.acquisition.cropper import build_crop_image_url
from backend.schemas.evidence import PageEvidence, TableEvidence


def _clean_cell(val: object) -> str:
    if val is None:
        return ""
    return " ".join(str(val).split())


def extract_pdf_evidence(
    pdf_bytes: bytes,
    *,
    document_id: str,
    pages_dir: Path,
    render_dpi: int = 144,
    max_render_pixels: int = 12_000_000,
    max_pages: int = 60,
    render_images: bool = True,
) -> list[PageEvidence]:
    """Extract per-page text (PyMuPDF), tables + exact bboxes (pdfplumber), and real PNG renders."""
    doc_pages_dir = pages_dir / document_id
    if render_images:
        doc_pages_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract tables + exact bounding boxes using pdfplumber find_tables()
    tables_by_page: dict[int, list[TableEvidence]] = {}
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as plumbed:
        for idx, page in enumerate(plumbed.pages[:max_pages], start=1):
            found_tables = page.find_tables() or []
            extracted_tables: list[TableEvidence] = []
            for t_idx, tbl in enumerate(found_tables):
                raw_table = tbl.extract() or []
                cleaned_rows = [
                    [_clean_cell(cell) for cell in row]
                    for row in raw_table
                    if row and any(_clean_cell(c) for c in row)
                ]
                if not cleaned_rows:
                    continue
                headers = cleaned_rows[0]
                body_rows = cleaned_rows[1:] if len(cleaned_rows) > 1 else []
                raw_bbox = getattr(tbl, "bbox", None)
                bbox_tuple: tuple[float, float, float, float] | None = None
                if raw_bbox is not None and len(raw_bbox) == 4:
                    bbox_tuple = (
                        round(float(raw_bbox[0]), 2),
                        round(float(raw_bbox[1]), 2),
                        round(float(raw_bbox[2]), 2),
                        round(float(raw_bbox[3]), 2),
                    )
                crop_url = build_crop_image_url(
                    document_id,
                    idx,
                    bbox=bbox_tuple,
                    table_index=None if bbox_tuple is not None else t_idx,
                )
                extracted_tables.append(
                    TableEvidence(
                        table_id=f"{document_id}_p{idx:03d}_t{t_idx:02d}",
                        page_number=idx,
                        table_index=t_idx,
                        headers=headers,
                        rows=body_rows,
                        bbox=bbox_tuple,
                        crop_image_url=crop_url,
                    )
                )
            tables_by_page[idx] = extracted_tables

    # 2. Extract page text and render real PNG images using PyMuPDF
    pages: list[PageEvidence] = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as fitz_doc:
        for idx in range(min(len(fitz_doc), max_pages)):
            page_num = idx + 1
            page = fitz_doc[idx]
            text = page.get_text("text") or ""
            rendered_rel: str | None = None
            img_w: int | None = None
            img_h: int | None = None

            if render_images:
                rect = page.rect
                scale = render_dpi / 72.0
                est_w = max(1.0, rect.width * scale)
                est_h = max(1.0, rect.height * scale)
                est_pixels = est_w * est_h
                if est_pixels > max_render_pixels:
                    shrink = (max_render_pixels / est_pixels) ** 0.5
                    scale = scale * shrink
                matrix = pymupdf.Matrix(scale, scale)
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                out_path = doc_pages_dir / f"page_{page_num:03d}.png"
                pix.save(str(out_path))
                rendered_rel = out_path.as_posix()
                img_w = pix.width
                img_h = pix.height

            pages.append(
                PageEvidence(
                    evidence_id=f"{document_id}_p{page_num:03d}",
                    document_id=document_id,
                    page_number=page_num,
                    text=text,
                    char_count=len(text.strip()),
                    has_text_layer=len(text.strip()) > 0,
                    rendered_image_path=rendered_rel,
                    image_width=img_w,
                    image_height=img_h,
                    tables=tables_by_page.get(page_num, []),
                )
            )

    return pages


def render_single_page_png(
    pdf_bytes: bytes,
    *,
    page_number: int,
    out_path: Path,
    render_dpi: int = 144,
    max_render_pixels: int = 12_000_000,
) -> tuple[int, int]:
    """Lazily render and atomically cache a single 1-indexed PDF page as a bounded PNG."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as fitz_doc:
        if page_number < 1 or page_number > len(fitz_doc):
            raise ValueError(f"Page {page_number} out of range (1..{len(fitz_doc)}).")
        page = fitz_doc[page_number - 1]
        rect = page.rect
        scale = render_dpi / 72.0
        est_w = max(1.0, rect.width * scale)
        est_h = max(1.0, rect.height * scale)
        est_pixels = est_w * est_h
        if est_pixels > max_render_pixels:
            shrink = (max_render_pixels / est_pixels) ** 0.5
            scale = scale * shrink
        matrix = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix, alpha=False)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.parent / f".{out_path.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            pix.save(str(tmp_path), output="png")
            os.replace(str(tmp_path), str(out_path))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return pix.width, pix.height
