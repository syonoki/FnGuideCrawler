from __future__ import annotations

import math
from datetime import date, datetime, timezone

from app.indexing.vector_store import VectorSearchResult
from app.retrieval.search_mode import ModeProfile
from app.utils.dates import parse_anl_dt


def recency_score(
    published_at: date | None,
    *,
    today: date | None = None,
    half_life_days: int = 180,
) -> float:
    if published_at is None:
        return 0.3

    today = today or datetime.now(timezone.utc).date()
    age_days = max((today - published_at).days, 0)
    return math.exp(-age_days / half_life_days)


def source_score(*, brokerage: str | None, category: str | None) -> float:
    score = 0.5
    if brokerage:
        score += 0.3
    if category:
        score += 0.2
    return min(score, 1.0)


def fuse_scores(
    semantic: float,
    recency: float,
    source: float,
    profile: ModeProfile,
) -> float:
    return (
        profile.w_semantic * semantic
        + profile.w_recency * recency
        + profile.w_source * source
    )


def resolve_published_at(item: VectorSearchResult) -> date | None:
    if item.published_at is not None:
        return item.published_at
    return parse_anl_dt(item.anl_dt)


def rerank_hits(
    hits: list[VectorSearchResult],
    *,
    profile: ModeProfile,
    today: date | None = None,
) -> list[VectorSearchResult]:
    reranked: list[VectorSearchResult] = []

    for hit in hits:
        published_at = resolve_published_at(hit)
        semantic = hit.semantic_score if hit.semantic_score is not None else hit.score
        recency = recency_score(
            published_at,
            today=today,
            half_life_days=profile.half_life_days,
        )
        source = source_score(brokerage=hit.brokerage, category=hit.category)
        fused = fuse_scores(semantic, recency, source, profile)

        reranked.append(
            VectorSearchResult(
                chunk_id=hit.chunk_id,
                doc_id=hit.doc_id,
                score=fused,
                semantic_score=semantic,
                recency_score=recency,
                title=hit.title,
                file_name=hit.file_name,
                brokerage=hit.brokerage,
                anl_dt=hit.anl_dt,
                published_at=published_at,
                category=hit.category,
                page_start=hit.page_start,
                page_end=hit.page_end,
                section_title=hit.section_title,
                display_text=hit.display_text,
            )
        )

    reranked.sort(key=lambda item: item.score, reverse=True)
    return reranked
