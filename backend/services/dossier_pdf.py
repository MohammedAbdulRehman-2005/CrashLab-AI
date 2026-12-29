"""Print-ready A4 Forensic Contract Verification Dossier PDF generator using PyMuPDF.

Builds a crisp, institutional-grade 1–2+ page A4 PDF directly with PyMuPDF (`pymupdf`),
embedding real cropped PDF evidence pixels (`page.insert_image`) from registered issuer
contracts alongside exact Python Decimal figures, verbatim monospace calculation traces,
conflict exhibits, curated RBI Master Direction clauses, and a neutral redacted
clarification request draft.
"""

from __future__ import annotations

import re
import struct
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qs, unquote, urlparse

import pymupdf

from backend.acquisition.cropper import parse_bbox_param, render_evidence_crop_png
from backend.acquisition.registry import ContractRegistry
from backend.config import Settings
from backend.schemas.charge_verification import (
    ChargeVerificationResponse,
    ContractVersionSummary,
    EvidenceReference,
    FindingStatus,
    RegulatoryFinding,
    RegulatoryFindingStatus,
)
from backend.schemas.verification import ConflictingClauseFinding
from backend.security.file_guard import FileValidationError
from backend.security.pii_guard import redact_sensitive_text

# A4 geometry in PDF points (72 pt = 1 inch)
A4_WIDTH = 595.0
A4_HEIGHT = 842.0
MARGIN_X = 36.0
MARGIN_TOP = 34.0
MARGIN_BOTTOM = 42.0
CONTENT_WIDTH = A4_WIDTH - 2.0 * MARGIN_X  # 523.0 pt
RUNNING_HEADER_HEIGHT = 22.0

# Institutional print-safe RGB palette (0..1 floats)
COLOR_NAVY = (0.07, 0.14, 0.27)
COLOR_SLATE_BLUE = (0.11, 0.35, 0.62)
COLOR_ICE_TEXT = (0.84, 0.90, 0.97)
COLOR_WHITE = (1.0, 1.0, 1.0)
COLOR_INK = (0.12, 0.15, 0.19)
COLOR_MUTED = (0.36, 0.41, 0.47)
COLOR_SURFACE = (0.96, 0.972, 0.988)
COLOR_SURFACE_ALT = (0.985, 0.99, 0.996)
COLOR_BORDER = (0.80, 0.84, 0.89)
COLOR_DARK_BORDER = (0.64, 0.70, 0.78)

# Semantic status colors
COLOR_RED_INK = (0.64, 0.14, 0.12)
COLOR_RED_BORDER = (0.78, 0.25, 0.22)
COLOR_RED_FILL = (0.992, 0.945, 0.940)

COLOR_GREEN_INK = (0.09, 0.40, 0.23)
COLOR_GREEN_BORDER = (0.15, 0.52, 0.32)
COLOR_GREEN_FILL = (0.935, 0.982, 0.952)

COLOR_AMBER_INK = (0.50, 0.31, 0.04)
COLOR_AMBER_BORDER = (0.76, 0.52, 0.10)
COLOR_AMBER_FILL = (0.996, 0.972, 0.905)

COLOR_BLUE_INK = (0.10, 0.31, 0.56)
COLOR_BLUE_BORDER = (0.20, 0.45, 0.72)
COLOR_BLUE_FILL = (0.935, 0.965, 0.996)

DISCLAIMER_TEXT = (
    "Technical contractual verification \u2014 not legal advice or a formal regulatory determination."
)

_CROP_URL_PATH_RE = re.compile(r"/api/registry/documents/([^/]+)/pages/(\d+)/crop")
_RUPEE_RE = re.compile(r"\u20b9\s*")

# Internal report / document / rule ID scrubbers for human-readable rationales
_PAREN_INTERNAL_ID_RE = re.compile(
    r"\s*\(\s*(?:(?:report_id|document_id|doc_id|rule_id|evidence_id)\s*[:=]\s*['\"]?[A-Za-z0-9_.-]+['\"]?"
    r"|(?:rep_doc_|rep_|doc_)[A-Za-z0-9_.-]+)\s*\)",
    re.IGNORECASE,
)
_LABELED_REPORT_ID_RE = re.compile(
    r"\b(?:compilation\s+)?report(?:_id)?\s*(?:[:=]\s*)?['\"]?(?:rep_doc_[A-Za-z0-9_.-]+|rep_[A-Za-z0-9_.-]{4,})['\"]?",
    re.IGNORECASE,
)
_LABELED_DOC_ID_RE = re.compile(
    r"\bdocument(?:_id)?\s*(?:[:=]\s*)?['\"]?doc_[A-Za-z0-9_.-]{4,}['\"]?",
    re.IGNORECASE,
)
_LABELED_RULE_ID_RE = re.compile(
    r"\brule(?:_id)?\s*(?:[:=]\s*)?['\"]?rule_[A-Za-z0-9_.-]{3,}['\"]?",
    re.IGNORECASE,
)
_BARE_REPORT_ID_RE = re.compile(r"\b(?:rep_doc_[A-Za-z0-9_.-]+|rep_[A-Za-z0-9_.-]{6,})\b")
_BARE_DOC_ID_RE = re.compile(r"\bdoc_[A-Za-z0-9_.-]{4,}\b")
_BARE_RULE_ID_RE = re.compile(r"\brule_[A-Za-z0-9_.-]{3,}\b")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?\)])")
_MULTI_SPACE_RE = re.compile(r" {2,}")
_UNICODE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("\r\n", "\n"),
    ("\r", "\n"),
    ("\t", "    "),
    ("\u00a0", " "),
    ("\u2192", "->"),
    ("\u2190", "<-"),
    ("\u2264", "<="),
    ("\u2265", ">="),
    ("\u2260", "!="),
    ("\u2026", "..."),
)


@dataclass(frozen=True)
class _FontSet:
    sans: pymupdf.Font
    sans_bold: pymupdf.Font
    sans_italic: pymupdf.Font
    mono: pymupdf.Font
    mono_bold: pymupdf.Font

    @classmethod
    def load(cls) -> _FontSet:
        return cls(
            sans=pymupdf.Font("helv"),
            sans_bold=pymupdf.Font("hebo"),
            sans_italic=pymupdf.Font("heit"),
            mono=pymupdf.Font("cour"),
            mono_bold=pymupdf.Font("cobo"),
        )


def _sanitize_text(text: str, font: pymupdf.Font, *, scrub_pii: bool = True) -> str:
    """Scrub sensitive data and ensure every character has a valid glyph in `font`."""
    if not text:
        return ""
    cleaned = redact_sensitive_text(text) if scrub_pii else text
    cleaned = _RUPEE_RE.sub("INR ", cleaned)
    for src, dst in _UNICODE_REPLACEMENTS:
        if src in cleaned:
            cleaned = cleaned.replace(src, dst)

    out_chars: list[str] = []
    for ch in cleaned:
        if ch == "\n":
            out_chars.append(ch)
            continue
        code = ord(ch)
        if code < 32:
            continue
        if font.has_glyph(code):
            out_chars.append(ch)
            continue
        decomposed = (
            unicodedata.normalize("NFKD", ch)
            .encode("ascii", "ignore")
            .decode("ascii")
        )
        if decomposed:
            for dc in decomposed:
                if ord(dc) >= 32 and font.has_glyph(ord(dc)):
                    out_chars.append(dc)
        elif not ch.isspace():
            out_chars.append("?")
    return "".join(out_chars)


def _wrap_text(
    text: str,
    font: pymupdf.Font,
    fontsize: float,
    max_width: float,
    *,
    scrub_pii: bool = True,
) -> list[str]:
    """Deterministically wrap sanitized text to fit strictly within `max_width` pt."""
    sanitized = _sanitize_text(text, font, scrub_pii=scrub_pii)
    if not sanitized:
        return [""]
    usable_w = max(16.0, max_width)
    result: list[str] = []

    for raw_para in sanitized.split("\n"):
        if not raw_para.strip():
            result.append("")
            continue
        # Preserve leading indentation for structured drafts / lists
        lead_len = len(raw_para) - len(raw_para.lstrip(" "))
        indent = raw_para[: min(lead_len, 8)]
        words = raw_para.strip().split()
        current = indent

        for word in words:
            candidate = f"{current}{word}" if current == indent else f"{current} {word}"
            if font.text_length(candidate, fontsize=fontsize) <= usable_w:
                current = candidate
                continue

            if current != indent:
                result.append(current)
                current = indent

            # Check if the single word fits on a fresh line
            fresh = f"{indent}{word}"
            if font.text_length(fresh, fontsize=fontsize) <= usable_w:
                current = fresh
                continue

            # Hard-break long unbroken tokens (SHA-256 hashes, long official URLs, formulas)
            piece = indent
            for ch in word:
                test_piece = piece + ch
                if font.text_length(test_piece, fontsize=fontsize) <= usable_w or piece == indent:
                    piece = test_piece
                else:
                    result.append(piece)
                    piece = ch
            current = piece

        if current:
            result.append(current)

    return result or [""]


def _fmt_decimal_inr(value: Decimal | None) -> str:
    """Format exact Decimal INR amount verbatim without binary float conversion."""
    if value is None:
        return "N/A"
    return f"INR {format(value, 'f')}"


def _fmt_utc_timestamp(dt: datetime) -> str:
    if dt.tzinfo is None:
        utc_dt = dt.replace(tzinfo=timezone.utc)
    else:
        utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _human_label(raw: str) -> str:
    return raw.replace("_", " ").strip().title()


def _human_contract_title(verification: ChargeVerificationResponse) -> str:
    """Return a clean human-readable contract name for headlines and rationales."""
    cv = verification.applicable_contract_version
    if cv is not None:
        if cv.issuer and cv.product_name:
            return f"{cv.issuer} \u2014 {cv.product_name}"
        if cv.title:
            return cv.title
        if cv.product_name:
            return cv.product_name
    inherited = getattr(verification, "inherited_master_mitc_document", None)
    if inherited is not None:
        iss = getattr(inherited, "issuer", None)
        pname = getattr(inherited, "product_name", None)
        if iss and pname:
            return f"{iss} \u2014 {pname}"
        if pname:
            return str(pname)
    return "the applicable card contract"


def _humanize_rationale_text(
    text: str,
    verification: ChargeVerificationResponse,
) -> str:
    """Replace internal report/document/rule ID jargon with human-readable contract names.

    Strictly preserves all exact Python Decimal INR figures, dates, and percentages verbatim.
    """
    if not text:
        return ""
    contract_title = _human_contract_title(verification)
    cleaned = text

    # 1. Strip parenthetical internal IDs like (report_id=rep_doc_...) or (doc_...)
    cleaned = _PAREN_INTERNAL_ID_RE.sub("", cleaned)

    # 2. Replace labeled internal IDs (report_id=rep_doc_..., document doc_..., rule_id=rule_...)
    cleaned = _LABELED_REPORT_ID_RE.sub(contract_title, cleaned)
    cleaned = _LABELED_DOC_ID_RE.sub(contract_title, cleaned)
    cleaned = _LABELED_RULE_ID_RE.sub("the applicable contract rule", cleaned)

    # 3. Replace bare internal IDs (rep_doc_..., rep_..., doc_..., rule_...)
    cleaned = _BARE_REPORT_ID_RE.sub(contract_title, cleaned)
    cleaned = _BARE_DOC_ID_RE.sub(contract_title, cleaned)
    cleaned = _BARE_RULE_ID_RE.sub("the applicable contract rule", cleaned)

    # 4. Replace exact contract report_id / document_id / rule_id if non-standard prefixes were used
    cv = verification.applicable_contract_version
    if cv is not None:
        if cv.report_id and len(cv.report_id) >= 4 and cv.report_id in cleaned:
            cleaned = cleaned.replace(cv.report_id, contract_title)
        if cv.document_id and len(cv.document_id) >= 4 and cv.document_id in cleaned:
            cleaned = cleaned.replace(cv.document_id, contract_title)
    if (
        verification.applicable_rule_id
        and "_" in verification.applicable_rule_id
        and len(verification.applicable_rule_id) >= 6
        and verification.applicable_rule_id in cleaned
    ):
        cleaned = cleaned.replace(
            verification.applicable_rule_id, "the applicable contract rule"
        )

    # 5. Clean up duplicate articles and stray whitespace/punctuation spacing
    cleaned = re.sub(r"\bthe\s+the\b", "the", cleaned, flags=re.IGNORECASE)
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return cleaned.strip()


def _build_executive_headline(verification: ChargeVerificationResponse) -> str:
    """Build a crisp, jargon-free plain-English verdict headline with exact Decimal INR."""
    is_benefit = verification.financial_direction == "benefit"
    status = verification.finding_status
    diff = verification.monetary_difference_inr
    abs_diff = f"INR {format(abs(diff), 'f')}" if diff is not None else None

    if status == FindingStatus.CONSISTENT:
        if is_benefit:
            return "Cashback / Benefit Matches Contract \u2014 INR 0.00 Difference"
        return "Charge Matches Contract \u2014 INR 0.00 Difference"

    if status == FindingStatus.POTENTIAL_DISCREPANCY:
        if is_benefit:
            if diff is not None and diff < Decimal("0"):
                return f"Potential Cashback Shortfall \u2014 {abs_diff} Below Contract"
            if diff is not None and diff > Decimal("0"):
                return f"Potential Excess Cashback Credit \u2014 {abs_diff} Above Contract"
            return "Potential Cashback / Benefit Discrepancy"
        if diff is not None and diff > Decimal("0"):
            return f"Potential Overcharge \u2014 {abs_diff} Above Contract"
        if diff is not None and diff < Decimal("0"):
            return f"Charge Below Contract Schedule \u2014 {abs_diff} Below Contract"
        return "Potential Charge Discrepancy"

    if status == FindingStatus.NOT_APPLICABLE:
        return "Not Applicable \u2014 Charge Outside Selected Scenario"

    if status == FindingStatus.UNSUPPORTED_SCENARIO:
        return "Cannot Verify \u2014 Unsupported Scenario Inputs"

    has_blocking = any(
        c.is_blocking or c.conflict_severity == "blocking_rule_conflict"
        for c in verification.conflicting_clauses
    )
    if has_blocking:
        return "Cannot Verify \u2014 Conflicting Clauses Detected in Contract"
    return "Cannot Verify \u2014 Missing Contractual Schedule / Inputs"


def _resolve_hierarchical_note(verification: ChargeVerificationResponse) -> str | None:
    """Safely read optional hierarchical Master MITC inheritance metadata via getattr."""
    note = getattr(verification, "hierarchical_resolution_note", None)
    if isinstance(note, str) and note.strip():
        return _humanize_rationale_text(note.strip(), verification)
    inherited = getattr(verification, "inherited_master_mitc_document", None)
    if inherited is not None:
        master_name = getattr(inherited, "product_name", None) or getattr(inherited, "title", None)
        primary = getattr(verification, "primary_product_document", None)
        primary_name = getattr(primary, "product_name", None) if primary is not None else None
        if master_name:
            base = f"Resolved via {master_name}"
            if primary_name and primary_name != master_name:
                base += f" (applies to {primary_name})"
            return _humanize_rationale_text(base, verification)
    return None


def _parse_png_dimensions(png_bytes: bytes) -> tuple[int, int] | None:
    if len(png_bytes) < 24 or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    w, h = struct.unpack(">II", png_bytes[16:24])
    if w <= 0 or h <= 0:
        return None
    return (w, h)


def _fit_image_dimensions(
    img_w: int,
    img_h: int,
    max_w: float,
    max_h: float,
    *,
    source_dpi: float = 180.0,
    max_upscale: float = 1.25,
) -> tuple[float, float]:
    """Compute aspect-preserving (width, height) in PDF points strictly inside (max_w, max_h)."""
    nat_w = max(1.0, img_w * (72.0 / source_dpi))
    nat_h = max(1.0, img_h * (72.0 / source_dpi))
    scale = min(max_w / nat_w, max_h / nat_h, max_upscale)
    return (round(nat_w * scale, 2), round(nat_h * scale, 2))


def _parse_crop_url(
    crop_url: str | None,
) -> tuple[str | None, int | None, tuple[float, float, float, float] | None, bool]:
    if not crop_url:
        return (None, None, None, False)
    parsed = urlparse(crop_url)
    m = _CROP_URL_PATH_RE.search(parsed.path)
    doc_id = unquote(m.group(1)) if m else None
    page_num = int(m.group(2)) if m else None
    qs = parse_qs(parsed.query)
    bbox: tuple[float, float, float, float] | None = None
    if "bbox" in qs and qs["bbox"]:
        try:
            bbox = parse_bbox_param(qs["bbox"][0])
        except ValueError:
            bbox = None
    approx = qs.get("approx", ["0"])[0].lower() in {"1", "true", "yes"}
    return (doc_id, page_num, bbox, approx)


def _render_crop_bytes_safe(
    *,
    document_id: str | None,
    page_number: int,
    quote: str | None,
    explicit_bbox: tuple[float, float, float, float] | None,
    approximate: bool,
    registry: ContractRegistry | None,
    settings: Settings | None,
) -> bytes | None:
    """Resolve real cropped PNG bytes from cache or registered PDF; return None gracefully if unavailable."""
    if registry is None or settings is None or not document_id:
        return None
    doc_record = registry.get_document(document_id)
    if doc_record is None:
        return None

    # 1. Fast path via explicit_bbox (hits disk cache without re-opening PDF when cached)
    if explicit_bbox is not None:
        try:
            crop_path, _ = render_evidence_crop_png(
                doc_record,
                settings,
                page_number,
                explicit_bbox=explicit_bbox,
                approximate=approximate,
            )
            data = crop_path.read_bytes()
            if _parse_png_dimensions(data) is not None:
                return data
        except (FileNotFoundError, LookupError, ValueError, OSError, FileValidationError):
            pass

    # 2. Fallback via verbatim quote search on page
    if quote and quote.strip():
        try:
            page_ev = registry.get_page(document_id, page_number)
            crop_path, _ = render_evidence_crop_png(
                doc_record,
                settings,
                page_number,
                quote=quote,
                stored_tables=page_ev.tables if page_ev else None,
                approximate=approximate,
            )
            data = crop_path.read_bytes()
            if _parse_png_dimensions(data) is not None:
                return data
        except (FileNotFoundError, LookupError, ValueError, OSError, FileValidationError):
            return None

    return None


def _resolve_evidence_crop_bytes(
    ev: EvidenceReference,
    registry: ContractRegistry | None,
    settings: Settings | None,
) -> bytes | None:
    url_doc_id, url_page, url_bbox, url_approx = _parse_crop_url(ev.crop_image_url)
    doc_id = ev.document_id or url_doc_id
    page_num = ev.page_number or url_page or 1
    bbox = ev.quote_bbox if ev.quote_bbox is not None else url_bbox
    approx = bool(ev.is_approximate_match or url_approx)
    return _render_crop_bytes_safe(
        document_id=doc_id,
        page_number=page_num,
        quote=ev.source_quote,
        explicit_bbox=bbox,
        approximate=approx,
        registry=registry,
        settings=settings,
    )


def _resolve_conflict_crop_bytes(
    *,
    fallback_document_id: str | None,
    page_number: int,
    quote: str,
    crop_url: str | None,
    registry: ContractRegistry | None,
    settings: Settings | None,
) -> bytes | None:
    url_doc_id, url_page, url_bbox, url_approx = _parse_crop_url(crop_url)
    doc_id = url_doc_id or fallback_document_id
    target_page = page_number or url_page or 1
    return _render_crop_bytes_safe(
        document_id=doc_id,
        page_number=target_page,
        quote=quote,
        explicit_bbox=url_bbox,
        approximate=url_approx,
        registry=registry,
        settings=settings,
    )


def _status_palette(
    status: FindingStatus,
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Return (ink_rgb, border_rgb, fill_rgb) for a FindingStatus."""
    if status == FindingStatus.POTENTIAL_DISCREPANCY:
        return (COLOR_RED_INK, COLOR_RED_BORDER, COLOR_RED_FILL)
    if status == FindingStatus.CONSISTENT:
        return (COLOR_GREEN_INK, COLOR_GREEN_BORDER, COLOR_GREEN_FILL)
    if status in (FindingStatus.INSUFFICIENT_EVIDENCE, FindingStatus.UNSUPPORTED_SCENARIO):
        return (COLOR_AMBER_INK, COLOR_AMBER_BORDER, COLOR_AMBER_FILL)
    return (COLOR_BLUE_INK, COLOR_BLUE_BORDER, COLOR_BLUE_FILL)


class _DossierCanvas:
    """Deterministic multi-page A4 flow layout engine preventing text/image overlap."""

    def __init__(self, doc: pymupdf.Document, verification_id: str, fonts: _FontSet) -> None:
        self.doc = doc
        self.verification_id = verification_id
        self.fonts = fonts
        self.bottom_y = A4_HEIGHT - MARGIN_BOTTOM
        self.page: pymupdf.Page = self._new_page(is_first=True)
        self.y: float = MARGIN_TOP

    def _new_page(self, *, is_first: bool = False) -> pymupdf.Page:
        page = self.doc.new_page(width=A4_WIDTH, height=A4_HEIGHT)
        if not is_first:
            self._draw_running_header(page)
            self.y = MARGIN_TOP + RUNNING_HEADER_HEIGHT
        else:
            self.y = MARGIN_TOP
        self.page = page
        return page

    def _draw_running_header(self, page: pymupdf.Page) -> None:
        hdr_y = MARGIN_TOP - 8.0
        left_txt = "CrashLab AI \u2014 Forensic Contract Verification Dossier"
        right_txt = f"Verification ID: {self.verification_id}"
        self._write_line(
            page,
            MARGIN_X,
            hdr_y + 9.0,
            left_txt,
            font=self.fonts.sans_bold,
            fontsize=8.0,
            color=COLOR_NAVY,
        )
        r_san = _sanitize_text(right_txt, self.fonts.mono, scrub_pii=False)
        r_w = self.fonts.mono.text_length(r_san, fontsize=7.5)
        self._write_line(
            page,
            A4_WIDTH - MARGIN_X - r_w,
            hdr_y + 9.0,
            r_san,
            font=self.fonts.mono,
            fontsize=7.5,
            color=COLOR_MUTED,
            already_sanitized=True,
        )
        line_y = hdr_y + 14.0
        page.draw_line(
            pymupdf.Point(MARGIN_X, line_y),
            pymupdf.Point(A4_WIDTH - MARGIN_X, line_y),
            color=COLOR_BORDER,
            width=0.7,
        )

    @property
    def remaining_height(self) -> float:
        return self.bottom_y - self.y

    def ensure_space(self, needed_height: float) -> None:
        if self.y + needed_height > self.bottom_y and self.y > (MARGIN_TOP + RUNNING_HEADER_HEIGHT + 4.0):
            self._new_page(is_first=False)

    def _write_line(
        self,
        page: pymupdf.Page,
        x: float,
        baseline_y: float,
        text: str,
        *,
        font: pymupdf.Font,
        fontsize: float,
        color: tuple[float, float, float],
        already_sanitized: bool = False,
        scrub_pii: bool = True,
    ) -> None:
        clean = text if already_sanitized else _sanitize_text(text, font, scrub_pii=scrub_pii)
        if not clean:
            return
        tw = pymupdf.TextWriter(page.rect, color=color)
        tw.append((x, baseline_y), clean, font=font, fontsize=fontsize)
        tw.write_text(page)

    def draw_lines(
        self,
        lines: list[str],
        *,
        x: float,
        y: float,
        font: pymupdf.Font,
        fontsize: float,
        line_height: float,
        color: tuple[float, float, float],
        align: str = "left",
        box_width: float = 0.0,
        page: pymupdf.Page | None = None,
    ) -> float:
        """Draw pre-wrapped sanitized lines and return the ending y coordinate."""
        target_page = page or self.page
        tw = pymupdf.TextWriter(target_page.rect, color=color)
        cur_y = y
        has_any = False
        for line in lines:
            if line:
                lx = x
                if align == "right" and box_width > 0.0:
                    lw = font.text_length(line, fontsize=fontsize)
                    lx = max(x, x + box_width - lw)
                elif align == "center" and box_width > 0.0:
                    lw = font.text_length(line, fontsize=fontsize)
                    lx = x + max(0.0, (box_width - lw) / 2.0)
                tw.append((lx, cur_y + fontsize * 0.84), line, font=font, fontsize=fontsize)
                has_any = True
            cur_y += line_height
        if has_any:
            tw.write_text(target_page)
        return cur_y

    def draw_rect(
        self,
        rect: pymupdf.Rect,
        *,
        fill: tuple[float, float, float] | None = None,
        color: tuple[float, float, float] | None = None,
        width: float = 0.7,
        radius: float | None = None,
        page: pymupdf.Page | None = None,
    ) -> None:
        target_page = page or self.page
        shape = target_page.new_shape()
        shape.draw_rect(rect)
        shape.finish(color=color, fill=fill, width=width if color else 0.0)
        shape.commit()

    def draw_section_heading(self, number: str, title: str, *, min_body_height: float = 44.0) -> None:
        """Render an institutional section heading, keeping it attached to following content."""
        heading_h = 20.0
        self.ensure_space(heading_h + min_body_height)
        self.y += 6.0
        bar_rect = pymupdf.Rect(MARGIN_X, self.y, MARGIN_X + 3.5, self.y + 13.5)
        self.draw_rect(bar_rect, fill=COLOR_SLATE_BLUE)

        label = f"{number}  {title.upper()}" if number else title.upper()
        self._write_line(
            self.page,
            MARGIN_X + 9.0,
            self.y + 10.5,
            label,
            font=self.fonts.sans_bold,
            fontsize=9.2,
            color=COLOR_NAVY,
        )
        rule_y = self.y + 16.0
        self.page.draw_line(
            pymupdf.Point(MARGIN_X, rule_y),
            pymupdf.Point(A4_WIDTH - MARGIN_X, rule_y),
            color=COLOR_BORDER,
            width=0.75,
        )
        self.y = rule_y + 5.0

    def stamp_footers(self) -> None:
        total = len(self.doc)
        footer_rule_y = A4_HEIGHT - MARGIN_BOTTOM + 8.0
        footer_text_y = footer_rule_y + 12.0
        left_text = f"CrashLab AI v3  \u2022  {DISCLAIMER_TEXT}"
        for idx in range(total):
            p = self.doc[idx]
            p.draw_line(
                pymupdf.Point(MARGIN_X, footer_rule_y),
                pymupdf.Point(A4_WIDTH - MARGIN_X, footer_rule_y),
                color=COLOR_BORDER,
                width=0.6,
            )
            self._write_line(
                p,
                MARGIN_X,
                footer_text_y,
                left_text,
                font=self.fonts.sans,
                fontsize=7.0,
                color=COLOR_MUTED,
            )
            page_lbl = f"Page {idx + 1} of {total}"
            pw = self.fonts.sans_bold.text_length(page_lbl, fontsize=7.2)
            self._write_line(
                p,
                A4_WIDTH - MARGIN_X - pw,
                footer_text_y,
                page_lbl,
                font=self.fonts.sans_bold,
                fontsize=7.2,
                color=COLOR_NAVY,
                already_sanitized=True,
            )


def _render_header_and_disclaimer(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
    recipient_label: str,
) -> None:
    fonts = canvas.fonts
    safe_recipient = _sanitize_text(recipient_label.strip() or "Customer Support / Nodal Officer", fonts.sans)

    # 1. Deep Navy Header Banner
    banner_h = 54.0
    banner_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + banner_h)
    canvas.draw_rect(banner_rect, fill=COLOR_NAVY)

    # Left title & subtitle
    canvas._write_line(
        canvas.page,
        MARGIN_X + 12.0,
        canvas.y + 22.0,
        "CrashLab AI \u2014 Forensic Contract Verification Dossier",
        font=fonts.sans_bold,
        fontsize=12.8,
        color=COLOR_WHITE,
    )
    canvas._write_line(
        canvas.page,
        MARGIN_X + 12.0,
        canvas.y + 39.0,
        "Deterministic Python Decimal Audit  \u2022  Cryptographically Linked Primary Contract Evidence",
        font=fonts.sans,
        fontsize=7.8,
        color=COLOR_ICE_TEXT,
    )

    # Right metadata stack (verification_id + UTC verified_at)
    vid_txt = _sanitize_text(f"ID: {verification.verification_id}", fonts.mono_bold, scrub_pii=False)
    ts_txt = _sanitize_text(f"UTC: {_fmt_utc_timestamp(verification.verified_at)}", fonts.mono, scrub_pii=False)
    right_x = A4_WIDTH - MARGIN_X - 12.0
    vid_w = fonts.mono_bold.text_length(vid_txt, fontsize=8.0)
    ts_w = fonts.mono.text_length(ts_txt, fontsize=7.3)
    canvas._write_line(
        canvas.page,
        right_x - vid_w,
        canvas.y + 21.5,
        vid_txt,
        font=fonts.mono_bold,
        fontsize=8.0,
        color=COLOR_WHITE,
        already_sanitized=True,
    )
    canvas._write_line(
        canvas.page,
        right_x - ts_w,
        canvas.y + 36.5,
        ts_txt,
        font=fonts.mono,
        fontsize=7.3,
        color=COLOR_ICE_TEXT,
        already_sanitized=True,
    )
    canvas.y += banner_h

    # 2. Recipient & Scenario Metadata Strip
    direction_lbl = (
        "Cashback / Reward Benefit"
        if verification.financial_direction == "benefit"
        else "Billed Fee / Charge"
    )
    mode_lbl = (
        "Hypothetical Simulation"
        if verification.is_hypothetical_simulation
        else "Official Contract Verification"
    )
    meta_lines_left = _wrap_text(
        f"Recipient: {safe_recipient}",
        fonts.sans_bold,
        8.0,
        CONTENT_WIDTH * 0.56,
    )
    meta_right = (
        f"Category: {_human_label(verification.charge_type.value)}  |  "
        f"Type: {direction_lbl}  |  {mode_lbl}"
    )
    meta_lines_right = _wrap_text(meta_right, fonts.sans, 7.6, CONTENT_WIDTH * 0.42)
    strip_lines = max(len(meta_lines_left), len(meta_lines_right))
    strip_h = max(21.0, strip_lines * 10.5 + 9.0)
    strip_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + strip_h)
    canvas.draw_rect(strip_rect, fill=COLOR_SURFACE, color=COLOR_BORDER, width=0.65)
    canvas.draw_lines(
        meta_lines_left,
        x=MARGIN_X + 10.0,
        y=canvas.y + 5.0,
        font=fonts.sans_bold,
        fontsize=8.0,
        line_height=10.5,
        color=COLOR_INK,
    )
    canvas.draw_lines(
        meta_lines_right,
        x=MARGIN_X + CONTENT_WIDTH * 0.57,
        y=canvas.y + 5.3,
        font=fonts.sans,
        fontsize=7.6,
        line_height=10.5,
        color=COLOR_MUTED,
        align="right",
        box_width=CONTENT_WIDTH * 0.43 - 10.0,
    )
    canvas.y += strip_h + 6.0

    # 3. Prominent Boxed Disclaimer
    disc_lines = _wrap_text(
        f"IMPORTANT NOTICE: {DISCLAIMER_TEXT}",
        fonts.sans_bold,
        8.1,
        CONTENT_WIDTH - 20.0,
        scrub_pii=False,
    )
    disc_h = len(disc_lines) * 10.8 + 10.0
    disc_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + disc_h)
    canvas.draw_rect(disc_rect, fill=COLOR_AMBER_FILL, color=COLOR_AMBER_BORDER, width=1.0)
    # Left accent stripe inside disclaimer box
    canvas.draw_rect(
        pymupdf.Rect(MARGIN_X, canvas.y, MARGIN_X + 4.0, canvas.y + disc_h),
        fill=COLOR_AMBER_BORDER,
    )
    canvas.draw_lines(
        disc_lines,
        x=MARGIN_X + 11.0,
        y=canvas.y + 5.2,
        font=fonts.sans_bold,
        fontsize=8.1,
        line_height=10.8,
        color=COLOR_AMBER_INK,
    )
    canvas.y += disc_h + 6.0


def _render_financial_summary(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
) -> None:
    fonts = canvas.fonts
    is_benefit = verification.financial_direction == "benefit"

    canvas.draw_section_heading("01", "Financial Summary & Applicable Contract Version", min_body_height=120.0)

    # KPI Verdict Strip (5 equal columns)
    ink_col, bdr_col, fill_col = _status_palette(verification.finding_status)
    kpi_items = [
        ("FINDING STATUS", _human_label(verification.finding_status.value).upper(), ink_col),
        ("FINANCIAL IMPACT", _human_label(verification.financial_impact.value).upper(), COLOR_INK),
        ("CONFIDENCE", _human_label(verification.confidence.value).upper(), COLOR_INK),
        ("EVIDENCE QUALITY", _human_label(verification.evidence_quality.value).upper(), COLOR_INK),
        ("COST HORIZON", _human_label(verification.cost_horizon.value).upper(), COLOR_INK),
    ]
    kpi_h = 30.0
    canvas.ensure_space(kpi_h + 20.0)
    col_w = CONTENT_WIDTH / len(kpi_items)
    for idx, (lbl, val, vcol) in enumerate(kpi_items):
        x0 = MARGIN_X + idx * col_w
        cell_rect = pymupdf.Rect(x0, canvas.y, x0 + col_w, canvas.y + kpi_h)
        canvas.draw_rect(
            cell_rect,
            fill=fill_col if idx == 0 else COLOR_SURFACE,
            color=bdr_col if idx == 0 else COLOR_BORDER,
            width=0.9 if idx == 0 else 0.6,
        )
        canvas._write_line(
            canvas.page,
            x0 + 6.0,
            canvas.y + 10.0,
            lbl,
            font=fonts.sans_bold,
            fontsize=6.4,
            color=COLOR_MUTED,
            already_sanitized=True,
        )
        val_lines = _wrap_text(val, fonts.sans_bold, 7.6, col_w - 10.0, scrub_pii=False)
        canvas.draw_lines(
            val_lines[:2],
            x=x0 + 6.0,
            y=canvas.y + 13.0,
            font=fonts.sans_bold,
            fontsize=7.6 if len(val_lines) == 1 else 6.8,
            line_height=8.0,
            color=vcol,
        )
    canvas.y += kpi_h + 5.0

    # Exact Decimal Financial Comparison Table
    if is_benefit:
        rows: list[tuple[str, str, bool]] = [
            (
                "Credited Cashback / Benefit (Reported)",
                _fmt_decimal_inr(verification.reported_charge_inr),
                False,
            ),
            (
                "Expected Cashback / Benefit (Base)",
                _fmt_decimal_inr(verification.expected_base_charge_inr),
                False,
            ),
            (
                "Expected GST on Benefit",
                _fmt_decimal_inr(verification.expected_gst_inr),
                False,
            ),
            (
                "Expected Cashback / Benefit (Total)",
                _fmt_decimal_inr(verification.expected_total_charge_inr),
                False,
            ),
            (
                "Cashback / Benefit Difference (Credited - Expected)",
                _fmt_decimal_inr(verification.monetary_difference_inr),
                True,
            ),
        ]
    else:
        tax_tag = "GST Included" if verification.tax_included_in_reported else "Pre-GST Base"
        rows = [
            (
                f"Billed / Reported Charge ({tax_tag})",
                _fmt_decimal_inr(verification.reported_charge_inr),
                False,
            ),
            (
                "Expected Contractual Charge (Base)",
                _fmt_decimal_inr(verification.expected_base_charge_inr),
                False,
            ),
            (
                "Expected GST",
                _fmt_decimal_inr(verification.expected_gst_inr),
                False,
            ),
            (
                "Expected Contractual Charge (Total incl. GST)",
                _fmt_decimal_inr(verification.expected_total_charge_inr),
                False,
            ),
            (
                "Monetary Difference (Reported - Expected)",
                _fmt_decimal_inr(verification.monetary_difference_inr),
                True,
            ),
        ]

    if verification.waived_expected is not None:
        rows.append(
            (
                "Contractual Fee Waiver Expected",
                "Yes (Waived)" if verification.waived_expected else "No (Not Waived)",
                False,
            )
        )

    # Table header
    tbl_hdr_h = 16.0
    row_h = 15.5
    total_tbl_h = tbl_hdr_h + len(rows) * row_h + 13.0
    canvas.ensure_space(total_tbl_h)

    hdr_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + tbl_hdr_h)
    canvas.draw_rect(hdr_rect, fill=COLOR_NAVY)
    canvas._write_line(
        canvas.page,
        MARGIN_X + 8.0,
        canvas.y + 11.2,
        "FINANCIAL METRIC (EXACT DECIMAL INR)",
        font=fonts.sans_bold,
        fontsize=7.3,
        color=COLOR_WHITE,
        already_sanitized=True,
    )
    amt_hdr = "EXACT AMOUNT (INR)"
    ah_w = fonts.sans_bold.text_length(amt_hdr, fontsize=7.3)
    canvas._write_line(
        canvas.page,
        A4_WIDTH - MARGIN_X - 8.0 - ah_w,
        canvas.y + 11.2,
        amt_hdr,
        font=fonts.sans_bold,
        fontsize=7.3,
        color=COLOR_WHITE,
        already_sanitized=True,
    )
    canvas.y += tbl_hdr_h

    for idx, (label, val_str, is_highlight) in enumerate(rows):
        r_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + row_h)
        if is_highlight:
            row_fill = fill_col
            row_bdr = bdr_col
            lbl_font = fonts.sans_bold
            val_font = fonts.mono_bold
            lbl_color = ink_col
            val_color = ink_col
        else:
            row_fill = COLOR_SURFACE_ALT if idx % 2 == 1 else COLOR_WHITE
            row_bdr = COLOR_BORDER
            lbl_font = fonts.sans
            val_font = fonts.mono
            lbl_color = COLOR_INK
            val_color = COLOR_INK

        canvas.draw_rect(r_rect, fill=row_fill, color=row_bdr, width=0.65 if is_highlight else 0.5)
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            canvas.y + 10.8,
            label,
            font=lbl_font,
            fontsize=8.0,
            color=lbl_color,
        )
        v_clean = _sanitize_text(val_str, val_font, scrub_pii=False)
        vw = val_font.text_length(v_clean, fontsize=8.2)
        canvas._write_line(
            canvas.page,
            A4_WIDTH - MARGIN_X - 8.0 - vw,
            canvas.y + 10.8,
            v_clean,
            font=val_font,
            fontsize=8.2,
            color=val_color,
            already_sanitized=True,
        )
        canvas.y += row_h

    # Compact Rounding Policy footnote
    rp = verification.rounding_policy
    rp_txt = (
        f"Rounding Policy: {rp.currency} exact Python Decimal ({rp.decimal_places} dp, {rp.mode})  |  "
        f"Version Match: {verification.version_match_status.value}"
    )
    canvas._write_line(
        canvas.page,
        MARGIN_X + 2.0,
        canvas.y + 9.0,
        rp_txt,
        font=fonts.sans_italic,
        fontsize=6.9,
        color=COLOR_MUTED,
    )
    canvas.y += 14.0

    # Plain-English Executive Verdict & Gemini Summary Card (prominently on Page 1!)
    _render_executive_verdict_card(canvas, verification)

    # Applicable Contract Version Sub-Table
    _render_contract_version_block(canvas, verification.applicable_contract_version, verification)


def _render_executive_verdict_card(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
) -> None:
    """Render high-readability Executive Verdict & Plain-Language Summary card on Page 1."""
    fonts = canvas.fonts
    ink_col, bdr_col, fill_col = _status_palette(verification.finding_status)
    headline = _build_executive_headline(verification)
    hier_note = _resolve_hierarchical_note(verification)

    carbon = verification.carbon_synthesis
    has_carbon = bool(carbon is not None and carbon.plain_language_assessment.strip())
    source_badge = "EXECUTIVE VERDICT  \u2022  GEMINI SUMMARY" if has_carbon else "EXECUTIVE VERDICT  \u2022  PLAIN-ENGLISH SUMMARY"

    humanized_reason = _humanize_rationale_text(
        verification.abstention_or_status_reason, verification
    )

    inner_w = CONTENT_WIDTH - 20.0
    headline_lines = _wrap_text(headline, fonts.sans_bold, 8.7, inner_w - 155.0)
    hier_lines = (
        _wrap_text(f"Contract Resolution: {hier_note}", fonts.sans_bold, 7.6, inner_w)
        if hier_note
        else []
    )

    reason_bullets: list[list[str]] = []
    basis_lines: list[str] = []
    if has_carbon and carbon is not None:
        summary_text = _humanize_rationale_text(
            carbon.plain_language_assessment.strip(), verification
        )
        summary_lines = _wrap_text(summary_text, fonts.sans, 8.0, inner_w)
        for item in carbon.reasons[:3]:
            cleaned_item = _humanize_rationale_text(item.strip(), verification)
            if cleaned_item:
                reason_bullets.append(
                    _wrap_text(f"\u2022  {cleaned_item}", fonts.sans, 7.5, inner_w - 6.0)
                )
        if humanized_reason and humanized_reason.lower() not in summary_text.lower():
            basis_lines = _wrap_text(
                f"Audit Basis: {humanized_reason}", fonts.sans_italic, 7.3, inner_w
            )
    else:
        summary_parts: list[str] = []
        if humanized_reason:
            summary_parts.append(humanized_reason)
        if verification.applicable_rule_summary:
            human_rule = _humanize_rationale_text(
                verification.applicable_rule_summary.strip(), verification
            )
            if human_rule and human_rule.lower() not in humanized_reason.lower():
                summary_parts.append(
                    f"Governing Term ({_human_contract_title(verification)}): {human_rule}"
                )
        summary_text = "  ".join(summary_parts) or "Deterministic verification completed."
        summary_lines = _wrap_text(summary_text, fonts.sans, 8.0, inner_w)

    hdr_h = max(18.5, len(headline_lines) * 10.6 + 7.5)
    body_h = 8.0
    if hier_lines:
        body_h += len(hier_lines) * 9.8 + 3.5
    body_h += len(summary_lines) * 10.3 + 2.0
    for b_lines in reason_bullets:
        body_h += len(b_lines) * 9.5 + 1.5
    if basis_lines:
        body_h += len(basis_lines) * 9.2 + 3.0
    card_h = hdr_h + body_h

    canvas.ensure_space(card_h + 6.0)
    top = canvas.y

    # Outer card + header + crisp left accent stripe
    canvas.draw_rect(
        pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + card_h),
        fill=COLOR_WHITE,
        color=bdr_col,
        width=0.95,
    )
    canvas.draw_rect(
        pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + hdr_h),
        fill=fill_col,
        color=bdr_col,
        width=0.65,
    )
    canvas.draw_rect(
        pymupdf.Rect(MARGIN_X, top, MARGIN_X + 4.0, top + card_h),
        fill=bdr_col,
    )

    canvas.draw_lines(
        headline_lines,
        x=MARGIN_X + 11.0,
        y=top + 4.2,
        font=fonts.sans_bold,
        fontsize=8.7,
        line_height=10.6,
        color=ink_col,
    )
    bw = fonts.sans_bold.text_length(source_badge, fontsize=6.5)
    canvas._write_line(
        canvas.page,
        A4_WIDTH - MARGIN_X - 8.0 - bw,
        top + 11.8,
        source_badge,
        font=fonts.sans_bold,
        fontsize=6.5,
        color=COLOR_MUTED,
        already_sanitized=True,
    )

    cur_y = top + hdr_h + 4.5
    if hier_lines:
        cur_y = canvas.draw_lines(
            hier_lines,
            x=MARGIN_X + 11.0,
            y=cur_y,
            font=fonts.sans_bold,
            fontsize=7.6,
            line_height=9.8,
            color=COLOR_SLATE_BLUE,
        )
        cur_y += 3.5

    cur_y = canvas.draw_lines(
        summary_lines,
        x=MARGIN_X + 11.0,
        y=cur_y,
        font=fonts.sans,
        fontsize=8.0,
        line_height=10.3,
        color=COLOR_INK,
    )
    cur_y += 2.0

    for b_lines in reason_bullets:
        cur_y = canvas.draw_lines(
            b_lines,
            x=MARGIN_X + 15.0,
            y=cur_y,
            font=fonts.sans,
            fontsize=7.5,
            line_height=9.5,
            color=COLOR_INK,
        )
        cur_y += 1.5

    if basis_lines:
        cur_y += 1.5
        canvas.draw_lines(
            basis_lines,
            x=MARGIN_X + 11.0,
            y=cur_y,
            font=fonts.sans_italic,
            fontsize=7.3,
            line_height=9.2,
            color=COLOR_MUTED,
        )

    canvas.y = top + card_h + 6.0


def _render_contract_version_block(
    canvas: _DossierCanvas,
    version: ContractVersionSummary | None,
    verification: ChargeVerificationResponse,
) -> None:
    fonts = canvas.fonts
    label_w = 132.0
    val_w = CONTENT_WIDTH - label_w - 16.0

    if version is None:
        kv_rows = [
            ("Contract Version", "No verified contract version matched"),
            ("Version Match Status", verification.version_match_status.value),
        ]
    else:
        eff_from = version.effective_from.isoformat() if version.effective_from else "Unspecified"
        eff_until = version.effective_until.isoformat() if version.effective_until else "Open / Present"
        product_str = (
            f"{version.product_name} (Variant: {version.variant})"
            if version.variant
            else version.product_name
        )
        kv_rows = [
            ("Issuer & Product", f"{version.issuer}  \u2014  {product_str}"),
            (
                "Effective Window",
                f"{eff_from} -> {eff_until}  |  Document Kind: {version.document_kind.value}  |  Provenance: {version.provenance.value}",
            ),
            ("Document ID", version.document_id),
            ("Document SHA-256", version.document_sha256),
        ]
        if version.source_url:
            kv_rows.append(("Official Source URL", version.source_url))
        if verification.applicable_rule_summary:
            kv_rows.append(
                (
                    "Governing Rule",
                    _humanize_rationale_text(verification.applicable_rule_summary, verification),
                )
            )
        elif verification.applicable_rule_id:
            kv_rows.append(("Governing Rule", verification.applicable_rule_id))

    # Pre-wrap every row to measure exact height
    prepared: list[tuple[str, list[str], pymupdf.Font, float]] = []
    block_h = 15.5  # sub-header
    for k, v in kv_rows:
        use_mono = k in {"Document SHA-256", "Document ID"}
        vfont = fonts.mono if use_mono else fonts.sans
        vsize = 7.2 if use_mono else 7.6
        wrapped = _wrap_text(v, vfont, vsize, val_w)
        prepared.append((k, wrapped, vfont, vsize))
        block_h += max(13.8, len(wrapped) * 9.4 + 4.5)

    canvas.ensure_space(block_h + 5.0)
    sub_hdr = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + 15.5)
    canvas.draw_rect(sub_hdr, fill=COLOR_SURFACE, color=COLOR_BORDER, width=0.65)
    canvas._write_line(
        canvas.page,
        MARGIN_X + 8.0,
        canvas.y + 10.8,
        "APPLICABLE CONTRACT VERSION & CRYPTOGRAPHIC PROVENANCE",
        font=fonts.sans_bold,
        fontsize=7.2,
        color=COLOR_NAVY,
        already_sanitized=True,
    )
    canvas.y += 15.5

    for idx, (k, lines, vfont, vsize) in enumerate(prepared):
        rh = max(13.8, len(lines) * 9.4 + 4.5)
        canvas.ensure_space(rh)
        rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + rh)
        canvas.draw_rect(
            rect,
            fill=COLOR_WHITE if idx % 2 == 0 else COLOR_SURFACE_ALT,
            color=COLOR_BORDER,
            width=0.5,
        )
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            canvas.y + 10.0,
            k,
            font=fonts.sans_bold,
            fontsize=7.5,
            color=COLOR_MUTED,
        )
        canvas.draw_lines(
            lines,
            x=MARGIN_X + label_w,
            y=canvas.y + 2.6,
            font=vfont,
            fontsize=vsize,
            line_height=9.4,
            color=COLOR_INK,
        )
        canvas.y += rh
    canvas.y += 5.0


def _render_calculation_trace(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
) -> None:
    fonts = canvas.fonts
    canvas.draw_section_heading("02", "Deterministic Calculation Trace", min_body_height=54.0)

    if not verification.calculation_steps:
        note_h = 22.0
        canvas.ensure_space(note_h)
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + note_h),
            fill=COLOR_SURFACE,
            color=COLOR_BORDER,
            width=0.6,
        )
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            canvas.y + 14.0,
            "No calculation steps executed (verification abstained or not applicable).",
            font=fonts.sans_italic,
            fontsize=8.0,
            color=COLOR_MUTED,
        )
        canvas.y += note_h + 6.0
    else:
        col_step = 90.0
        col_formula = 227.0
        col_val = 70.0
        col_rule = CONTENT_WIDTH - col_step - col_formula - col_val  # 136.0

        def _draw_trace_header() -> None:
            hdr_h = 16.5
            canvas.draw_rect(
                pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + hdr_h),
                fill=COLOR_NAVY,
            )
            xs = [MARGIN_X, MARGIN_X + col_step, MARGIN_X + col_step + col_formula, MARGIN_X + col_step + col_formula + col_val]
            hdrs = [("STEP", "left", col_step), ("FORMULA (VERBATIM)", "left", col_formula), ("VALUE", "right", col_val), ("RULE ID", "left", col_rule)]
            for cx, (ht, align, cw) in zip(xs, hdrs):
                if align == "right":
                    hw = fonts.mono_bold.text_length(ht, fontsize=7.2)
                    tx = cx + cw - 6.0 - hw
                else:
                    tx = cx + 6.0
                canvas._write_line(
                    canvas.page,
                    tx,
                    canvas.y + 11.4,
                    ht,
                    font=fonts.mono_bold,
                    fontsize=7.2,
                    color=COLOR_WHITE,
                    already_sanitized=True,
                )
            canvas.y += hdr_h

        canvas.ensure_space(38.0)
        _draw_trace_header()

        line_h = 9.6
        for idx, step in enumerate(verification.calculation_steps):
            step_lines = _wrap_text(step.step, fonts.mono_bold, 7.4, col_step - 10.0, scrub_pii=False)
            form_lines = _wrap_text(step.formula, fonts.mono, 7.4, col_formula - 10.0, scrub_pii=False)
            val_lines = _wrap_text(step.value, fonts.mono_bold, 7.6, col_val - 10.0, scrub_pii=False)
            rule_lines = _wrap_text(step.rule_id or "-", fonts.mono, 7.2, col_rule - 10.0, scrub_pii=False)

            max_lines = max(len(step_lines), len(form_lines), len(val_lines), len(rule_lines))
            rh = max(16.0, max_lines * line_h + 6.5)

            if canvas.y + rh > canvas.bottom_y:
                canvas._new_page(is_first=False)
                _draw_trace_header()

            r_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + rh)
            canvas.draw_rect(
                r_rect,
                fill=COLOR_SURFACE if idx % 2 == 0 else COLOR_WHITE,
                color=COLOR_BORDER,
                width=0.55,
            )
            # Subtle vertical column dividers
            x1 = MARGIN_X + col_step
            x2 = x1 + col_formula
            x3 = x2 + col_val
            for vx in (x1, x2, x3):
                canvas.page.draw_line(
                    pymupdf.Point(vx, canvas.y),
                    pymupdf.Point(vx, canvas.y + rh),
                    color=COLOR_BORDER,
                    width=0.45,
                )

            canvas.draw_lines(step_lines, x=MARGIN_X + 5.0, y=canvas.y + 3.5, font=fonts.mono_bold, fontsize=7.4, line_height=line_h, color=COLOR_NAVY)
            canvas.draw_lines(form_lines, x=x1 + 5.0, y=canvas.y + 3.5, font=fonts.mono, fontsize=7.4, line_height=line_h, color=COLOR_INK)
            canvas.draw_lines(
                val_lines,
                x=x2 + 5.0,
                y=canvas.y + 3.5,
                font=fonts.mono_bold,
                fontsize=7.6,
                line_height=line_h,
                color=COLOR_SLATE_BLUE,
                align="right",
                box_width=col_val - 10.0,
            )
            canvas.draw_lines(rule_lines, x=x3 + 5.0, y=canvas.y + 3.5, font=fonts.mono, fontsize=7.2, line_height=line_h, color=COLOR_MUTED)
            canvas.y += rh
        canvas.y += 5.0

    # Compact Contractual Exceptions / Missing Information notes when present
    if verification.relevant_exceptions or verification.missing_information:
        note_parts: list[str] = []
        if verification.relevant_exceptions:
            note_parts.append(
                "Contractual Exceptions / Prerequisites: "
                + " ; ".join(verification.relevant_exceptions)
            )
        if verification.missing_information:
            note_parts.append(
                "Missing Information: " + ", ".join(verification.missing_information)
            )
        combined_lines = _wrap_text("\n".join(note_parts), fonts.sans, 7.5, CONTENT_WIDTH - 14.0)
        nh = len(combined_lines) * 9.8 + 8.0
        canvas.ensure_space(nh + 4.0)
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + nh),
            fill=COLOR_BLUE_FILL,
            color=COLOR_BLUE_BORDER,
            width=0.6,
        )
        canvas.draw_lines(
            combined_lines,
            x=MARGIN_X + 7.0,
            y=canvas.y + 4.2,
            font=fonts.sans,
            fontsize=7.5,
            line_height=9.8,
            color=COLOR_BLUE_INK,
        )
        canvas.y += nh + 5.0


def _render_primary_exhibits(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
    registry: ContractRegistry | None,
    settings: Settings | None,
) -> None:
    fonts = canvas.fonts
    canvas.draw_section_heading(
        "03",
        "Exhibit A \u2014 Primary Contractual Evidence (PDF Clause Crops)",
        min_body_height=90.0,
    )

    if not verification.evidence_references:
        box_h = 22.0
        canvas.ensure_space(box_h)
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + box_h),
            fill=COLOR_SURFACE,
            color=COLOR_BORDER,
            width=0.6,
        )
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            canvas.y + 14.0,
            "No primary contractual evidence excerpts were attached to this verification.",
            font=fonts.sans_italic,
            fontsize=8.0,
            color=COLOR_MUTED,
        )
        canvas.y += box_h + 6.0
        return

    fallback_sha = (
        verification.applicable_contract_version.document_sha256
        if verification.applicable_contract_version
        else None
    )
    fallback_url = (
        verification.applicable_contract_version.source_url
        if verification.applicable_contract_version
        else None
    )

    total_refs = len(verification.evidence_references)
    for idx, ev in enumerate(verification.evidence_references, start=1):
        label_suffix = f".{idx}" if total_refs > 1 else ""
        exhibit_title = f"EXHIBIT A{label_suffix}  \u2014  Page {ev.page_number}"
        strategy_str = ev.match_strategy or "verbatim_quote"
        if ev.is_approximate_match:
            strategy_str += " (approximate)"
        sha_str = ev.document_sha256 or fallback_sha or "Unavailable"
        url_str = ev.source_url or fallback_url

        png_bytes = _resolve_evidence_crop_bytes(ev, registry, settings)
        png_dims = _parse_png_dimensions(png_bytes) if png_bytes else None

        inner_w = CONTENT_WIDTH - 16.0
        meta_text = f"Document: {ev.document_id}  |  Match Strategy: {strategy_str}  |  Rule: {ev.rule_id or 'N/A'}\nSHA-256: {sha_str}"
        if url_str:
            meta_text += f"\nOfficial Source URL: {url_str}"
        meta_lines = _wrap_text(meta_text, fonts.mono, 7.0, inner_w)

        quote_prefix = (
            "Verbatim Clause Excerpt: "
            if png_dims is not None
            else "Verbatim Clause Excerpt (PDF pixel crop unavailable on disk): "
        )
        quote_lines = _wrap_text(
            f'{quote_prefix}"{ev.source_quote}"',
            fonts.sans_italic if png_dims is not None else fonts.sans,
            7.5 if png_dims is not None else 8.0,
            inner_w - 8.0,
        )

        # Compute exact card height BEFORE drawing so card never splits or overlaps
        hdr_h = 17.5
        meta_h = len(meta_lines) * 9.0 + 7.0
        img_draw_w, img_draw_h = (0.0, 0.0)
        img_section_h = 0.0
        if png_dims is not None:
            img_draw_w, img_draw_h = _fit_image_dimensions(
                png_dims[0], png_dims[1], max_w=inner_w - 8.0, max_h=120.0, max_upscale=1.08
            )
            img_section_h = img_draw_h + 10.0
        quote_box_h = len(quote_lines) * (9.4 if png_dims is not None else 10.2) + 7.0
        card_h = hdr_h + meta_h + img_section_h + quote_box_h + 6.0

        canvas.ensure_space(card_h + 4.0)
        card_top = canvas.y
        card_rect = pymupdf.Rect(MARGIN_X, card_top, A4_WIDTH - MARGIN_X, card_top + card_h)
        canvas.draw_rect(card_rect, fill=COLOR_WHITE, color=COLOR_DARK_BORDER, width=0.8)

        # Header strip
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, card_top, A4_WIDTH - MARGIN_X, card_top + hdr_h),
            fill=COLOR_SURFACE,
            color=COLOR_BORDER,
            width=0.5,
        )
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            card_top + 12.0,
            exhibit_title,
            font=fonts.sans_bold,
            fontsize=8.2,
            color=COLOR_NAVY,
        )
        badge_txt = "EMBEDDED PDF PIXEL CROP" if png_dims is not None else "VERBATIM TEXT FALLBACK"
        bw = fonts.sans_bold.text_length(badge_txt, fontsize=6.8)
        canvas._write_line(
            canvas.page,
            A4_WIDTH - MARGIN_X - 8.0 - bw,
            card_top + 11.8,
            badge_txt,
            font=fonts.sans_bold,
            fontsize=6.8,
            color=COLOR_SLATE_BLUE if png_dims is not None else COLOR_AMBER_INK,
            already_sanitized=True,
        )

        cur_y = card_top + hdr_h + 4.0
        cur_y = canvas.draw_lines(
            meta_lines,
            x=MARGIN_X + 8.0,
            y=cur_y,
            font=fonts.mono,
            fontsize=7.0,
            line_height=9.0,
            color=COLOR_MUTED,
        )
        cur_y += 3.0

        # Real embedded PNG image XObject
        if png_bytes is not None and png_dims is not None:
            frame_x0 = MARGIN_X + 8.0 + max(0.0, (inner_w - (img_draw_w + 6.0)) / 2.0)
            frame_rect = pymupdf.Rect(
                frame_x0, cur_y, frame_x0 + img_draw_w + 6.0, cur_y + img_draw_h + 6.0
            )
            canvas.draw_rect(frame_rect, fill=COLOR_WHITE, color=COLOR_SLATE_BLUE, width=0.8)
            img_rect = pymupdf.Rect(
                frame_x0 + 3.0, cur_y + 3.0, frame_x0 + 3.0 + img_draw_w, cur_y + 3.0 + img_draw_h
            )
            canvas.page.insert_image(img_rect, stream=png_bytes, keep_proportion=True)
            cur_y = frame_rect.y1 + 4.0

        # Verbatim quote box (caption under crop OR primary fallback box when crop absent)
        q_rect = pymupdf.Rect(MARGIN_X + 8.0, cur_y, A4_WIDTH - MARGIN_X - 8.0, cur_y + quote_box_h)
        canvas.draw_rect(
            q_rect,
            fill=COLOR_SURFACE_ALT if png_dims is not None else COLOR_AMBER_FILL,
            color=COLOR_BORDER if png_dims is not None else COLOR_AMBER_BORDER,
            width=0.55,
        )
        canvas.draw_lines(
            quote_lines,
            x=MARGIN_X + 12.0,
            y=cur_y + 3.5,
            font=fonts.sans_italic if png_dims is not None else fonts.sans,
            fontsize=7.5 if png_dims is not None else 8.0,
            line_height=9.4 if png_dims is not None else 10.2,
            color=COLOR_INK,
        )

        canvas.y = card_top + card_h + 5.0


def _render_conflict_exhibits(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
    registry: ContractRegistry | None,
    settings: Settings | None,
) -> None:
    if not verification.conflicting_clauses:
        return

    fonts = canvas.fonts
    canvas.draw_section_heading(
        "03B",
        "Exhibit B \u2014 Conflicting Clauses Detected in Contract",
        min_body_height=95.0,
    )

    fallback_doc_id = (
        verification.applicable_contract_version.document_id
        if verification.applicable_contract_version
        else (
            verification.evidence_references[0].document_id
            if verification.evidence_references
            else None
        )
    )

    col_gap = 8.0
    col_w = (CONTENT_WIDTH - 16.0 - col_gap) / 2.0

    for idx, conflict in enumerate(verification.conflicting_clauses, start=1):
        is_blocking = (
            conflict.is_blocking or conflict.conflict_severity == "blocking_rule_conflict"
        )
        sev_ink = COLOR_RED_INK if is_blocking else COLOR_AMBER_INK
        sev_bdr = COLOR_RED_BORDER if is_blocking else COLOR_AMBER_BORDER
        sev_fill = COLOR_RED_FILL if is_blocking else COLOR_AMBER_FILL
        sev_label = (
            f"BLOCKING RULE CONFLICT ({conflict.conflict_severity})"
            if is_blocking
            else f"DOCUMENT METADATA WARNING ({conflict.conflict_severity})"
        )

        png_a = _resolve_conflict_crop_bytes(
            fallback_document_id=fallback_doc_id,
            page_number=conflict.page_a,
            quote=conflict.quote_a,
            crop_url=conflict.crop_url_a,
            registry=registry,
            settings=settings,
        )
        png_b = _resolve_conflict_crop_bytes(
            fallback_document_id=fallback_doc_id,
            page_number=conflict.page_b,
            quote=conflict.quote_b,
            crop_url=conflict.crop_url_b,
            registry=registry,
            settings=settings,
        )
        dims_a = _parse_png_dimensions(png_a) if png_a else None
        dims_b = _parse_png_dimensions(png_b) if png_b else None

        sum_lines = _wrap_text(
            f"Dimension: {conflict.conflict_dimension} ({conflict.rule_type}) \u2014 {conflict.summary}",
            fonts.sans,
            7.7,
            CONTENT_WIDTH - 16.0,
        )

        def _measure_clause_col(
            page_num: int,
            rule_id: str,
            quote: str,
            value: str,
            dims: tuple[int, int] | None,
        ) -> tuple[float, list[str], list[str], tuple[float, float]]:
            h_txt = f"Page {page_num}  |  Rule: {rule_id}"
            h_lines = _wrap_text(h_txt, fonts.mono_bold, 7.0, col_w - 10.0, scrub_pii=False)
            q_lines = _wrap_text(f'"{quote}"\nValue: {value}', fonts.sans, 7.3, col_w - 10.0)
            dw, dh = (0.0, 0.0)
            img_h = 0.0
            if dims is not None:
                dw, dh = _fit_image_dimensions(
                    dims[0], dims[1], max_w=col_w - 14.0, max_h=66.0, max_upscale=1.08
                )
                img_h = dh + 8.0
            total_h = 13.5 + len(h_lines) * 8.8 + img_h + len(q_lines) * 9.0 + 8.0
            return (total_h, h_lines, q_lines, (dw, dh))

        ha, hl_a, ql_a, sz_a = _measure_clause_col(
            conflict.page_a, conflict.rule_a_id, conflict.quote_a, conflict.value_a, dims_a
        )
        hb, hl_b, ql_b, sz_b = _measure_clause_col(
            conflict.page_b, conflict.rule_b_id, conflict.quote_b, conflict.value_b, dims_b
        )
        col_h = max(ha, hb)

        hdr_h = 18.0
        sum_h = len(sum_lines) * 9.8 + 8.0
        card_h = hdr_h + sum_h + col_h + 10.0

        canvas.ensure_space(card_h + 4.0)
        top = canvas.y
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + card_h),
            fill=COLOR_WHITE,
            color=sev_bdr,
            width=0.9,
        )
        # Severity header bar
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + hdr_h),
            fill=sev_fill,
            color=sev_bdr,
            width=0.6,
        )
        suffix = f".{idx}" if len(verification.conflicting_clauses) > 1 else ""
        canvas._write_line(
            canvas.page,
            MARGIN_X + 8.0,
            top + 12.2,
            f"EXHIBIT B{suffix}  \u2014  {sev_label}",
            font=fonts.sans_bold,
            fontsize=7.8,
            color=sev_ink,
        )

        cur_y = top + hdr_h + 4.0
        cur_y = canvas.draw_lines(
            sum_lines,
            x=MARGIN_X + 8.0,
            y=cur_y,
            font=fonts.sans,
            fontsize=7.7,
            line_height=9.8,
            color=COLOR_INK,
        )
        cur_y += 4.0

        # Draw Clause A (left) and Clause B (right) side-by-side
        clause_specs = [
            ("CLAUSE A", MARGIN_X + 8.0, hl_a, ql_a, png_a, dims_a, sz_a),
            ("CLAUSE B", MARGIN_X + 8.0 + col_w + col_gap, hl_b, ql_b, png_b, dims_b, sz_b),
        ]
        for tag, cx, h_lines, q_lines, png_data, dims, (dw, dh) in clause_specs:
            sub_rect = pymupdf.Rect(cx, cur_y, cx + col_w, cur_y + col_h)
            canvas.draw_rect(sub_rect, fill=COLOR_SURFACE_ALT, color=COLOR_BORDER, width=0.6)
            canvas.draw_rect(
                pymupdf.Rect(cx, cur_y, cx + col_w, cur_y + 13.5),
                fill=COLOR_SURFACE,
                color=COLOR_BORDER,
                width=0.5,
            )
            canvas._write_line(
                canvas.page,
                cx + 5.0,
                cur_y + 9.6,
                tag,
                font=fonts.sans_bold,
                fontsize=7.0,
                color=COLOR_NAVY,
                already_sanitized=True,
            )
            sy = cur_y + 15.0
            sy = canvas.draw_lines(
                h_lines,
                x=cx + 5.0,
                y=sy,
                font=fonts.mono_bold,
                fontsize=7.0,
                line_height=8.8,
                color=COLOR_SLATE_BLUE,
            )
            sy += 2.0
            if png_data is not None and dims is not None:
                ix = cx + max(5.0, (col_w - (dw + 4.0)) / 2.0)
                f_rect = pymupdf.Rect(ix, sy, ix + dw + 4.0, sy + dh + 4.0)
                canvas.draw_rect(f_rect, fill=COLOR_WHITE, color=sev_bdr, width=0.65)
                i_rect = pymupdf.Rect(ix + 2.0, sy + 2.0, ix + 2.0 + dw, sy + 2.0 + dh)
                canvas.page.insert_image(i_rect, stream=png_data, keep_proportion=True)
                sy = f_rect.y1 + 3.0
            canvas.draw_lines(
                q_lines,
                x=cx + 5.0,
                y=sy,
                font=fonts.sans,
                fontsize=7.3,
                line_height=9.0,
                color=COLOR_INK,
            )

        canvas.y = top + card_h + 5.0


def _rbi_skipped_footnote(skipped_count: int) -> str:
    verb = "rule was" if skipped_count == 1 else "rules were"
    return (
        f"Note: {skipped_count} additional curated RBI Master Direction {verb} "
        "not applicable or lacked scenario triggers for this check."
    )


def _render_regulatory_findings(
    canvas: _DossierCanvas,
    findings: list[RegulatoryFinding],
    verification: ChargeVerificationResponse,
) -> None:
    fonts = canvas.fonts
    canvas.draw_section_heading(
        "04",
        "Applicable Curated RBI Master Direction Clause(s)",
        min_body_height=38.0,
    )

    triggered = [
        rf
        for rf in findings
        if rf.status
        in (
            RegulatoryFindingStatus.CONSISTENT,
            RegulatoryFindingStatus.POTENTIAL_INCONSISTENCY,
        )
    ]
    skipped_count = len(findings) - len(triggered)

    if not triggered:
        msg = (
            "No curated RBI Master Direction clauses were triggered for this scenario. "
            + _rbi_skipped_footnote(skipped_count)
            if skipped_count > 0
            else "No curated RBI Master Direction clauses were triggered for this charge type and input set."
        )
        msg_lines = _wrap_text(msg, fonts.sans_italic, 7.6, CONTENT_WIDTH - 16.0)
        nh = max(21.0, len(msg_lines) * 9.8 + 8.0)
        canvas.ensure_space(nh)
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + nh),
            fill=COLOR_SURFACE,
            color=COLOR_BORDER,
            width=0.6,
        )
        canvas.draw_lines(
            msg_lines,
            x=MARGIN_X + 8.0,
            y=canvas.y + 4.5,
            font=fonts.sans_italic,
            fontsize=7.6,
            line_height=9.8,
            color=COLOR_MUTED,
        )
        canvas.y += nh + 6.0
        return

    inner_w = CONTENT_WIDTH - 16.0
    for rf in triggered:
        status_val = rf.status.value
        if status_val == "potential_inconsistency":
            s_ink, s_bdr, s_fill = COLOR_RED_INK, COLOR_RED_BORDER, COLOR_RED_FILL
        elif status_val == "consistent":
            s_ink, s_bdr, s_fill = COLOR_GREEN_INK, COLOR_GREEN_BORDER, COLOR_GREEN_FILL
        else:
            s_ink, s_bdr, s_fill = COLOR_AMBER_INK, COLOR_AMBER_BORDER, COLOR_AMBER_FILL

        title_lines = _wrap_text(
            f"{rf.rbi_rule_id}  \u2014  {rf.title}",
            fonts.sans_bold,
            8.0,
            inner_w - 115.0,
        )
        ref_lines = _wrap_text(
            f"Paragraph: {rf.paragraph_reference}  |  Circular: {rf.circular_reference}  |  Effective: {rf.effective_date.isoformat()}\n"
            f"Official RBI Source: {rf.official_source_url}",
            fonts.mono,
            7.0,
            inner_w,
        )
        clean_rationale = _humanize_rationale_text(rf.rationale, verification)
        rat_lines = _wrap_text(f"Assessment Rationale: {clean_rationale}", fonts.sans, 7.7, inner_w)

        hdr_h = max(17.5, len(title_lines) * 10.0 + 7.0)
        body_h = len(ref_lines) * 9.2 + len(rat_lines) * 10.0 + 11.0
        card_h = hdr_h + body_h

        canvas.ensure_space(card_h + 4.0)
        top = canvas.y
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + card_h),
            fill=COLOR_WHITE,
            color=COLOR_BORDER,
            width=0.75,
        )
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, top, A4_WIDTH - MARGIN_X, top + hdr_h),
            fill=s_fill,
            color=s_bdr,
            width=0.6,
        )
        canvas.draw_lines(
            title_lines,
            x=MARGIN_X + 8.0,
            y=top + 4.0,
            font=fonts.sans_bold,
            fontsize=8.0,
            line_height=10.0,
            color=COLOR_NAVY,
        )
        st_lbl = status_val.upper().replace("_", " ")
        sw = fonts.sans_bold.text_length(st_lbl, fontsize=7.0)
        canvas._write_line(
            canvas.page,
            A4_WIDTH - MARGIN_X - 8.0 - sw,
            top + 11.5,
            st_lbl,
            font=fonts.sans_bold,
            fontsize=7.0,
            color=s_ink,
            already_sanitized=True,
        )

        cur_y = top + hdr_h + 4.0
        cur_y = canvas.draw_lines(
            ref_lines,
            x=MARGIN_X + 8.0,
            y=cur_y,
            font=fonts.mono,
            fontsize=7.0,
            line_height=9.2,
            color=COLOR_MUTED,
        )
        cur_y += 3.0
        canvas.draw_lines(
            rat_lines,
            x=MARGIN_X + 8.0,
            y=cur_y,
            font=fonts.sans,
            fontsize=7.7,
            line_height=10.0,
            color=COLOR_INK,
        )
        canvas.y = top + card_h + 5.0

    if skipped_count > 0:
        fn_lines = _wrap_text(
            _rbi_skipped_footnote(skipped_count),
            fonts.sans_italic,
            7.2,
            CONTENT_WIDTH - 4.0,
            scrub_pii=False,
        )
        fn_h = len(fn_lines) * 9.2 + 4.0
        canvas.ensure_space(fn_h)
        canvas.draw_lines(
            fn_lines,
            x=MARGIN_X + 2.0,
            y=canvas.y,
            font=fonts.sans_italic,
            fontsize=7.2,
            line_height=9.2,
            color=COLOR_MUTED,
        )
        canvas.y += fn_h + 2.0


def _render_clarification_draft(
    canvas: _DossierCanvas,
    verification: ChargeVerificationResponse,
    recipient_label: str,
) -> None:
    fonts = canvas.fonts
    canvas.draw_section_heading(
        "05",
        "Consumer Clarification Request Draft (Neutral & Redacted)",
        min_body_height=72.0,
    )

    safe_recipient = redact_sensitive_text(
        recipient_label.strip() or "Customer Support / Nodal Officer — Credit Cards"
    )
    if (
        verification.carbon_synthesis is not None
        and verification.carbon_synthesis.consumer_clarification_request_text.strip()
    ):
        raw_draft = verification.carbon_synthesis.consumer_clarification_request_text
        source_tag = f"Source: Gemini Carbon Synthesis ({verification.carbon_synthesis.model_id})"
    else:
        raw_draft = _humanize_rationale_text(
            verification.consumer_clarification_template, verification
        )
        source_tag = "Source: Deterministic Evidence-Grounded Template"

    # Strictly scrub draft text for sensitive payment/credential tokens
    scrubbed_draft = redact_sensitive_text(raw_draft.strip())
    full_draft = f"To: {safe_recipient}  |  {source_tag}\n\n{scrubbed_draft}"

    inner_w = CONTENT_WIDTH - 18.0
    font_sz = 7.6
    line_h = 9.4
    blank_h = 5.0
    all_lines = _wrap_text(full_draft, fonts.sans, font_sz, inner_w, scrub_pii=True)

    # Render across 1 or more cleanly bordered page boxes so text NEVER overlaps footer
    idx = 0
    total_lines = len(all_lines)
    while idx < total_lines:
        avail = canvas.remaining_height
        if avail < 46.0:
            canvas._new_page(is_first=False)
            avail = canvas.remaining_height

        # Pack as many lines as fit strictly inside avail (accounting for compact blank-line height)
        used_h = 10.0
        end_idx = idx
        while end_idx < total_lines:
            step_h = blank_h if all_lines[end_idx] == "" else line_h
            if end_idx > idx and used_h + step_h > avail:
                break
            used_h += step_h
            end_idx += 1

        chunk = all_lines[idx:end_idx]
        box_h = used_h
        box_rect = pymupdf.Rect(MARGIN_X, canvas.y, A4_WIDTH - MARGIN_X, canvas.y + box_h)
        canvas.draw_rect(box_rect, fill=COLOR_SURFACE_ALT, color=COLOR_DARK_BORDER, width=0.75)
        canvas.draw_rect(
            pymupdf.Rect(MARGIN_X, canvas.y, MARGIN_X + 3.0, canvas.y + box_h),
            fill=COLOR_NAVY,
        )
        cur_y = canvas.y + 5.0
        tw = pymupdf.TextWriter(canvas.page.rect, color=COLOR_INK)
        has_any = False
        for line in chunk:
            if line:
                tw.append((MARGIN_X + 10.0, cur_y + font_sz * 0.84), line, font=fonts.sans, fontsize=font_sz)
                has_any = True
                cur_y += line_h
            else:
                cur_y += blank_h
        if has_any:
            tw.write_text(canvas.page)

        canvas.y += box_h + 5.0
        idx = end_idx
        if idx < total_lines:
            canvas._new_page(is_first=False)


def generate_forensic_dossier_pdf(
    verification: ChargeVerificationResponse,
    *,
    recipient_label: str = "Customer Support / Nodal Officer \u2014 Credit Cards",
    registry: ContractRegistry | None = None,
    settings: Settings | None = None,
) -> bytes:
    """Generate a crisp, print-ready A4 Forensic Contract Verification Dossier PDF.

    Embeds real cropped PDF evidence PNGs (`page.insert_image`) whenever the referenced
    document exists in `registry` and on disk, and degrades gracefully to verbatim
    contractual excerpts when a document/crop is unavailable.
    """
    fonts = _FontSet.load()
    doc = pymupdf.open()
    try:
        canvas = _DossierCanvas(doc, verification.verification_id, fonts)
        _render_header_and_disclaimer(canvas, verification, recipient_label)
        _render_financial_summary(canvas, verification)
        _render_calculation_trace(canvas, verification)
        _render_primary_exhibits(canvas, verification, registry, settings)
        _render_conflict_exhibits(canvas, verification, registry, settings)
        _render_regulatory_findings(canvas, verification.regulatory_findings, verification)
        _render_clarification_draft(canvas, verification, recipient_label)
        canvas.stamp_footers()

        doc.set_metadata(
            {
                "title": f"CrashLab AI Forensic Verification Dossier \u2014 {verification.verification_id}",
                "author": "CrashLab AI v3",
                "subject": f"Forensic Verification {verification.verification_id}",
                "creator": "CrashLab AI v3 (PyMuPDF)",
            }
        )
        return doc.tobytes(deflate=True)
    finally:
        doc.close()
