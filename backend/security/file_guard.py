"""PDF and uploaded-file safety checks (magic bytes, limits, active payloads)."""

from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from backend.schemas.evidence import SecurityInspectionSummary


class FileValidationError(ValueError):
    """Raised when an acquired or uploaded document is unsupported or unsafe."""


_ACTIVE_JS_RE = re.compile(rb"/(?:JavaScript|JS)\b")
_LAUNCH_RE = re.compile(rb"/Launch\b")
_EMBEDDED_FILE_RE = re.compile(rb"/EmbeddedFile\b")
_OPEN_ACTION_RE = re.compile(rb"/OpenAction\b")
_WINDOWS_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:/")


def to_portable_posix_path(path: Path) -> str:
    """Serialize a filesystem path using portable POSIX forward slashes."""
    return path.as_posix()


def resolve_safe_artifact_path(
    raw_path: str,
    target_root: Path,
    *,
    subdir_marker: str,
) -> Path:
    """Normalize Windows/POSIX paths and resolve strictly inside `target_root`.

    Supports:
    - Direct paths resolving inside `target_root` (e.g., pytest `tmp_path` or matching CWD).
    - Portable relative paths (`data/<subdir_marker>/...`, `<subdir_marker>/...`) with
      either `/` or `\\` separators.
    - Legacy Windows drive-prefixed paths (`D:\\crashai\\data\\<subdir_marker>\\...`)
      remapped strictly under `target_root`.

    Strictly rejects empty strings, NUL bytes, any `..` traversal segment, and any path
    escaping `target_root`.
    """
    if not raw_path or not isinstance(raw_path, str) or "\x00" in raw_path:
        raise FileValidationError(f"Invalid stored {subdir_marker} path.")

    posix = raw_path.strip().replace("\\", "/")
    if not posix:
        raise FileValidationError(f"Empty stored {subdir_marker} path.")

    segments = [seg for seg in posix.split("/") if seg and seg != "."]
    if not segments or ".." in segments:
        raise FileValidationError(
            f"Path traversal forbidden in stored {subdir_marker} path: {raw_path!r}"
        )

    root = target_root.resolve()
    is_win_drive = bool(_WINDOWS_DRIVE_PREFIX_RE.match(posix))

    # 1. Direct resolution when compatible with current host OS and already inside root.
    if not (os.name != "nt" and is_win_drive):
        direct = Path(posix).resolve()
        if root in direct.parents:
            return direct

    # 2. Portable relative or Windows-drive data/<subdir_marker>/<tail> remapping.
    tail: str | None = None
    marker_lower = subdir_marker.lower()
    lower_segments = [s.lower() for s in segments]

    if not posix.startswith("/") and not is_win_drive:
        if len(segments) >= 2 and lower_segments[0] == marker_lower:
            tail = "/".join(segments[1:])
        elif (
            len(segments) >= 3
            and lower_segments[0] == "data"
            and lower_segments[1] == marker_lower
        ):
            tail = "/".join(segments[2:])
    elif is_win_drive:
        # Remap Windows drive paths containing .../data/<subdir_marker>/<tail>
        for idx in range(len(lower_segments) - 2, 0, -1):
            if lower_segments[idx] == "data" and lower_segments[idx + 1] == marker_lower:
                rest = segments[idx + 2 :]
                if rest:
                    tail = "/".join(rest)
                break

    if tail is not None:
        remapped = (root / tail).resolve()
        if root in remapped.parents:
            return remapped

    raise FileValidationError(
        f"Stored path {raw_path!r} escapes {subdir_marker} directory."
    )


def resolve_safe_document_path(raw_path: str, documents_dir: Path) -> Path:
    """Resolve a registered PDF path strictly inside `documents_dir`."""
    return resolve_safe_artifact_path(raw_path, documents_dir, subdir_marker="documents")


def resolve_safe_page_image_path(raw_path: str, pages_dir: Path) -> Path:
    """Resolve a registered rendered page PNG path strictly inside `pages_dir`."""
    return resolve_safe_artifact_path(raw_path, pages_dir, subdir_marker="pages")

ALLOWED_PDF_CONTENT_TYPES = frozenset(
    {
        "application/pdf",
        "application/x-pdf",
        "application/octet-stream",
    }
)


@dataclass(frozen=True)
class SafePdfMetadata:
    title: str | None
    summary: SecurityInspectionSummary


def validate_content_type_for_pdf(content_type: str | None) -> bool:
    if not content_type:
        return True
    base = content_type.split(";", 1)[0].strip().lower()
    return base in ALLOWED_PDF_CONTENT_TYPES


def inspect_and_validate_pdf_bytes(
    data: bytes,
    *,
    max_bytes: int,
    max_pages: int,
    filename: str | None = None,
    reject_active_content: bool = True,
) -> SafePdfMetadata:
    """Validate PDF header, size, structure, page limit, encryption, and active actions."""
    if not data:
        raise FileValidationError("Document payload is empty.")
    if len(data) > max_bytes:
        raise FileValidationError(
            f"Document exceeds maximum allowed size ({len(data)} > {max_bytes} bytes)."
        )

    if filename:
        lower = filename.lower().strip()
        if "." in lower and not lower.endswith(".pdf"):
            raise FileValidationError(f"Unsupported file extension in {filename!r}; only .pdf is allowed.")

    if not data.startswith(b"%PDF-"):
        raise FileValidationError("Invalid PDF signature: file does not start with %PDF- magic header.")

    has_js = bool(_ACTIVE_JS_RE.search(data))
    has_launch = bool(_LAUNCH_RE.search(data))
    has_embedded = bool(_EMBEDDED_FILE_RE.search(data))
    has_open_action = bool(_OPEN_ACTION_RE.search(data))
    warnings: list[str] = []

    if reject_active_content and (has_js or has_launch):
        reasons = []
        if has_js:
            reasons.append("JavaScript (/JS or /JavaScript)")
        if has_launch:
            reasons.append("Launch action (/Launch)")
        raise FileValidationError(
            f"Rejected unsafe PDF containing active content: {', '.join(reasons)}."
        )

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
    except (PdfReadError, Exception) as exc:
        raise FileValidationError(f"Malformed or unreadable PDF structure: {exc}") from exc

    is_encrypted = bool(reader.is_encrypted)
    if is_encrypted:
        raise FileValidationError("Encrypted or password-protected PDFs are not supported.")

    try:
        page_count = len(reader.pages)
    except Exception as exc:
        raise FileValidationError(f"Could not inspect PDF pages: {exc}") from exc

    if page_count <= 0:
        raise FileValidationError("PDF contains zero pages.")
    if page_count > max_pages:
        raise FileValidationError(
            f"PDF exceeds maximum allowed page count ({page_count} > {max_pages})."
        )

    # Also check catalog/page dictionaries for compressed object streams hiding JS/Launch
    try:
        root = reader.trailer.get("/Root")
        if root is not None:
            root_obj = root.get_object()
            if "/OpenAction" in root_obj:
                has_open_action = True
                open_act = root_obj["/OpenAction"].get_object()
                if isinstance(open_act, dict):
                    s_type = str(open_act.get("/S", ""))
                    if s_type in ("/JavaScript", "/Launch"):
                        if s_type == "/JavaScript":
                            has_js = True
                        else:
                            has_launch = True
                        if reject_active_content:
                            raise FileValidationError(
                                f"Rejected unsafe PDF with active catalog /OpenAction {s_type}."
                            )
            names = root_obj.get("/Names")
            if names is not None:
                names_obj = names.get_object()
                if isinstance(names_obj, dict):
                    if "/JavaScript" in names_obj:
                        has_js = True
                        if reject_active_content:
                            raise FileValidationError("Rejected unsafe PDF with /Names /JavaScript.")
                    if "/EmbeddedFiles" in names_obj:
                        has_embedded = True
    except FileValidationError:
        raise
    except Exception as exc:
        warnings.append(f"Partial PDF catalog inspection warning: {type(exc).__name__}")

    if has_embedded:
        warnings.append("PDF contains /EmbeddedFile stream(s); embedded files are ignored and never opened.")
    if has_open_action:
        warnings.append("PDF contains /OpenAction entry; ignored safely without execution.")

    title: str | None = None
    try:
        meta = reader.metadata
        if meta and meta.title:
            cleaned = str(meta.title).strip()
            if cleaned:
                title = cleaned[:240]
    except Exception:
        title = None

    return SafePdfMetadata(
        title=title,
        summary=SecurityInspectionSummary(
            file_size_bytes=len(data),
            page_count=page_count,
            is_encrypted=is_encrypted,
            has_javascript=has_js,
            has_launch_action=has_launch,
            has_embedded_files=has_embedded,
            has_open_action=has_open_action,
            warnings=warnings,
        ),
    )
