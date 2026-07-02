from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class DocumentStatus(StrEnum):
    COLLECTED = "collected"
    PARSED = "parsed"
    INDEXED = "indexed"
    FAILED = "failed"


@dataclass
class DocumentRecord:
    doc_id: str
    rpt_id: int
    file_name: str
    file_path: str
    file_hash: str | None = None
    title: str | None = None
    brokerage: str | None = None
    anl_dt: str | None = None
    category: str | None = None
    analysts: list[str] | None = None
    page_count: int | None = None
    stock_code: str | None = None
    status: DocumentStatus = DocumentStatus.COLLECTED
    collected_at: datetime | None = None
    parsed_at: datetime | None = None
    indexed_at: datetime | None = None
    error_message: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def to_row(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "rpt_id": self.rpt_id,
            "file_name": self.file_name,
            "file_path": self.file_path,
            "file_hash": self.file_hash,
            "title": self.title,
            "brokerage": self.brokerage,
            "anl_dt": self.anl_dt,
            "category": self.category,
            "analysts": ",".join(self.analysts) if self.analysts else None,
            "page_count": self.page_count,
            "stock_code": self.stock_code,
            "status": self.status.value,
            "collected_at": _dt_to_iso(self.collected_at),
            "parsed_at": _dt_to_iso(self.parsed_at),
            "indexed_at": _dt_to_iso(self.indexed_at),
            "error_message": self.error_message,
            "created_at": _dt_to_iso(self.created_at),
            "updated_at": _dt_to_iso(self.updated_at),
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> DocumentRecord:
        analysts_raw = row.get("analysts")
        analysts = [a.strip() for a in analysts_raw.split(",") if a.strip()] if analysts_raw else None
        return cls(
            doc_id=row["doc_id"],
            rpt_id=int(row["rpt_id"]),
            file_name=row["file_name"],
            file_path=row["file_path"],
            file_hash=row.get("file_hash"),
            title=row.get("title"),
            brokerage=row.get("brokerage"),
            anl_dt=row.get("anl_dt"),
            category=row.get("category"),
            analysts=analysts,
            page_count=row.get("page_count"),
            stock_code=row.get("stock_code"),
            status=DocumentStatus(row["status"]),
            collected_at=_iso_to_dt(row.get("collected_at")),
            parsed_at=_iso_to_dt(row.get("parsed_at")),
            indexed_at=_iso_to_dt(row.get("indexed_at")),
            error_message=row.get("error_message"),
            created_at=_iso_to_dt(row.get("created_at")),
            updated_at=_iso_to_dt(row.get("updated_at")),
        )


def _dt_to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _iso_to_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
