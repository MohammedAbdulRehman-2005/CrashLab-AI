"""SQLite-backed Contract Registry storing documents, pages, tables, and reports."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.schemas.evidence import (
    DocumentRecord,
    DocumentRelationship,
    DocumentRelationType,
    PageEvidence,
)
from backend.schemas.verification import CompilationReport


class ContractRegistry:
    """Append-safe SQLite registry with WAL mode and parameterized queries only."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    document_id TEXT PRIMARY KEY,
                    document_sha256 TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    product_name TEXT NOT NULL,
                    variant TEXT,
                    card_type TEXT NOT NULL DEFAULT 'credit',
                    document_kind TEXT NOT NULL,
                    source_url TEXT,
                    retrieved_at TEXT NOT NULL,
                    publication_date TEXT,
                    effective_from TEXT,
                    effective_until TEXT,
                    acquisition_method TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    record_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_documents_sha256 ON documents(document_sha256);
                CREATE INDEX IF NOT EXISTS idx_documents_product ON documents(issuer, product_name);

                CREATE TABLE IF NOT EXISTS pages (
                    evidence_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    page_number INTEGER NOT NULL,
                    page_json TEXT NOT NULL,
                    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_pages_doc ON pages(document_id, page_number);

                CREATE TABLE IF NOT EXISTS compilation_reports (
                    report_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    compiled_at TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_reports_doc ON compilation_reports(document_id);
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "card_type" not in cols:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN card_type TEXT NOT NULL DEFAULT 'credit'"
                )

    def save_document(self, record: DocumentRecord, pages: list[PageEvidence]) -> DocumentRecord:
        """Persist document metadata and per-page evidence transactionally."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO documents (
                    document_id, document_sha256, issuer, product_name, variant,
                    card_type, document_kind, source_url, retrieved_at, publication_date,
                    effective_from, effective_until, acquisition_method, provenance, record_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.document_id,
                    record.document_sha256,
                    record.issuer,
                    record.product_name,
                    record.variant,
                    record.card_type,
                    record.document_kind.value,
                    record.source_url,
                    record.retrieved_at.isoformat(),
                    record.publication_date.isoformat() if record.publication_date else None,
                    record.effective_from.isoformat() if record.effective_from else None,
                    record.effective_until.isoformat() if record.effective_until else None,
                    record.acquisition_method.value,
                    record.provenance.value,
                    record.model_dump_json(),
                ),
            )
            conn.execute("DELETE FROM pages WHERE document_id = ?", (record.document_id,))
            conn.executemany(
                """
                INSERT INTO pages (evidence_id, document_id, page_number, page_json)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (p.evidence_id, p.document_id, p.page_number, p.model_dump_json())
                    for p in pages
                ],
            )
        return record

    def link_supersedes(
        self, new_document_id: str, old_document_id: str, note: str | None = None
    ) -> None:
        """Record bidirectional supersession relationship between two documents."""
        new_doc = self.get_document(new_document_id)
        old_doc = self.get_document(old_document_id)
        if new_doc is None or old_doc is None:
            raise KeyError("Both documents must exist in the registry to link supersession.")

        new_rel = DocumentRelationship(
            relation_type=DocumentRelationType.SUPERSEDES,
            target_document_id=old_document_id,
            note=note,
        )
        old_rel = DocumentRelationship(
            relation_type=DocumentRelationType.SUPERSEDED_BY,
            target_document_id=new_document_id,
            note=note,
        )

        if not any(
            r.relation_type == new_rel.relation_type and r.target_document_id == old_document_id
            for r in new_doc.relationships
        ):
            new_doc.relationships.append(new_rel)
        if not any(
            r.relation_type == old_rel.relation_type and r.target_document_id == new_document_id
            for r in old_doc.relationships
        ):
            old_doc.relationships.append(old_rel)

        with self._connect() as conn:
            conn.execute(
                "UPDATE documents SET record_json = ? WHERE document_id = ?",
                (new_doc.model_dump_json(), new_doc.document_id),
            )
            conn.execute(
                "UPDATE documents SET record_json = ? WHERE document_id = ?",
                (old_doc.model_dump_json(), old_doc.document_id),
            )

    def get_document(self, document_id: str) -> DocumentRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT record_json FROM documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        if row is None:
            return None
        return DocumentRecord.model_validate_json(row["record_json"])

    def list_documents(self) -> list[DocumentRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM documents ORDER BY retrieved_at DESC"
            ).fetchall()
        return [DocumentRecord.model_validate_json(r["record_json"]) for r in rows]

    def count_documents(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM documents").fetchone()
        return int(row["cnt"]) if row else 0

    def get_pages(self, document_id: str) -> list[PageEvidence]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT page_json FROM pages WHERE document_id = ? ORDER BY page_number ASC",
                (document_id,),
            ).fetchall()
        return [PageEvidence.model_validate_json(r["page_json"]) for r in rows]

    def get_page(self, document_id: str, page_number: int) -> PageEvidence | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT page_json FROM pages WHERE document_id = ? AND page_number = ?",
                (document_id, page_number),
            ).fetchone()
        if row is None:
            return None
        return PageEvidence.model_validate_json(row["page_json"])

    def save_report(self, report: CompilationReport) -> CompilationReport:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO compilation_reports
                (report_id, document_id, origin, compiled_at, report_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    report.report_id,
                    report.document_id,
                    report.origin.value,
                    report.compiled_at.isoformat(),
                    json.dumps(report.model_dump(mode="json")),
                ),
            )
        return report

    def get_report(self, report_id: str) -> CompilationReport | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM compilation_reports WHERE report_id = ?",
                (report_id,),
            ).fetchone()
        if row is None:
            return None
        return CompilationReport.model_validate_json(row["report_json"])

    def list_reports(self, document_id: str | None = None) -> list[CompilationReport]:
        with self._connect() as conn:
            if document_id:
                rows = conn.execute(
                    "SELECT report_json FROM compilation_reports WHERE document_id = ? ORDER BY compiled_at DESC",
                    (document_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT report_json FROM compilation_reports ORDER BY compiled_at DESC"
                ).fetchall()
        return [CompilationReport.model_validate_json(r["report_json"]) for r in rows]
