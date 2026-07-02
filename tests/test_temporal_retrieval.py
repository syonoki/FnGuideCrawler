from __future__ import annotations

from datetime import date

from app.retrieval.query_analyzer import analyze_query
from app.retrieval.reranker import fuse_scores, recency_score, rerank_hits
from app.retrieval.search_mode import MODE_PROFILES, SearchMode, get_mode_profile
from app.indexing.vector_store import VectorSearchResult
from app.utils.dates import parse_anl_dt


def test_parse_anl_dt_formats() -> None:
    assert parse_anl_dt("26.07.01") == date(2026, 7, 1)
    assert parse_anl_dt("260701") == date(2026, 7, 1)
    assert parse_anl_dt(None) is None
    assert parse_anl_dt("invalid") is None


def test_analyze_latest_query() -> None:
    analysis = analyze_query("삼성전자 최근 리스크는?", today=date(2026, 7, 2))
    assert analysis.mode == SearchMode.LATEST
    assert analysis.published_at_gte == date(2026, 4, 3)


def test_analyze_specific_year() -> None:
    analysis = analyze_query("2022년 당시 우려는?", today=date(2026, 7, 2))
    assert analysis.mode == SearchMode.SPECIFIC_PERIOD
    assert analysis.published_at_gte == date(2022, 1, 1)
    assert analysis.published_at_lte == date(2022, 12, 31)


def test_analyze_historical_query() -> None:
    analysis = analyze_query("최근 5년간 전략 변화는?", today=date(2026, 7, 2))
    assert analysis.mode == SearchMode.HISTORICAL
    assert analysis.published_at_gte is None


def test_recency_score_decay() -> None:
    today = date(2026, 7, 2)
    recent = recency_score(date(2026, 6, 1), today=today, half_life_days=180)
    old = recency_score(date(2021, 1, 1), today=today, half_life_days=180)
    assert recent > old


def test_rerank_prefers_newer_when_semantic_similar() -> None:
    profile = get_mode_profile(SearchMode.LATEST)
    hits = [
        VectorSearchResult(
            chunk_id="old",
            doc_id="1",
            score=0.80,
            semantic_score=0.80,
            title="old",
            file_name=None,
            brokerage="A",
            anl_dt="21.01.01",
            published_at=date(2021, 1, 1),
            category=None,
            page_start=1,
            page_end=1,
            section_title=None,
            display_text="old report",
        ),
        VectorSearchResult(
            chunk_id="new",
            doc_id="2",
            score=0.78,
            semantic_score=0.78,
            title="new",
            file_name=None,
            brokerage="A",
            anl_dt="26.06.01",
            published_at=date(2026, 6, 1),
            category=None,
            page_start=1,
            page_end=1,
            section_title=None,
            display_text="new report",
        ),
    ]
    reranked = rerank_hits(hits, profile=profile, today=date(2026, 7, 2))
    assert reranked[0].chunk_id == "new"


def test_mode_profiles_weights_sum_to_one() -> None:
    for mode in (SearchMode.LATEST, SearchMode.BALANCED, SearchMode.HISTORICAL):
        profile = MODE_PROFILES[mode]
        total = profile.w_semantic + profile.w_recency + profile.w_source
        assert abs(total - 1.0) < 1e-6
