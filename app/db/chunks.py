from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.models.chunk import ChunkRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    section_title TEXT,
    search_text TEXT NOT NULL,
    display_text TEXT NOT NULL,
    token_count INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (doc_id) REFERENCES documents(doc_id)
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_chunks_doc_index ON chunks(doc_id, chunk_index);
"""


class ChunkStore:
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

    def delete_by_doc_id(self, doc_id: str) -> int:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            return cursor.rowcount

    def insert_chunks(self, chunks: list[ChunkRecord]) -> None:
        if not chunks:
            return

        now = datetime.now(timezone.utc).isoformat()
        rows = []
        for chunk in chunks:
            row = chunk.to_row()
            if row["created_at"] is None:
                row["created_at"] = now
            rows.append(row)

        columns = list(rows[0].keys())
        placeholders = ", ".join("?" for _ in columns)

        with self._connect() as conn:
            conn.executemany(
                f"INSERT INTO chunks ({', '.join(columns)}) VALUES ({placeholders})",
                [[row[col] for col in columns] for row in rows],
            )

    def list_by_doc_id(self, doc_id: str) -> list[ChunkRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chunks
                WHERE doc_id = ?
                ORDER BY chunk_index
                """,
                (doc_id,),
            ).fetchall()
        return [ChunkRecord.from_row(dict(row)) for row in rows]

    def count_by_doc_id(self, doc_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM chunks WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def total_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM chunks").fetchone()
        return int(row["cnt"]) if row else 0
