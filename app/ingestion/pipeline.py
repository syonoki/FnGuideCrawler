from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.db.chunks import ChunkStore
from app.db.documents import DocumentStore
from app.indexing.chunker import chunk_document
from app.ingestion.pdf_parser import extract_pages
from app.ingestion.text_cleaner import clean_pages
from app.models.document import DocumentRecord, DocumentStatus

MIN_TOTAL_TEXT_CHARS = 100


@dataclass
class ParseResult:
    doc_id: str
    chunk_count: int
    page_count: int
    output_path: Path | None = None
    skipped: bool = False
    error: str | None = None


def parse_document(
    doc: DocumentRecord,
    *,
    document_store: DocumentStore,
    chunk_store: ChunkStore,
    chunks_dir: Path | None = None,
    chunk_size: int = 2400,
    chunk_overlap: int = 400,
    force: bool = False,
) -> ParseResult:
    """PDF 1건을 파싱하고 chunk를 저장한 뒤 status=parsed로 갱신합니다."""
    if doc.status == DocumentStatus.PARSED and not force:
        return ParseResult(doc_id=doc.doc_id, chunk_count=0, page_count=0, skipped=True)
    if doc.status == DocumentStatus.INDEXED and not force:
        return ParseResult(doc_id=doc.doc_id, chunk_count=0, page_count=0, skipped=True)

    pdf_path = Path(doc.file_path)
    if not pdf_path.is_file():
        _mark_failed(document_store, doc.doc_id, f"PDF 파일 없음: {pdf_path}")
        return ParseResult(
            doc_id=doc.doc_id,
            chunk_count=0,
            page_count=0,
            error=f"PDF 파일 없음: {pdf_path}",
        )

    try:
        pages = extract_pages(pdf_path)
        cleaned = clean_pages(pages)
        total_chars = sum(len(block.text) for page in cleaned for block in page.blocks)
        if total_chars < MIN_TOTAL_TEXT_CHARS:
            raise ValueError(
                f"추출 텍스트가 너무 짧습니다 ({total_chars} chars). OCR이 필요할 수 있습니다."
            )

        chunks = chunk_document(
            cleaned,
            doc,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        if not chunks:
            raise ValueError("생성된 chunk가 없습니다.")

        now = datetime.now(timezone.utc)
        for chunk in chunks:
            chunk.created_at = now

        chunk_store.delete_by_doc_id(doc.doc_id)
        chunk_store.insert_chunks(chunks)

        output_path = None
        if chunks_dir is not None:
            output_path = _save_chunks_json(chunks_dir, doc, chunks)

        document_store.update_status(
            doc.doc_id,
            DocumentStatus.PARSED,
            parsed_at=now,
            error_message=None,
        )
        return ParseResult(
            doc_id=doc.doc_id,
            chunk_count=len(chunks),
            page_count=len(pages),
            output_path=output_path,
        )
    except Exception as exc:
        _mark_failed(document_store, doc.doc_id, str(exc))
        return ParseResult(
            doc_id=doc.doc_id,
            chunk_count=0,
            page_count=0,
            error=str(exc),
        )


def parse_pending_documents(
    *,
    document_store: DocumentStore,
    chunk_store: ChunkStore,
    chunks_dir: Path | None = None,
    doc_id: str | None = None,
    force: bool = False,
    limit: int | None = None,
    chunk_size: int = 2400,
    chunk_overlap: int = 400,
) -> list[ParseResult]:
    """collected(또는 지정 doc_id) 문서를 일괄 파싱합니다."""
    if doc_id is not None:
        doc = document_store.get_by_doc_id(doc_id)
        docs = [doc] if doc else []
    elif force:
        docs = document_store.list_documents(limit=limit)
    else:
        docs = document_store.list_documents(status=DocumentStatus.COLLECTED, limit=limit)

    results: list[ParseResult] = []
    for doc in docs:
        if doc is None:
            continue
        results.append(
            parse_document(
                doc,
                document_store=document_store,
                chunk_store=chunk_store,
                chunks_dir=chunks_dir,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                force=force,
            )
        )
    return results


def _mark_failed(document_store: DocumentStore, doc_id: str, message: str) -> None:
    document_store.update_status(
        doc_id,
        DocumentStatus.FAILED,
        error_message=message,
    )


def _save_chunks_json(chunks_dir: Path, doc: DocumentRecord, chunks: list) -> Path:
    chunks_dir.mkdir(parents=True, exist_ok=True)
    path = chunks_dir / f"{doc.doc_id}.json"
    payload = {
        "doc_id": doc.doc_id,
        "title": doc.title,
        "file_name": doc.file_name,
        "chunk_count": len(chunks),
        "chunks": [
            {
                "chunk_id": chunk.chunk_id,
                "chunk_index": chunk.chunk_index,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "section_title": chunk.section_title,
                "token_count": chunk.token_count,
                "search_text": chunk.search_text,
                "display_text": chunk.display_text,
            }
            for chunk in chunks
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
