"""Real PyMuPDF & pdfplumber bounding-box evidence locator and tight PNG cropper.

Locates exact clause quotations (`page.search_for` + multi-word anchor + token-sequence
fallback on `page.get_text("words")`) and table bounding boxes (`pdfplumber` `find_tables`),
renders padded, subtly highlighted cropped PNGs directly from registered PDF bytes on disk,
and caches crops safely under `data/pages/<document_id>/crops/` with strict path guards.
Explicit-bbox cache hits return immediately without re-reading the PDF or opening PyMuPDF.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import pdfplumber
import pymupdf

from backend.config import Settings
from backend.schemas.evidence import DocumentRecord, TableEvidence
from backend.security.file_guard import FileValidationError, resolve_safe_document_path

_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_MAX_CROP_PIXELS = 4_000_000
_DEFAULT_CROP_DPI = 180
_DEFAULT_PAD_PT = 14.0
APPROXIMATE_MATCH_STRATEGIES = frozenset({"pymupdf_start_phrase", "pymupdf_word_prefix"})


def is_approximate_match_strategy(strategy: str | None) -> bool:
    return strategy in APPROXIMATE_MATCH_STRATEGIES


@dataclass(frozen=True)
class LocatedRegion:
    found: bool
    bbox: tuple[float, float, float, float] | None
    page_width: float
    page_height: float
    match_strategy: str | None = None
    is_approximate_match: bool = False


def _normalize_text(text: str) -> str:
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


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(_normalize_text(text).lower())


def _union_rects(rects: list[pymupdf.Rect]) -> pymupdf.Rect:
    merged = pymupdf.Rect(rects[0])
    for r in rects[1:]:
        merged.include_rect(r)
    return merged


def _cluster_search_hits(
    hits: list[pymupdf.Rect], *, max_vertical_span: float
) -> pymupdf.Rect | None:
    """Group search hits into vertically contiguous clusters and return the richest cluster.

    Avoids multi-column pitfalls where a trailing overflow row at the top of the right column
    (smaller y0) would otherwise eclipse a much larger table at the bottom of the left column.
    """
    if not hits:
        return None
    sorted_hits = sorted(hits, key=lambda r: (round(r.y0, 1), round(r.x0, 1)))
    clusters: list[list[pymupdf.Rect]] = []
    for r in sorted_hits:
        placed = False
        for cl in clusters:
            if r.y1 - cl[0].y0 <= max_vertical_span:
                cl.append(r)
                placed = True
                break
        if not placed:
            clusters.append([r])

    def _cluster_score(cl: list[pymupdf.Rect]) -> tuple[int, float]:
        area = sum(max(1.0, item.width * item.height) for item in cl)
        return (len(cl), area)

    best_cluster = max(clusters, key=_cluster_score)
    return _union_rects(best_cluster)


def _rect_token_coverage(page: pymupdf.Page, rect: pymupdf.Rect, q_tokens: list[str]) -> float:
    """Fraction of normalized quote tokens present inside `rect` (padded slightly for clipping)."""
    if not q_tokens:
        return 1.0
    pad_rect = pymupdf.Rect(rect.x0 - 2.0, rect.y0 - 2.0, rect.x1 + 2.0, rect.y1 + 2.0)
    clipped_tokens = set(_tokenize(page.get_text("text", clip=pad_rect) or ""))
    if not clipped_tokens:
        return 0.0
    matched = sum(1 for tok in q_tokens if tok in clipped_tokens)
    return matched / len(q_tokens)


def _search_quote_on_page(page: pymupdf.Page, quote: str) -> tuple[pymupdf.Rect | None, str | None]:
    raw = quote.strip()
    if not raw:
        return None, None

    page_h = float(page.rect.height)
    max_span = max(140.0, page_h * 0.45)
    flags = pymupdf.TEXT_DEHYPHENATE
    norm = _normalize_text(raw)
    q_tokens = _tokenize(norm)
    min_cov = 0.35 if len(q_tokens) >= 6 else 0.0

    # 1. Exact PyMuPDF search_for
    hits = page.search_for(raw, flags=flags)
    if hits:
        rect = _cluster_search_hits(hits, max_vertical_span=max_span)
        if rect is not None and _rect_token_coverage(page, rect, q_tokens) >= min_cov:
            return rect, "pymupdf_exact"

    # 2. Normalized whitespace/punctuation search_for
    if norm and norm != raw:
        hits = page.search_for(norm, flags=flags)
        if hits:
            rect = _cluster_search_hits(hits, max_vertical_span=max_span)
            if rect is not None and _rect_token_coverage(page, rect, q_tokens) >= min_cov:
                return rect, "pymupdf_normalized"

    # 3. Multi-word phrase anchor search (start + end phrases)
    words_raw = norm.split()
    if len(words_raw) >= 4:
        win = min(6, max(3, len(words_raw) // 2))
        start_phrase = " ".join(words_raw[:win])
        end_phrase = " ".join(words_raw[-win:])
        start_hits = page.search_for(start_phrase, flags=flags)
        end_hits = page.search_for(end_phrase, flags=flags)
        if start_hits and end_hits:
            best_pair: tuple[float, pymupdf.Rect] | None = None
            for sh in start_hits:
                for eh in end_hits:
                    if eh.y1 >= sh.y0 - 4.0 and (eh.y1 - sh.y0) <= max_span:
                        merged = _union_rects([sh, eh])
                        if len(words_raw) >= 10:
                            mid_idx = len(words_raw) // 2
                            mid_phrase = " ".join(words_raw[max(0, mid_idx - 2) : mid_idx + 3])
                            for mh in page.search_for(mid_phrase, flags=flags):
                                if sh.y0 - 4.0 <= mh.y0 <= eh.y1 + 4.0:
                                    merged.include_rect(mh)
                        span_cost = merged.height
                        if best_pair is None or span_cost < best_pair[0]:
                            best_pair = (span_cost, merged)
            if best_pair is not None:
                return best_pair[1], "pymupdf_phrase_anchors"

        # Single start-phrase hit fallback (approximate)
        if start_hits:
            rect = _cluster_search_hits(start_hits, max_vertical_span=max_span)
            if rect is not None:
                return rect, "pymupdf_start_phrase"

    # 4. Normalized token-subsequence search over PyMuPDF word boxes
    if len(q_tokens) >= 2:
        page_words = page.get_text("words")
        flat_tokens: list[tuple[str, pymupdf.Rect]] = []
        for w in page_words:
            w_rect = pymupdf.Rect(float(w[0]), float(w[1]), float(w[2]), float(w[3]))
            for tok in _TOKEN_RE.findall(_normalize_text(str(w[4])).lower()):
                flat_tokens.append((tok, w_rect))

        q_len = len(q_tokens)
        n_len = len(flat_tokens)
        if q_len <= n_len:
            for i in range(n_len - q_len + 1):
                if all(flat_tokens[i + j][0] == q_tokens[j] for j in range(q_len)):
                    rects = [flat_tokens[i + j][1] for j in range(q_len)]
                    merged = _cluster_search_hits(rects, max_vertical_span=max(max_span, page_h * 0.65))
                    if merged is not None:
                        return merged, "pymupdf_word_sequence"

        # Best prefix sub-window (approximate)
        sub_len = min(8, q_len)
        if sub_len >= 3 and sub_len <= n_len:
            sub_tokens = q_tokens[:sub_len]
            for i in range(n_len - sub_len + 1):
                if all(flat_tokens[i + j][0] == sub_tokens[j] for j in range(sub_len)):
                    rects = [flat_tokens[i + j][1] for j in range(sub_len)]
                    return _union_rects(rects), "pymupdf_word_prefix"

    return None, None


_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ZERO_FEE_WORDS = frozenset({"nil", "free", "none", "waived", "zero", "0"})


def _canonical_num(raw: str | None) -> str | None:
    """Normalize a numeric string by removing commas and trailing .00 decimals."""
    if raw is None:
        return None
    cleaned = raw.strip().replace(",", "")
    if not cleaned:
        return None
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned or "0"


def _extract_canonical_nums(text: str) -> set[str]:
    nums: set[str] = set()
    for m in _NUM_TOKEN_RE.findall(text):
        c = _canonical_num(m)
        if c is not None:
            nums.add(c)
    return nums


def _extract_visual_rows(page: pymupdf.Page) -> list[list[tuple[pymupdf.Rect, str]]]:
    """Group page text lines into horizontal rows sorted top-to-bottom, left-to-right."""
    raw_lines: list[tuple[pymupdf.Rect, str]] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            txt = _normalize_text("".join(s.get("text", "") for s in line.get("spans", [])))
            if txt:
                bb = line["bbox"]
                raw_lines.append((pymupdf.Rect(float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])), txt))
    raw_lines.sort(key=lambda item: (round((item[0].y0 + item[0].y1) / 2.0, 1), round(item[0].x0, 1)))

    rows: list[list[tuple[pymupdf.Rect, str]]] = []
    for rect, txt in raw_lines:
        y_mid = (rect.y0 + rect.y1) / 2.0
        if rows:
            prev_mid = sum((r.y0 + r.y1) / 2.0 for r, _ in rows[-1]) / len(rows[-1])
            if abs(y_mid - prev_mid) <= 5.0:
                rows[-1].append((rect, txt))
                continue
        rows.append([(rect, txt)])

    for row in rows:
        row.sort(key=lambda item: item[0].x0)
    return rows


def _row_matches_slab_targets(
    text: str,
    *,
    min_aliases: set[str],
    max_tok: str | None,
    fee_tok: str | None,
    pct_tok: str | None,
    free_tx_tok: str | None,
) -> tuple[int, int]:
    """Return (required_hits, required_total) scoring how well `text` matches the slab/tier."""
    nums = _extract_canonical_nums(text)
    words = set(_tokenize(text))
    hits = 0
    total = 0

    if min_aliases:
        total += 1
        if nums & min_aliases:
            hits += 1
    if max_tok is not None:
        total += 1
        if max_tok in nums:
            hits += 1
    if fee_tok is not None:
        total += 1
        if fee_tok == "0":
            if (words & _ZERO_FEE_WORDS) or ("0" in nums):
                hits += 1
        elif fee_tok in nums:
            hits += 1
    if pct_tok is not None:
        total += 1
        if pct_tok in nums:
            hits += 1
    if free_tx_tok is not None:
        total += 1
        if free_tx_tok in nums:
            hits += 1
    return hits, total


def locate_matched_slab_or_table_region(
    pdf_bytes: bytes,
    page_number: int,
    *,
    quote: str | None = None,
    slab_min: str | None = None,
    slab_max: str | None = None,
    fee_amount: str | None = None,
    fee_percent: str | None = None,
    free_tx_limit: int | None = None,
    table_index: int | None = None,
    stored_tables: list[TableEvidence] | None = None,
) -> LocatedRegion:
    """Locate the exact PDF table row matching an evaluated slab/tier, or fall back to full table.

    100% issuer-agnostic: normalizes Indian/international comma formatting (`10,001`, `1,00,000`,
    `₹900/-`, `Nil`) and isolates the tightest row slice covering the matched bounds + fee so
    adjacent columns or other slab tiers are never mistakenly highlighted.
    """
    min_tok = _canonical_num(slab_min)
    max_tok = _canonical_num(slab_max)
    fee_tok = _canonical_num(fee_amount)
    pct_tok = _canonical_num(fee_percent)
    free_tx_tok = str(free_tx_limit) if free_tx_limit is not None else None

    min_aliases: set[str] = set()
    if min_tok is not None:
        if min_tok == "0" and max_tok is not None:
            # Lower-most slab ("Less than equal to ₹100" / "Up to ₹500") often omits literal "0"
            pass
        else:
            min_aliases.add(min_tok)
            if max_tok is None and min_tok.isdigit() and int(min_tok) > 1:
                # Open-ended slabs like "More than ₹50,000" have slab_min="50001"
                min_aliases.add(str(int(min_tok) - 1))

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        if page_number < 1 or page_number > len(doc):
            raise ValueError(f"Page {page_number} out of range (1..{len(doc)}).")
        page = doc[page_number - 1]
        pw, ph = float(page.rect.width), float(page.rect.height)

        quote_rect: pymupdf.Rect | None = None
        if quote:
            quote_rect, _ = _search_quote_on_page(page, quote)

        rows = _extract_visual_rows(page)
        # Candidate slices: minimal contiguous sub-slices [i..j] within each visual row,
        # plus 2-row wrapped pairs whose vertical gap <= 18pt (for wrapped table cells).
        best_match: tuple[tuple[int, int, float, float], pymupdf.Rect] | None = None

        def _consider_items(items: list[tuple[pymupdf.Rect, str]]) -> None:
            nonlocal best_match
            n = len(items)
            for i in range(n):
                for j in range(i, min(n, i + 5)):
                    sub = items[i : j + 1]
                    joined = " ".join(t for _, t in sub)
                    hits, total = _row_matches_slab_targets(
                        joined,
                        min_aliases=min_aliases,
                        max_tok=max_tok,
                        fee_tok=fee_tok,
                        pct_tok=pct_tok,
                        free_tx_tok=free_tx_tok,
                    )
                    if total == 0 or hits < total:
                        continue
                    rect = _union_rects([r for r, _ in sub])
                    # Reject accidental merges spanning unrelated half-page columns of prose
                    if rect.height > 48.0:
                        continue
                    near_quote = 1 if (quote_rect is not None and rect.intersects(quote_rect + (-24, -24, 24, 24))) else 0
                    # Maximize (hits, near_quote), minimize (extra_chars, rect.width)
                    score = (hits, near_quote, -float(len(joined)), -float(rect.width))
                    if best_match is None or score > best_match[0]:
                        best_match = (score, rect)

        for idx, row in enumerate(rows):
            _consider_items(row)
            if idx + 1 < len(rows):
                y_gap = rows[idx + 1][0][0].y0 - row[0][0].y1
                if 0.0 <= y_gap <= 18.0:
                    # Only pair lines in the same horizontal half/column band
                    for r1, t1 in row:
                        nearby_next = [
                            (r2, t2)
                            for r2, t2 in rows[idx + 1]
                            if r2.x0 <= r1.x1 + 140.0 and r1.x0 <= r2.x1 + 140.0
                        ]
                        if nearby_next:
                            _consider_items([(r1, t1), *nearby_next])

        if best_match is not None:
            r = best_match[1]
            return LocatedRegion(
                found=True,
                bbox=(round(float(r.x0), 2), round(float(r.y0), 2), round(float(r.x1), 2), round(float(r.y1), 2)),
                page_width=round(pw, 2),
                page_height=round(ph, 2),
                match_strategy="pymupdf_slab_row",
                is_approximate_match=False,
            )

    # Safe fallback: full table bbox or full quote union (never a wrong single slab tier)
    if table_index is not None:
        loc_tbl = locate_evidence_region(
            pdf_bytes, page_number, table_index=table_index, stored_tables=stored_tables
        )
        if loc_tbl.found:
            return loc_tbl
    if quote:
        return locate_evidence_region(pdf_bytes, page_number, quote=quote)
    return LocatedRegion(found=False, bbox=None, page_width=0.0, page_height=0.0)


def _find_table_bbox_pdfplumber(
    pdf_bytes: bytes, page_number: int, table_index: int
) -> tuple[float, float, float, float] | None:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as plumbed:
        if page_number < 1 or page_number > len(plumbed.pages):
            return None
        page = plumbed.pages[page_number - 1]
        found = page.find_tables() or []
        if 0 <= table_index < len(found):
            b = found[table_index].bbox
            return (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    return None


def parse_bbox_param(raw: str) -> tuple[float, float, float, float]:
    """Parse strict 'x0,y0,x1,y1' query parameter."""
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("bbox must have exactly 4 comma-separated coordinates: x0,y0,x1,y1")
    vals = tuple(float(p) for p in parts)
    x0, y0, x1, y1 = vals
    if not all(v == v and abs(v) < 100_000.0 for v in vals):
        raise ValueError("bbox coordinates must be finite numbers.")
    if x1 <= x0 or y1 <= y0:
        raise ValueError("bbox must satisfy x1 > x0 and y1 > y0.")
    return (x0, y0, x1, y1)


def format_bbox_param(bbox: tuple[float, float, float, float]) -> str:
    return f"{bbox[0]:.2f},{bbox[1]:.2f},{bbox[2]:.2f},{bbox[3]:.2f}"


def build_crop_image_url(
    document_id: str,
    page_number: int,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    quote: str | None = None,
    table_index: int | None = None,
    approximate: bool = False,
) -> str:
    """Build deterministic same-origin crop endpoint URL."""
    params: dict[str, str] = {}
    if bbox is not None:
        params["bbox"] = format_bbox_param(bbox)
    elif table_index is not None:
        params["table_index"] = str(table_index)
    elif quote:
        params["quote"] = quote[:400]
    if approximate:
        params["approx"] = "1"
    qs = f"?{urlencode(params)}" if params else ""
    return f"/api/registry/documents/{document_id}/pages/{page_number}/crop{qs}"


def _read_registered_pdf_bytes(document: DocumentRecord, settings: Settings) -> bytes:
    try:
        target = resolve_safe_document_path(document.file_path, settings.documents_dir)
    except FileValidationError as exc:
        raise FileNotFoundError(
            f"Registered PDF for {document.document_id} is unavailable on disk."
        ) from exc
    if not target.is_file():
        raise FileNotFoundError(f"Registered PDF for {document.document_id} is unavailable on disk.")
    return target.read_bytes()


def locate_evidence_region(
    pdf_bytes: bytes,
    page_number: int,
    *,
    quote: str | None = None,
    table_index: int | None = None,
    stored_tables: list[TableEvidence] | None = None,
    explicit_bbox: tuple[float, float, float, float] | None = None,
) -> LocatedRegion:
    """Locate exact PDF point coordinates (x0, y0, x1, y1) on 1-indexed page_number."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        if page_number < 1 or page_number > len(doc):
            raise ValueError(f"Page {page_number} out of range (1..{len(doc)}).")
        page = doc[page_number - 1]
        pw = float(page.rect.width)
        ph = float(page.rect.height)

        if explicit_bbox is not None:
            x0 = max(0.0, min(pw, explicit_bbox[0]))
            y0 = max(0.0, min(ph, explicit_bbox[1]))
            x1 = max(0.0, min(pw, explicit_bbox[2]))
            y1 = max(0.0, min(ph, explicit_bbox[3]))
            if x1 > x0 and y1 > y0:
                return LocatedRegion(
                    found=True,
                    bbox=(round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)),
                    page_width=round(pw, 2),
                    page_height=round(ph, 2),
                    match_strategy="explicit_bbox",
                    is_approximate_match=False,
                )
            return LocatedRegion(
                found=False, bbox=None, page_width=round(pw, 2), page_height=round(ph, 2)
            )

        if table_index is not None:
            if stored_tables:
                for t in stored_tables:
                    if t.table_index == table_index and t.bbox is not None:
                        b = t.bbox
                        return LocatedRegion(
                            found=True,
                            bbox=(
                                round(float(b[0]), 2),
                                round(float(b[1]), 2),
                                round(float(b[2]), 2),
                                round(float(b[3]), 2),
                            ),
                            page_width=round(pw, 2),
                            page_height=round(ph, 2),
                            match_strategy="stored_table_bbox",
                            is_approximate_match=False,
                        )
            tb = _find_table_bbox_pdfplumber(pdf_bytes, page_number, table_index)
            if tb is not None:
                return LocatedRegion(
                    found=True,
                    bbox=(round(tb[0], 2), round(tb[1], 2), round(tb[2], 2), round(tb[3], 2)),
                    page_width=round(pw, 2),
                    page_height=round(ph, 2),
                    match_strategy="pdfplumber_table_bbox",
                    is_approximate_match=False,
                )

        if quote:
            rect, strategy = _search_quote_on_page(page, quote)
            if rect is not None:
                return LocatedRegion(
                    found=True,
                    bbox=(
                        round(float(rect.x0), 2),
                        round(float(rect.y0), 2),
                        round(float(rect.x1), 2),
                        round(float(rect.y1), 2),
                    ),
                    page_width=round(pw, 2),
                    page_height=round(ph, 2),
                    match_strategy=strategy,
                    is_approximate_match=is_approximate_match_strategy(strategy),
                )

        return LocatedRegion(
            found=False,
            bbox=None,
            page_width=round(pw, 2),
            page_height=round(ph, 2),
            match_strategy=None,
            is_approximate_match=False,
        )


def locate_quotes_batch(
    pdf_bytes: bytes,
    document_id: str,
    requests: list[tuple[int, str]],
) -> list[tuple[tuple[float, float, float, float] | None, str | None, str | None, bool]]:
    """Open a PDF once with PyMuPDF and locate (bbox, crop_url, strategy, is_approx) per quote."""
    out: list[tuple[tuple[float, float, float, float] | None, str | None, str | None, bool]] = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        num_pages = len(doc)
        for page_number, quote in requests:
            if page_number < 1 or page_number > num_pages or not quote:
                out.append((None, None, None, False))
                continue
            page = doc[page_number - 1]
            rect, strategy = _search_quote_on_page(page, quote)
            if rect is None:
                out.append((None, None, None, False))
            else:
                bbox = (
                    round(float(rect.x0), 2),
                    round(float(rect.y0), 2),
                    round(float(rect.x1), 2),
                    round(float(rect.y1), 2),
                )
                is_approx = is_approximate_match_strategy(strategy)
                out.append(
                    (
                        bbox,
                        build_crop_image_url(
                            document_id, page_number, bbox=bbox, approximate=is_approx
                        ),
                        strategy,
                        is_approx,
                    )
                )
    return out


def locate_document_evidence(
    document: DocumentRecord,
    settings: Settings,
    page_number: int,
    *,
    quote: str | None = None,
    table_index: int | None = None,
    stored_tables: list[TableEvidence] | None = None,
    explicit_bbox: tuple[float, float, float, float] | None = None,
) -> tuple[LocatedRegion, str | None]:
    """Locate region on a registered document and return (LocatedRegion, crop_image_url)."""
    pdf_bytes = _read_registered_pdf_bytes(document, settings)
    loc = locate_evidence_region(
        pdf_bytes,
        page_number,
        quote=quote,
        table_index=table_index,
        stored_tables=stored_tables,
        explicit_bbox=explicit_bbox,
    )
    crop_url = (
        build_crop_image_url(
            document.document_id,
            page_number,
            bbox=loc.bbox,
            approximate=loc.is_approximate_match,
        )
        if loc.found and loc.bbox is not None
        else None
    )
    return loc, crop_url


def _resolve_crop_cache_path(
    document: DocumentRecord,
    settings: Settings,
    page_number: int,
    bbox: tuple[float, float, float, float],
    *,
    dpi: int,
    pad_pt: float,
    approximate: bool,
) -> tuple[Path, Path]:
    """Validate safe crops directory and compute deterministic PNG cache path."""
    pages_root = settings.pages_dir.resolve()
    crops_dir = (pages_root / document.document_id / "crops").resolve()
    if pages_root not in crops_dir.parents:
        raise ValueError("Invalid document_id for crop cache directory.")
    cache_key = (
        f"{document.document_sha256}:p{page_number}:{format_bbox_param(bbox)}:"
        f"{dpi}:{pad_pt:.1f}:approx={int(approximate)}"
    )
    digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:20]
    out_path = (crops_dir / f"crop_p{page_number:03d}_{digest}.png").resolve()
    if crops_dir not in out_path.parents:
        raise ValueError("Crop path escaped crops directory.")
    return crops_dir, out_path


def render_evidence_crop_png(
    document: DocumentRecord,
    settings: Settings,
    page_number: int,
    *,
    quote: str | None = None,
    table_index: int | None = None,
    stored_tables: list[TableEvidence] | None = None,
    explicit_bbox: tuple[float, float, float, float] | None = None,
    approximate: bool = False,
    dpi: int = _DEFAULT_CROP_DPI,
    pad_pt: float = _DEFAULT_PAD_PT,
) -> tuple[Path, LocatedRegion]:
    """Render and cache a tight, padded, subtly highlighted PNG crop from the registered PDF.

    Fast-path: when `explicit_bbox` is supplied and the cached PNG already exists on disk,
    returns immediately without reading PDF bytes or opening PyMuPDF.
    """
    if page_number < 1 or page_number > document.page_count:
        raise ValueError(f"Page {page_number} out of range (1..{document.page_count}).")

    # Cache fast-path for explicit_bbox BEFORE touching the PDF on disk
    if explicit_bbox is not None:
        rounded_req_bbox = (
            round(float(explicit_bbox[0]), 2),
            round(float(explicit_bbox[1]), 2),
            round(float(explicit_bbox[2]), 2),
            round(float(explicit_bbox[3]), 2),
        )
        if rounded_req_bbox[2] <= rounded_req_bbox[0] or rounded_req_bbox[3] <= rounded_req_bbox[1]:
            raise ValueError("explicit_bbox must satisfy x1 > x0 and y1 > y0.")
        _, fast_out_path = _resolve_crop_cache_path(
            document,
            settings,
            page_number,
            rounded_req_bbox,
            dpi=dpi,
            pad_pt=pad_pt,
            approximate=approximate,
        )
        if fast_out_path.is_file():
            return (
                fast_out_path,
                LocatedRegion(
                    found=True,
                    bbox=rounded_req_bbox,
                    page_width=0.0,
                    page_height=0.0,
                    match_strategy="explicit_bbox",
                    is_approximate_match=approximate,
                ),
            )

    pdf_bytes = _read_registered_pdf_bytes(document, settings)
    loc = locate_evidence_region(
        pdf_bytes,
        page_number,
        quote=quote,
        table_index=table_index,
        stored_tables=stored_tables,
        explicit_bbox=explicit_bbox,
    )
    if not loc.found or loc.bbox is None:
        raise LookupError(
            f"Could not locate requested evidence region on document {document.document_id} page {page_number}."
        )

    is_approx = bool(loc.is_approximate_match or approximate)
    crops_dir, out_path = _resolve_crop_cache_path(
        document,
        settings,
        page_number,
        loc.bbox,
        dpi=dpi,
        pad_pt=pad_pt,
        approximate=is_approx,
    )
    crops_dir.mkdir(parents=True, exist_ok=True)

    if out_path.is_file():
        return out_path, loc

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as fitz_doc:
        page = fitz_doc[page_number - 1]
        page_rect = page.rect
        target_rect = pymupdf.Rect(*loc.bbox)

        # Widen horizontal padding (especially rightward) on approximate matches so
        # adjacent rupee/slab columns on the right are not clipped.
        base_h_pad = max(pad_pt * 1.5, 18.0)
        if is_approx:
            left_pad = max(base_h_pad * 2.0, 28.0)
            right_pad = max(base_h_pad * 4.0, float(page_rect.width) * 0.45)
        else:
            left_pad = base_h_pad
            right_pad = base_h_pad
        # Give single tight table-row crops extra vertical context padding so neighboring
        # table headers and adjacent slab tiers stay readable around the highlighted row.
        v_pad = max(pad_pt * 3.0, 42.0) if target_rect.height <= 26.0 else max(pad_pt, 12.0)

        clip_rect = pymupdf.Rect(
            max(page_rect.x0, target_rect.x0 - left_pad),
            max(page_rect.y0, target_rect.y0 - v_pad),
            min(page_rect.x1, target_rect.x1 + right_pad),
            min(page_rect.y1, target_rect.y1 + v_pad),
        )

        highlight_rect = pymupdf.Rect(
            max(clip_rect.x0 + 1.0, target_rect.x0 - 2.5),
            max(clip_rect.y0 + 1.0, target_rect.y0 - 2.0),
            min(clip_rect.x1 - 1.0, target_rect.x1 + 2.5),
            min(clip_rect.y1 - 1.0, target_rect.y1 + 2.0),
        )
        shape = page.new_shape()
        shape.draw_rect(highlight_rect)
        shape.finish(
            color=(0.06, 0.52, 0.85),
            fill=(0.06, 0.52, 0.85),
            fill_opacity=0.08,
            width=1.4,
        )
        shape.commit()

        scale = dpi / 72.0
        est_pixels = max(1.0, clip_rect.width * scale) * max(1.0, clip_rect.height * scale)
        max_px = min(settings.crashlab_max_render_pixels, _MAX_CROP_PIXELS)
        if est_pixels > max_px:
            scale *= (max_px / est_pixels) ** 0.5

        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip_rect, alpha=False)
        pix.save(str(out_path))

    return out_path, loc
