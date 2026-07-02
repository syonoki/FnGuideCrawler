from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date

from app.indexing.embedder import Embedder
from app.indexing.vector_store import VectorSearchResult, VectorStore
from app.retrieval.query_analyzer import QueryAnalysis, analyze_query
from app.retrieval.reranker import rerank_hits
from app.retrieval.search_mode import SearchMode, get_mode_profile


@dataclass
class SearchFilters:
    doc_id: str | None = None
    brokerage: str | None = None
    category: str | None = None
    published_at_gte: date | None = None
    published_at_lte: date | None = None
    search_mode: SearchMode | None = None


@dataclass
class RetrievalResult:
    hits: list[VectorSearchResult] = field(default_factory=list)
    analysis: QueryAnalysis | None = None
    applied_mode: SearchMode = SearchMode.BALANCED
    date_filter_relaxed: bool = False


class Retriever:
    def __init__(
        self,
        *,
        embedder: Embedder | None = None,
        vector_store: VectorStore | None = None,
        qdrant_url: str | None = None,
        collection: str | None = None,
        candidate_top_k: int = 50,
        auto_temporal: bool = True,
    ) -> None:
        self.embedder = embedder or Embedder()
        self.vector_store = vector_store or VectorStore(
            url=qdrant_url or os.getenv("QDRANT_URL", "http://localhost:6333"),
            collection=collection or os.getenv("QDRANT_COLLECTION", "fnguide_chunks"),
        )
        self.candidate_top_k = candidate_top_k
        self.auto_temporal = auto_temporal

    def search(
        self,
        query: str,
        *,
        top_k: int = 10,
        filters: SearchFilters | None = None,
        score_threshold: float | None = None,
        auto_temporal: bool | None = None,
    ) -> list[VectorSearchResult]:
        return self.search_with_context(
            query,
            top_k=top_k,
            filters=filters,
            score_threshold=score_threshold,
            auto_temporal=auto_temporal,
        ).hits

    def search_with_context(
        self,
        query: str,
        *,
        top_k: int = 10,
        filters: SearchFilters | None = None,
        score_threshold: float | None = None,
        auto_temporal: bool | None = None,
    ) -> RetrievalResult:
        filters = filters or SearchFilters()
        use_auto = self.auto_temporal if auto_temporal is None else auto_temporal

        analysis: QueryAnalysis | None = None
        mode = filters.search_mode
        published_at_gte = filters.published_at_gte
        published_at_lte = filters.published_at_lte

        if use_auto and (mode is None or mode == SearchMode.AUTO):
            analysis = analyze_query(query)
            mode = analysis.mode
            if published_at_gte is None:
                published_at_gte = analysis.published_at_gte
            if published_at_lte is None:
                published_at_lte = analysis.published_at_lte
        elif mode is None:
            mode = SearchMode.BALANCED

        profile = get_mode_profile(mode)
        if published_at_gte is None and profile.lookback_days is not None:
            if mode in (SearchMode.LATEST, SearchMode.BALANCED) and analysis is None:
                from datetime import timedelta

                published_at_gte = date.today() - timedelta(days=profile.lookback_days)

        query_vector = self.embedder.embed_query(query)
        candidate_k = max(top_k, self.candidate_top_k)

        if not use_auto:
            hits = self._vector_search(
                query_vector,
                top_k=candidate_k,
                filters=filters,
                published_at_gte=published_at_gte,
                published_at_lte=published_at_lte,
                score_threshold=score_threshold,
            )
            return RetrievalResult(
                hits=hits[:top_k],
                analysis=analysis,
                applied_mode=mode,
            )

        hits = self._vector_search(
            query_vector,
            top_k=candidate_k,
            filters=filters,
            published_at_gte=published_at_gte,
            published_at_lte=published_at_lte,
            score_threshold=score_threshold,
        )

        date_filter_relaxed = False
        if not hits and (published_at_gte is not None or published_at_lte is not None):
            hits = self._vector_search(
                query_vector,
                top_k=candidate_k,
                filters=filters,
                published_at_gte=None,
                published_at_lte=None,
                score_threshold=score_threshold,
            )
            date_filter_relaxed = True

        reranked = rerank_hits(hits, profile=profile)
        return RetrievalResult(
            hits=reranked[:top_k],
            analysis=analysis,
            applied_mode=mode,
            date_filter_relaxed=date_filter_relaxed,
        )

    def _vector_search(
        self,
        query_vector: list[float],
        *,
        top_k: int,
        filters: SearchFilters,
        published_at_gte: date | None,
        published_at_lte: date | None,
        score_threshold: float | None,
    ) -> list[VectorSearchResult]:
        return self.vector_store.search(
            query_vector,
            top_k=top_k,
            doc_id=filters.doc_id,
            brokerage=filters.brokerage,
            category=filters.category,
            published_at_gte=published_at_gte,
            published_at_lte=published_at_lte,
            score_threshold=score_threshold,
        )
