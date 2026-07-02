from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.models.document import DocumentRecord, DocumentStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    rpt_id INTEGER NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_hash TEXT,
    title TEXT,
    brokerage TEXT,
    anl_dt TEXT,
    category TEXT,
    analysts TEXT,
    page_count INTEGER,
    stock_code TEXT,
    status TEXT NOT NULL DEFAULT 'collected',
    collected_at TEXT,
    parsed_at TEXT,
    indexed_at TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_file_hash ON documents(file_hash);
CREATE INDEX IF NOT EXISTS idx_documents_anl_dt ON documents(anl_dt);
"""


class DocumentStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def upsert_collected(self, record: DocumentRecord) -> DocumentRecord:
        """PDF 수집 완료 시 문서를 등록하거나 갱신합니다."""
        now = _utcnow()
        existing = self.get_by_rpt_id(record.rpt_id)

        if existing:
            merged = _merge_collected(existing, record, now)
        else:
            merged = record
            merged.created_at = now
            merged.collected_at = record.collected_at or now
            merged.updated_at = now

        row = merged.to_row()
        columns = list(row.keys())
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{col}=excluded.{col}" for col in columns if col != "doc_id")

        with self._connect() as conn:
            conn.execute(
                f"""
                INSERT INTO documents ({", ".join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(doc_id) DO UPDATE SET {updates}
                """,
                [row[col] for col in columns],
            )

        return self.get_by_doc_id(merged.doc_id)  # type: ignore[return-value]

    def update_status(
        self,
        doc_id: str,
        status: DocumentStatus,
        *,
        error_message: str | None = None,
        parsed_at: datetime | None = None,
        indexed_at: datetime | None = None,
    ) -> DocumentRecord | None:
        doc = self.get_by_doc_id(doc_id)
        if doc is None:
            return None

        now = _utcnow()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE documents
                SET status = ?, error_message = ?, parsed_at = ?, indexed_at = ?, updated_at = ?
                WHERE doc_id = ?
                """,
                (
                    status.value,
                    error_message,
                    _dt_to_iso(parsed_at or doc.parsed_at),
                    _dt_to_iso(indexed_at or doc.indexed_at),
                    _dt_to_iso(now),
                    doc_id,
                ),
            )
        return self.get_by_doc_id(doc_id)

    def get_by_doc_id(self, doc_id: str) -> DocumentRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
        return DocumentRecord.from_row(dict(row)) if row else None

    def get_by_rpt_id(self, rpt_id: int) -> DocumentRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE rpt_id = ?",
                (rpt_id,),
            ).fetchone()
        return DocumentRecord.from_row(dict(row)) if row else None

    def get_by_file_hash(self, file_hash: str) -> DocumentRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE file_hash = ?",
                (file_hash,),
            ).fetchone()
        return DocumentRecord.from_row(dict(row)) if row else None

    def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        limit: int | None = None,
    ) -> list[DocumentRecord]:
        query = "SELECT * FROM documents"
        params: list[object] = []

        if status is not None:
            query += " WHERE status = ?"
            params.append(status.value)

        query += " ORDER BY collected_at DESC, rpt_id DESC"

        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [DocumentRecord.from_row(dict(row)) for row in rows]

    def count_by_status(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM documents GROUP BY status",
            ).fetchall()
        return {row["status"]: row["cnt"] for row in rows}


def _merge_collected(
    existing: DocumentRecord,
    incoming: DocumentRecord,
    now: datetime,
) -> DocumentRecord:
    """기존 레코드가 parsed/indexed 상태면 status는 유지합니다."""
    keep_status = existing.status in (DocumentStatus.PARSED, DocumentStatus.INDEXED)
    status = existing.status if keep_status else DocumentStatus.COLLECTED

    return DocumentRecord(
        doc_id=existing.doc_id,
        rpt_id=existing.rpt_id,
        file_name=incoming.file_name,
        file_path=incoming.file_path,
        file_hash=incoming.file_hash or existing.file_hash,
        title=incoming.title or existing.title,
        brokerage=incoming.brokerage or existing.brokerage,
        anl_dt=incoming.anl_dt or existing.anl_dt,
        category=incoming.category or existing.category,
        analysts=incoming.analysts or existing.analysts,
        page_count=incoming.page_count or existing.page_count,
        stock_code=incoming.stock_code or existing.stock_code,
        status=status,
        collected_at=incoming.collected_at or existing.collected_at or now,
        parsed_at=existing.parsed_at,
        indexed_at=existing.indexed_at,
        error_message=existing.error_message if keep_status else None,
        created_at=existing.created_at,
        updated_at=now,
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _dt_to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
