from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from app.indexing.embedder import DEFAULT_EMBEDDING_DIM
from app.utils.dates import date_to_epoch, datetime_to_epoch, parse_anl_dt


@dataclass
class VectorSearchResult:
    chunk_id: str
    doc_id: str
    score: float
    title: str | None
    file_name: str | None
    brokerage: str | None
    anl_dt: str | None
    category: str | None
    page_start: int | None
    page_end: int | None
    section_title: str | None
    display_text: str
    semantic_score: float | None = None
    recency_score: float | None = None
    published_at: date | None = None


@dataclass
class VectorPoint:
    chunk_id: str
    vector: list[float]
    payload: dict[str, Any]


class VectorStore:
    def __init__(
        self,
        *,
        url: str = "http://localhost:6333",
        collection: str = "fnguide_chunks",
        vector_size: int = DEFAULT_EMBEDDING_DIM,
        location: str | None = None,
    ) -> None:
        self.url = url
        self.collection = collection
        self.vector_size = vector_size
        if location is not None:
            self.client = QdrantClient(location=location)
        elif url == ":memory:":
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(url=url)

    def ensure_collection(self) -> None:
        if self.client.collection_exists(self.collection):
            info = self.client.get_collection(self.collection)
            current_size = info.config.params.vectors.size  # type: ignore[union-attr]
            if current_size != self.vector_size:
                raise RuntimeError(
                    f"Qdrant collection 차원 불일치: {self.collection} "
                    f"(existing={current_size}, expected={self.vector_size})"
                )
            self.ensure_payload_indexes()
            return

        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=qmodels.VectorParams(
                size=self.vector_size,
                distance=qmodels.Distance.COSINE,
            ),
        )
        self.ensure_payload_indexes()

    def ensure_payload_indexes(self) -> None:
        if not self.client.collection_exists(self.collection):
            return

        try:
            self.client.create_payload_index(
                collection_name=self.collection,
                field_name="published_at_epoch",
                field_schema=qmodels.PayloadSchemaType.INTEGER,
            )
        except Exception:
            pass

    def upsert_points(self, points: list[VectorPoint]) -> None:
        if not points:
            return

        self.ensure_collection()
        self.ensure_payload_indexes()
        self.client.upsert(
            collection_name=self.collection,
            points=[
                qmodels.PointStruct(
                    id=_point_id(point.chunk_id),
                    vector=point.vector,
                    payload={"chunk_id": point.chunk_id, **point.payload},
                )
                for point in points
            ],
            wait=True,
        )

    def delete_by_doc_id(self, doc_id: str) -> None:
        if not self.client.collection_exists(self.collection):
            return

        self.client.delete(
            collection_name=self.collection,
            points_selector=qmodels.FilterSelector(
                filter=qmodels.Filter(
                    must=[
                        qmodels.FieldCondition(
                            key="doc_id",
                            match=qmodels.MatchValue(value=doc_id),
                        )
                    ]
                )
            ),
            wait=True,
        )

    def search(
        self,
        query_vector: list[float],
        *,
        top_k: int = 10,
        doc_id: str | None = None,
        brokerage: str | None = None,
        category: str | None = None,
        published_at_gte: date | None = None,
        published_at_lte: date | None = None,
        score_threshold: float | None = None,
    ) -> list[VectorSearchResult]:
        self.ensure_collection()
        self.ensure_payload_indexes()

        must: list[qmodels.Condition] = []
        if doc_id:
            must.append(
                qmodels.FieldCondition(
                    key="doc_id",
                    match=qmodels.MatchValue(value=doc_id),
                )
            )
        if brokerage:
            must.append(
                qmodels.FieldCondition(
                    key="brokerage",
                    match=qmodels.MatchValue(value=brokerage),
                )
            )
        if category:
            must.append(
                qmodels.FieldCondition(
                    key="category",
                    match=qmodels.MatchValue(value=category),
                )
            )
        if published_at_gte is not None or published_at_lte is not None:
            range_kwargs: dict[str, int] = {}
            if published_at_gte is not None:
                range_kwargs["gte"] = date_to_epoch(published_at_gte)
            if published_at_lte is not None:
                range_kwargs["lte"] = date_to_epoch(published_at_lte)
            must.append(
                qmodels.FieldCondition(
                    key="published_at_epoch",
                    range=qmodels.Range(**range_kwargs),
                )
            )

        query_filter = qmodels.Filter(must=must) if must else None
        hits = self.client.query_points(
            collection_name=self.collection,
            query=query_vector,
            limit=top_k,
            query_filter=query_filter,
            score_threshold=score_threshold,
            with_payload=True,
        ).points

        results: list[VectorSearchResult] = []
        for hit in hits:
            payload = hit.payload or {}
            anl_dt = _optional_str(payload.get("anl_dt"))
            published_at = _published_at_from_payload(payload, anl_dt)
            results.append(
                VectorSearchResult(
                    chunk_id=str(payload.get("chunk_id", "")),
                    doc_id=str(payload.get("doc_id", "")),
                    score=float(hit.score or 0.0),
                    semantic_score=float(hit.score or 0.0),
                    title=_optional_str(payload.get("title")),
                    file_name=_optional_str(payload.get("file_name")),
                    brokerage=_optional_str(payload.get("brokerage")),
                    anl_dt=anl_dt,
                    published_at=published_at,
                    category=_optional_str(payload.get("category")),
                    page_start=_optional_int(payload.get("page_start")),
                    page_end=_optional_int(payload.get("page_end")),
                    section_title=_optional_str(payload.get("section_title")),
                    display_text=str(payload.get("display_text") or ""),
                )
            )
        return results

    def count_points(self) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        info = self.client.get_collection(self.collection)
        return int(info.points_count or 0)


def build_chunk_payload(
    *,
    chunk_id: str,
    doc_id: str,
    file_name: str | None,
    title: str | None,
    brokerage: str | None,
    anl_dt: str | None,
    category: str | None,
    page_start: int | None,
    page_end: int | None,
    section_title: str | None,
    display_text: str,
    chunk_index: int,
    embedding_model: str,
    collected_at: datetime | None = None,
) -> dict[str, Any]:
    published = parse_anl_dt(anl_dt)
    payload: dict[str, Any] = {
        "doc_id": doc_id,
        "file_name": file_name,
        "title": title,
        "brokerage": brokerage,
        "anl_dt": anl_dt,
        "category": category,
        "page_start": page_start,
        "page_end": page_end,
        "section_title": section_title,
        "display_text": display_text,
        "chunk_index": chunk_index,
        "embedding_model": embedding_model,
    }
    if published is not None:
        payload["published_at_epoch"] = date_to_epoch(published)
    collected_at_epoch = datetime_to_epoch(collected_at)
    if collected_at_epoch is not None:
        payload["collected_at_epoch"] = collected_at_epoch
    return payload


def _published_at_from_payload(payload: dict[str, Any], anl_dt: str | None) -> date | None:
    epoch = payload.get("published_at_epoch")
    if epoch is not None:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).date()
    return parse_anl_dt(anl_dt)


def _point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
