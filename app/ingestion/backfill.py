from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.db.documents import DocumentStore
from app.ingestion.report_metadata import extract_report_metadata
from fnguide.client import extract_report_items


def backfill_from_reports(
    store: DocumentStore,
    reports_path: Path,
    pdf_dir: Path,
    *,
    stock_code: str = "",
) -> list[str]:
    """reports.json과 pdf_dir을 스캔해 누락된 문서를 등록합니다."""
    if not reports_path.is_file():
        raise FileNotFoundError(f"reports.json 없음: {reports_path}")

    data = json.loads(reports_path.read_text(encoding="utf-8"))
    pages = data if isinstance(data, list) else [data]

    reports: list[dict[str, Any]] = []
    for page in pages:
        reports.extend(extract_report_items(page))

    registered: list[str] = []
    pdf_dir.mkdir(parents=True, exist_ok=True)

    for report in reports:
        rpt_id = report.get("RPT_ID")
        if rpt_id is None:
            continue

        pdf_path = _find_pdf_for_report(pdf_dir, int(rpt_id))
        if pdf_path is None:
            continue

        record = extract_report_metadata(
            report,
            file_path=pdf_path,
            stock_code=stock_code,
        )
        store.upsert_collected(record)
        registered.append(record.doc_id)

    return registered


def _find_pdf_for_report(pdf_dir: Path, rpt_id: int) -> Path | None:
    """RPT_ID가 파일명에 포함된 PDF를 찾습니다."""
    suffix = f"_{rpt_id}.pdf"
    for path in pdf_dir.glob("*.pdf"):
        if path.name.endswith(suffix) or f"_{rpt_id}.pdf" in path.name:
            return path

    pattern = re.compile(rf"(?:^|_){re.escape(str(rpt_id))}(?:\.pdf|$)", re.IGNORECASE)
    for path in pdf_dir.glob("*.pdf"):
        if pattern.search(path.stem):
            return path
    return None
