from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.db.chunks import ChunkStore
from app.db.documents import DocumentStore
from app.indexing.embedder import Embedder
from app.indexing.vector_store import VectorPoint, VectorStore, build_chunk_payload
from app.models.document import DocumentRecord, DocumentStatus


@dataclass
class IndexResult:
    doc_id: str
    chunk_count: int = 0
    skipped: bool = False
    error: str | None = None


def index_document(
    doc: DocumentRecord,
    *,
    document_store: DocumentStore,
    chunk_store: ChunkStore,
    vector_store: VectorStore,
    embedder: Embedder,
    force: bool = False,
) -> IndexResult:
    if doc.status == DocumentStatus.INDEXED and not force:
        return IndexResult(doc_id=doc.doc_id, skipped=True)

    if doc.status not in (DocumentStatus.PARSED, DocumentStatus.INDEXED):
        return IndexResult(
            doc_id=doc.doc_id,
            error=f"파싱되지 않은 문서입니다 (status={doc.status.value})",
        )

    chunks = chunk_store.list_by_doc_id(doc.doc_id)
    if not chunks:
        document_store.update_status(
            doc.doc_id,
            DocumentStatus.FAILED,
            error_message="색인할 chunk가 없습니다.",
        )
        return IndexResult(doc_id=doc.doc_id, error="색인할 chunk가 없습니다.")

    try:
        texts = [chunk.search_text for chunk in chunks]
        vectors = embedder.embed_texts(texts)

        vector_store.delete_by_doc_id(doc.doc_id)
        points = [
            VectorPoint(
                chunk_id=chunk.chunk_id,
                vector=vector,
                payload=build_chunk_payload(
                    chunk_id=chunk.chunk_id,
                    doc_id=doc.doc_id,
                    file_name=doc.file_name,
                    title=doc.title,
                    brokerage=doc.brokerage,
                    anl_dt=doc.anl_dt,
                    category=doc.category,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    section_title=chunk.section_title,
                    display_text=chunk.display_text,
                    chunk_index=chunk.chunk_index,
                    embedding_model=embedder.config.model,
                    collected_at=doc.collected_at,
                ),
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        vector_store.upsert_points(points)

        now = datetime.now(timezone.utc)
        document_store.update_status(
            doc.doc_id,
            DocumentStatus.INDEXED,
            indexed_at=now,
            error_message=None,
        )
        return IndexResult(doc_id=doc.doc_id, chunk_count=len(chunks))
    except Exception as exc:
        document_store.update_status(
            doc.doc_id,
            DocumentStatus.FAILED,
            error_message=str(exc),
        )
        return IndexResult(doc_id=doc.doc_id, error=str(exc))


def index_pending_documents(
    *,
    document_store: DocumentStore,
    chunk_store: ChunkStore,
    vector_store: VectorStore,
    embedder: Embedder,
    doc_id: str | None = None,
    force: bool = False,
    limit: int | None = None,
) -> list[IndexResult]:
    if doc_id is not None:
        doc = document_store.get_by_doc_id(doc_id)
        docs = [doc] if doc else []
    elif force:
        docs = document_store.list_documents(limit=limit)
    else:
        docs = document_store.list_documents(status=DocumentStatus.PARSED, limit=limit)

    results: list[IndexResult] = []
    for doc in docs:
        if doc is None:
            continue
        results.append(
            index_document(
                doc,
                document_store=document_store,
                chunk_store=chunk_store,
                vector_store=vector_store,
                embedder=embedder,
                force=force,
            )
        )
    return results
