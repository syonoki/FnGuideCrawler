from __future__ import annotations

import importlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

ProgressCallback = Callable[[str, int, int | None, str], None]

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

from app.db.chunks import ChunkStore
from app.db.documents import DocumentStore
from app.generation.answer_generator import AnswerGenerator, AnswerResult
from app.generation.llm_client import LLMClient, LLMConfig
from app.indexing.embedder import Embedder, EmbeddingConfig
from app.indexing.index_pipeline import index_pending_documents
from app.indexing.vector_store import VectorStore
from app.ingestion.pipeline import parse_pending_documents
from app.ingestion.report_metadata import register_download
from app.models.document import DocumentRecord, DocumentStatus
from app.retrieval.retriever import Retriever, SearchFilters
from app.retrieval.search_mode import SearchMode

load_dotenv()

DEFAULT_DB_PATH = Path("output/documents.db")
DEFAULT_CHUNKS_DIR = Path("output/chunks")
DEFAULT_PDF_DIR = Path("output/pdfs")
DEFAULT_REPORTS_PATH = Path("output/reports.json")
DEFAULT_QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DEFAULT_QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "fnguide_chunks")
DEFAULT_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
DEFAULT_CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")


@dataclass
class CollectResult:
    reports_path: Path
    page_count: int
    report_count: int
    pdf_total: int
    pdf_new: int
    registered: int
    pdf_failed: int = 0
    pdf_failures: list[dict[str, str]] | None = None
    single_rpt_id: int | None = None
    single_path: Path | None = None


@dataclass
class PipelineStats:
    status_counts: dict[str, int]
    total_documents: int
    chunk_count: int
    vector_count: int | None


def get_document_store(db_path: Path = DEFAULT_DB_PATH) -> DocumentStore:
    return DocumentStore(db_path)


def get_chunk_store(db_path: Path = DEFAULT_DB_PATH) -> ChunkStore:
    return ChunkStore(db_path)


def list_documents(
    *,
    status: DocumentStatus | None = None,
    limit: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[DocumentRecord]:
    return get_document_store(db_path).list_documents(status=status, limit=limit)


def get_pipeline_stats(db_path: Path = DEFAULT_DB_PATH) -> PipelineStats:
    store = get_document_store(db_path)
    chunk_store = get_chunk_store(db_path)
    counts = store.count_by_status()
    vector_count: int | None = None
    try:
        vector_store = _build_vector_store(DEFAULT_QDRANT_URL, DEFAULT_QDRANT_COLLECTION)
        vector_count = vector_store.count_points()
    except Exception:
        pass
    return PipelineStats(
        status_counts=counts,
        total_documents=sum(counts.values()),
        chunk_count=chunk_store.total_count(),
        vector_count=vector_count,
    )


def _load_fnguide_module():
    """Streamlit이 예전 fnguide 모듈을 캐시하는 경우를 방지합니다."""
    import fnguide.client as fnguide_client

    return importlib.reload(fnguide_client)


def _create_fnguide_client(user_id: str, password: str):
    fnguide_client = _load_fnguide_module()
    client = fnguide_client.FnGuideClient(user_id=user_id, password=password)
    client.login()
    return client, fnguide_client


def _download_and_register_pdfs(
    *,
    client,
    fnguide_client,
    store: DocumentStore,
    reports: list[dict[str, Any]],
    pdf_dir: Path,
    stock_code: str,
    on_progress: ProgressCallback | None = None,
) -> tuple[int, int, int, int, list[dict[str, str]]]:
    """리포트별 PDF 다운로드. 개별 실패 시에도 나머지는 계속 처리합니다."""
    output = pdf_dir
    output.mkdir(parents=True, exist_ok=True)

    pdf_total = 0
    pdf_new = 0
    pdf_failed = 0
    registered = 0
    pdf_failures: list[dict[str, str]] = []
    build_pdf_filename = fnguide_client._build_pdf_filename
    sanitize_filename = fnguide_client._sanitize_filename
    download_interval = fnguide_client.DOWNLOAD_INTERVAL_SECONDS
    eligible = [report for report in reports if report.get("RPT_ID") is not None]
    download_total = len(eligible)

    for idx, report in enumerate(eligible, start=1):
        rpt_id = report["RPT_ID"]
        pdf_total += 1
        title = report.get("RPT_TITLE") or str(rpt_id)
        short_title = title if len(title) <= 40 else title[:37] + "..."
        if on_progress:
            on_progress(
                "download",
                idx,
                download_total,
                f"PDF 처리 {idx}/{download_total}: {short_title}",
            )

        dest = output / build_pdf_filename(report)

        if dest.exists():
            register_download(store, report, dest, stock_code=stock_code)
            registered += 1
            continue

        api_called = False
        try:
            api_called = True
            viewer_info = client.get_pdf_viewer_info(rpt_id)
            if viewer_info.download_filename:
                dest = output / sanitize_filename(viewer_info.download_filename)
                if not dest.suffix:
                    dest = dest.with_suffix(".pdf")
                if dest.exists():
                    register_download(store, report, dest, stock_code=stock_code)
                    registered += 1
                    continue

            path = client.download_pdf(
                rpt_id,
                dest,
                viewer_info=viewer_info,
            )
            register_download(store, report, path, stock_code=stock_code)
            pdf_new += 1
            registered += 1
        except Exception as exc:
            pdf_failed += 1
            pdf_failures.append(
                {
                    "rpt_id": str(rpt_id),
                    "title": title,
                    "error": str(exc),
                }
            )
        finally:
            if api_called and download_interval > 0:
                time.sleep(download_interval)

    return pdf_total, pdf_new, pdf_failed, registered, pdf_failures


def collect_reports(
    *,
    user_id: str,
    password: str,
    from_dt: date | None = None,
    to_dt: date | None = None,
    keyword: str = "",
    code: str = "",
    all_pages: bool = False,
    max_pages: int | None = None,
    download_pdfs: bool = False,
    rpt_id: int | None = None,
    pdf_dir: Path = DEFAULT_PDF_DIR,
    reports_path: Path = DEFAULT_REPORTS_PATH,
    db_path: Path = DEFAULT_DB_PATH,
    on_progress: ProgressCallback | None = None,
) -> CollectResult:
    store = get_document_store(db_path)
    client, fnguide_client = _create_fnguide_client(user_id, password)
    ReportSearchParams = fnguide_client.ReportSearchParams
    extract_report_items = fnguide_client.extract_report_items
    extract_total_pages = fnguide_client._extract_total_pages

    if rpt_id is not None:
        if on_progress:
            on_progress("download", 0, 1, f"PDF 다운로드: RPT_ID {rpt_id}")
        info = client.get_pdf_viewer_info(rpt_id)
        filename = info.download_filename
        if not filename.endswith(".pdf"):
            filename = f"{filename}.pdf"
        dest = client.download_pdf(
            rpt_id,
            pdf_dir / filename,
            viewer_info=info,
        )
        report = {"RPT_ID": rpt_id, "RPT_TITLE": dest.stem}
        register_download(store, report, dest, stock_code=code)
        if on_progress:
            on_progress("download", 1, 1, f"PDF 저장 완료: {dest.name}")
        return CollectResult(
            reports_path=reports_path,
            page_count=0,
            report_count=1,
            pdf_total=1,
            pdf_new=1,
            registered=1,
            single_rpt_id=rpt_id,
            single_path=dest,
        )

    params = ReportSearchParams(
        from_dt=from_dt,
        to_dt=to_dt,
        srch_keyword=keyword,
        srch_code=code,
    )

    if all_pages:
        results = []
        total_pages: int | None = None
        for page_data in client.iter_all_reports(params, max_pages=max_pages):
            results.append(page_data)
            page_num = len(results)
            if total_pages is None:
                total_pages = extract_total_pages(page_data, per_page=params.per_page)
                if max_pages is not None:
                    total_pages = min(total_pages or max_pages, max_pages)
            if on_progress:
                on_progress(
                    "fetch",
                    page_num,
                    total_pages,
                    f"리포트 목록 조회 {page_num}/{total_pages or '?'}페이지",
                )
    else:
        if on_progress:
            on_progress("fetch", 0, 1, "리포트 목록 조회 중...")
        results = [client.get_reports(params)]
        if on_progress:
            on_progress("fetch", 1, 1, "리포트 목록 조회 완료")

    reports_path.parent.mkdir(parents=True, exist_ok=True)
    reports_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    report_items = []
    for page in results:
        report_items.extend(extract_report_items(page))

    pdf_total = 0
    pdf_new = 0
    pdf_failed = 0
    registered = 0
    pdf_failures: list[dict[str, str]] = []

    if download_pdfs:
        if on_progress:
            on_progress(
                "download",
                0,
                len(report_items) or None,
                f"PDF 다운로드 시작 ({len(report_items)}건)",
            )
        pdf_total, pdf_new, pdf_failed, registered, pdf_failures = _download_and_register_pdfs(
            client=client,
            fnguide_client=fnguide_client,
            store=store,
            reports=report_items,
            pdf_dir=pdf_dir,
            stock_code=code,
            on_progress=on_progress,
        )
        if on_progress:
            on_progress(
                "download",
                pdf_total,
                pdf_total or None,
                f"PDF 다운로드 완료 (신규 {pdf_new}, 실패 {pdf_failed})",
            )

    return CollectResult(
        reports_path=reports_path,
        page_count=len(results),
        report_count=len(report_items),
        pdf_total=pdf_total,
        pdf_new=pdf_new,
        registered=registered,
        pdf_failed=pdf_failed,
        pdf_failures=pdf_failures or None,
    )


def parse_documents(
    *,
    doc_id: str | None = None,
    force: bool = False,
    limit: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
    chunks_dir: Path = DEFAULT_CHUNKS_DIR,
) -> list[dict]:
    document_store = get_document_store(db_path)
    chunk_store = get_chunk_store(db_path)
    results = parse_pending_documents(
        document_store=document_store,
        chunk_store=chunk_store,
        chunks_dir=chunks_dir,
        doc_id=doc_id,
        force=force,
        limit=limit,
    )
    return [
        {
            "doc_id": r.doc_id,
            "chunk_count": r.chunk_count,
            "page_count": r.page_count,
            "skipped": r.skipped,
            "error": r.error,
        }
        for r in results
    ]


def index_documents(
    *,
    doc_id: str | None = None,
    force: bool = False,
    limit: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> tuple[list[dict], int | None]:
    api_key = _require_openai_key()
    document_store = get_document_store(db_path)
    chunk_store = get_chunk_store(db_path)
    embedder = _build_embedder(api_key, DEFAULT_EMBEDDING_MODEL)
    vector_store = _build_vector_store(DEFAULT_QDRANT_URL, DEFAULT_QDRANT_COLLECTION)

    results = index_pending_documents(
        document_store=document_store,
        chunk_store=chunk_store,
        vector_store=vector_store,
        embedder=embedder,
        doc_id=doc_id,
        force=force,
        limit=limit,
    )
    payload = [
        {
            "doc_id": r.doc_id,
            "chunk_count": r.chunk_count,
            "skipped": r.skipped,
            "error": r.error,
        }
        for r in results
    ]
    try:
        vector_count = vector_store.count_points()
    except Exception:
        vector_count = None
    return payload, vector_count


def chat(
    question: str,
    *,
    brokerage: str | None = None,
    doc_id: str | None = None,
    category: str | None = None,
    search_mode: str = SearchMode.AUTO.value,
    auto_temporal: bool = True,
    use_web_search: bool = True,
    chat_model: str = DEFAULT_CHAT_MODEL,
) -> AnswerResult:
    api_key = _require_openai_key()
    retriever = Retriever(
        embedder=_build_embedder(api_key, DEFAULT_EMBEDDING_MODEL),
        vector_store=_build_vector_store(DEFAULT_QDRANT_URL, DEFAULT_QDRANT_COLLECTION),
    )
    generator = AnswerGenerator(
        retriever=retriever,
        llm_client=LLMClient(api_key=api_key, config=LLMConfig(model=chat_model)),
        use_web_search=use_web_search,
        auto_temporal=auto_temporal,
    )
    return generator.answer(
        question,
        filters=SearchFilters(
            doc_id=doc_id or None,
            brokerage=brokerage or None,
            category=category or None,
            search_mode=SearchMode(search_mode),
        ),
        auto_temporal=auto_temporal,
    )


def _require_openai_key() -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY가 필요합니다. .env 파일에 설정하세요.")
    return api_key


def _build_embedder(api_key: str, model: str) -> Embedder:
    return Embedder(api_key=api_key, config=EmbeddingConfig(model=model))


def _build_vector_store(qdrant_url: str, collection: str) -> VectorStore:
    return VectorStore(url=qdrant_url, collection=collection)
