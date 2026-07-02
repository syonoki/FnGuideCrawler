from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class ChunkRecord:
    chunk_id: str
    doc_id: str
    chunk_index: int
    page_start: int | None = None
    page_end: int | None = None
    section_title: str | None = None
    search_text: str = ""
    display_text: str = ""
    token_count: int | None = None
    created_at: datetime | None = None

    def to_row(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "chunk_index": self.chunk_index,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "section_title": self.section_title,
            "search_text": self.search_text,
            "display_text": self.display_text,
            "token_count": self.token_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> ChunkRecord:
        created_at = row.get("created_at")
        return cls(
            chunk_id=row["chunk_id"],
            doc_id=row["doc_id"],
            chunk_index=int(row["chunk_index"]),
            page_start=row.get("page_start"),
            page_end=row.get("page_end"),
            section_title=row.get("section_title"),
            search_text=row["search_text"],
            display_text=row["display_text"],
            token_count=row.get("token_count"),
            created_at=datetime.fromisoformat(created_at) if created_at else None,
        )
