from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db.documents import DocumentStore
from app.models.document import DocumentRecord, DocumentStatus
from app.utils.file_hash import compute_file_hash


def extract_report_metadata(
    report: dict[str, Any],
    *,
    file_path: str | Path,
    stock_code: str = "",
) -> DocumentRecord:
    """FnGuide GetReports 항목에서 DocumentRecord를 생성합니다."""
    rpt_id = int(report["RPT_ID"])
    path = Path(file_path)

    category = None
    if isinstance(report.get("CATEGORY"), dict):
        category = report["CATEGORY"].get("NAME")

    brokerage = None
    if isinstance(report.get("BROKERAGE"), dict):
        brokerage = report["BROKERAGE"].get("NAME")

    analysts: list[str] = []
    for analyst in report.get("ANALYSTS") or []:
        if isinstance(analyst, dict) and analyst.get("NAME"):
            analysts.append(analyst["NAME"])

    page_count = report.get("PAGE_CNT")
    if page_count is not None:
        page_count = int(page_count)

    file_hash = None
    if path.is_file():
        file_hash = compute_file_hash(path)

    return DocumentRecord(
        doc_id=str(rpt_id),
        rpt_id=rpt_id,
        file_name=path.name,
        file_path=str(path.resolve()),
        file_hash=file_hash,
        title=report.get("RPT_TITLE"),
        brokerage=brokerage,
        anl_dt=report.get("ANL_DT"),
        category=category,
        analysts=analysts or None,
        page_count=page_count,
        stock_code=stock_code or None,
        status=DocumentStatus.COLLECTED,
        collected_at=datetime.now(timezone.utc),
    )


def register_download(
    store: DocumentStore,
    report: dict[str, Any],
    file_path: Path,
    *,
    stock_code: str = "",
) -> DocumentRecord:
    """다운로드된 PDF를 documents DB에 등록합니다."""
    record = extract_report_metadata(report, file_path=file_path, stock_code=stock_code)
    return store.upsert_collected(record)
