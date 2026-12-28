"""Bounded-lifetime artifact and cache TTL pruning helper.

Prunes expired temporary uploads, orphaned or policy-eligible rendered page
caches, and ephemeral reports while protecting actively referenced SQLite
Contract Registry records and documents.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.acquisition.registry import ContractRegistry
from backend.config import Settings
from backend.security.file_guard import (
    FileValidationError,
    resolve_safe_document_path,
    resolve_safe_page_image_path,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachePrunePolicy:
    """Retention policy in hours for each ephemeral artifact category."""

    tmp_ttl_hours: int = 24
    page_cache_ttl_hours: int = 168  # 7 days
    report_ttl_hours: int = 72
    orphan_doc_ttl_hours: int = 168
    # Safe defaults: never remove files still referenced by active registry DB rows
    # unless explicitly enabled via policy. SQLite DB rows are NEVER deleted here.
    prune_referenced_page_caches: bool = False
    prune_referenced_reports: bool = False
    prune_orphan_documents: bool = False

    @classmethod
    def from_settings(cls, settings: Settings) -> CachePrunePolicy:
        return cls(
            tmp_ttl_hours=settings.crashlab_tmp_ttl_hours,
            page_cache_ttl_hours=settings.crashlab_page_cache_ttl_hours,
            report_ttl_hours=settings.crashlab_report_ttl_hours,
            orphan_doc_ttl_hours=settings.crashlab_orphan_doc_ttl_hours,
        )


@dataclass
class CachePruneReport:
    dry_run: bool
    pruned_files: list[str] = field(default_factory=list)
    pruned_dirs: list[str] = field(default_factory=list)
    pruned_bytes: int = 0
    skipped_referenced: int = 0
    skipped_fresh: int = 0
    errors: list[str] = field(default_factory=list)


def _is_within(child: Path, root: Path) -> bool:
    try:
        resolved_child = child.resolve()
        resolved_root = root.resolve()
        return resolved_root in resolved_child.parents
    except OSError:
        return False


def _file_mtime_utc(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def _collect_active_references(
    registry: ContractRegistry,
    settings: Settings,
) -> tuple[set[str], set[Path], set[Path], set[str]]:
    """Collect active document IDs, document paths, page image paths, and report IDs."""
    active_doc_ids: set[str] = set()
    active_doc_paths: set[Path] = set()
    active_page_paths: set[Path] = set()
    active_report_ids: set[str] = set()

    for doc in registry.list_documents():
        active_doc_ids.add(doc.document_id)
        try:
            active_doc_paths.add(
                resolve_safe_document_path(doc.file_path, settings.documents_dir)
            )
        except (OSError, FileValidationError):
            pass
        for page in registry.get_pages(doc.document_id):
            if page.rendered_image_path:
                try:
                    active_page_paths.add(
                        resolve_safe_page_image_path(
                            page.rendered_image_path, settings.pages_dir
                        )
                    )
                except (OSError, FileValidationError):
                    pass

    for rep in registry.list_reports():
        active_report_ids.add(rep.report_id)

    return active_doc_ids, active_doc_paths, active_page_paths, active_report_ids


def _remove_empty_subdirs(root: Path, report: CachePruneReport, *, dry_run: bool) -> None:
    if not root.exists():
        return
    resolved_root = root.resolve()
    # Bottom-up walk so nested empty directories collapse cleanly.
    dirs = sorted(
        (p for p in root.rglob("*") if p.is_dir()),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    for d in dirs:
        if not _is_within(d, resolved_root):
            continue
        try:
            if not any(d.iterdir()):
                if not dry_run:
                    d.rmdir()
                report.pruned_dirs.append(str(d))
        except OSError as exc:
            report.errors.append(f"Failed pruning empty dir {d}: {exc}")


def prune_expired_artifacts(
    settings: Settings,
    registry: ContractRegistry,
    *,
    policy: CachePrunePolicy | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> CachePruneReport:
    """Prune expired temporary/cache artifacts according to TTL policy.

    Active SQLite registry rows are never deleted. Referenced document PDFs are
    never deleted. Referenced rendered page caches and report exports are skipped
    unless explicitly permitted by `policy`.
    """
    eff_policy = policy or CachePrunePolicy.from_settings(settings)
    ref_now = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    report = CachePruneReport(dry_run=dry_run)

    active_doc_ids, active_doc_paths, active_page_paths, active_report_ids = (
        _collect_active_references(registry, settings)
    )

    def _maybe_prune_file(
        path: Path, root: Path, cutoff: datetime, *, is_referenced: bool
    ) -> None:
        if not _is_within(path, root):
            return
        if is_referenced:
            report.skipped_referenced += 1
            return
        try:
            mtime = _file_mtime_utc(path)
            if mtime > cutoff:
                report.skipped_fresh += 1
                return
            size = path.stat().st_size
            if not dry_run:
                path.unlink()
            report.pruned_files.append(str(path))
            report.pruned_bytes += size
        except OSError as exc:
            report.errors.append(f"Failed pruning {path}: {exc}")

    # 1. Temporary uploads / scratch files (data/tmp/)
    tmp_root = settings.tmp_dir
    if tmp_root.exists():
        tmp_cutoff = ref_now - timedelta(hours=eff_policy.tmp_ttl_hours)
        for item in tmp_root.rglob("*"):
            if item.is_file():
                _maybe_prune_file(item, tmp_root, tmp_cutoff, is_referenced=False)
        _remove_empty_subdirs(tmp_root, report, dry_run=dry_run)

    # 2. Rendered page image caches (data/pages/<doc_id>/page_NNN.png)
    pages_root = settings.pages_dir
    if pages_root.exists():
        pages_cutoff = ref_now - timedelta(hours=eff_policy.page_cache_ttl_hours)
        for item in pages_root.rglob("*"):
            if not item.is_file():
                continue
            resolved = item.resolve()
            parent_doc_id = item.parent.name
            referenced = (resolved in active_page_paths) or (parent_doc_id in active_doc_ids)
            if referenced and eff_policy.prune_referenced_page_caches:
                # Only allow pruning referenced rendered PNG cache if backing PDF exists
                doc = registry.get_document(parent_doc_id)
                can_rerender = False
                if doc is not None:
                    try:
                        can_rerender = resolve_safe_document_path(
                            doc.file_path, settings.documents_dir
                        ).is_file()
                    except (OSError, FileValidationError):
                        can_rerender = False
                referenced = not can_rerender
            _maybe_prune_file(item, pages_root, pages_cutoff, is_referenced=referenced)
        _remove_empty_subdirs(pages_root, report, dry_run=dry_run)

    # 3. Ephemeral report artifacts (data/reports/)
    reports_root = settings.reports_dir
    if reports_root.exists():
        reports_cutoff = ref_now - timedelta(hours=eff_policy.report_ttl_hours)
        for item in reports_root.rglob("*"):
            if not item.is_file():
                continue
            referenced = (not eff_policy.prune_referenced_reports) and any(
                rid in item.name for rid in active_report_ids
            )
            _maybe_prune_file(item, reports_root, reports_cutoff, is_referenced=referenced)
        _remove_empty_subdirs(reports_root, report, dry_run=dry_run)

    # 4. Orphaned PDFs in data/documents/ (ONLY if explicitly enabled; active PDFs NEVER deleted)
    docs_root = settings.documents_dir
    if eff_policy.prune_orphan_documents and docs_root.exists():
        docs_cutoff = ref_now - timedelta(hours=eff_policy.orphan_doc_ttl_hours)
        for item in docs_root.rglob("*"):
            if not item.is_file():
                continue
            resolved = item.resolve()
            is_active = resolved in active_doc_paths
            _maybe_prune_file(item, docs_root, docs_cutoff, is_referenced=is_active)

    logger.info(
        "Cache TTL prune complete (dry_run=%s): pruned=%d files (%d bytes), skipped_referenced=%d, skipped_fresh=%d",
        dry_run,
        len(report.pruned_files),
        report.pruned_bytes,
        report.skipped_referenced,
        report.skipped_fresh,
    )
    return report
