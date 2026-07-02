from __future__ import annotations

from dataclasses import dataclass, field

from app.generation.llm_client import LLMClient
from app.generation.prompt_builder import WebSearchResult, build_messages
from app.indexing.vector_store import VectorSearchResult
from app.retrieval.retriever import Retriever, SearchFilters
from app.retrieval.web_search import search_web

DEFAULT_RETRIEVAL_TOP_K = 20
DEFAULT_CONTEXT_TOP_K = 8
DEFAULT_MIN_SCORE = 0.25
DEFAULT_WEB_MAX_RESULTS = 5
INSUFFICIENT_CONTEXT_MESSAGE = (
    "애널리스트 리포트와 웹 검색 모두에서 질문과 관련된 내용을 찾지 못했습니다. "
    "검색 범위를 넓히거나 다른 키워드로 다시 질문해 주세요."
)


@dataclass
class SourceCitation:
    chunk_id: str
    doc_id: str
    score: float
    title: str | None
    brokerage: str | None
    anl_dt: str | None
    page_start: int | None
    page_end: int | None
    section_title: str | None
    excerpt: str
    semantic_score: float | None = None
    recency_score: float | None = None


@dataclass
class WebSourceCitation:
    title: str
    url: str
    excerpt: str


@dataclass
class RetrievalInfo:
    search_mode: str
    intent: str | None = None
    published_at_gte: str | None = None
    published_at_lte: str | None = None
    date_filter_relaxed: bool = False


@dataclass
class AnswerResult:
    question: str
    answer: str
    sources: list[SourceCitation]
    web_sources: list[WebSourceCitation] = field(default_factory=list)
    insufficient_context: bool = False
    retrieval: RetrievalInfo | None = None


class AnswerGenerator:
    def __init__(
        self,
        *,
        retriever: Retriever,
        llm_client: LLMClient | None = None,
        retrieval_top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        context_top_k: int = DEFAULT_CONTEXT_TOP_K,
        min_score: float = DEFAULT_MIN_SCORE,
        use_web_search: bool = True,
        web_max_results: int = DEFAULT_WEB_MAX_RESULTS,
        auto_temporal: bool = True,
    ) -> None:
        self.retriever = retriever
        self.llm_client = llm_client or LLMClient()
        self.retrieval_top_k = retrieval_top_k
        self.context_top_k = context_top_k
        self.min_score = min_score
        self.use_web_search = use_web_search
        self.web_max_results = web_max_results
        self.auto_temporal = auto_temporal

    def answer(
        self,
        question: str,
        *,
        filters: SearchFilters | None = None,
        auto_temporal: bool | None = None,
    ) -> AnswerResult:
        retrieval = self.retriever.search_with_context(
            question,
            top_k=self.retrieval_top_k,
            filters=filters,
            auto_temporal=self.auto_temporal if auto_temporal is None else auto_temporal,
        )
        contexts = _select_contexts(retrieval.hits, self.context_top_k, self.min_score)
        sources = [_to_citation(item) for item in contexts]

        retrieval_info = _build_retrieval_info(retrieval, filters)

        web_results: list[WebSearchResult] = []
        if self.use_web_search:
            web_results = search_web(question, max_results=self.web_max_results)
        web_sources = [_to_web_citation(item) for item in web_results]

        if not contexts and not web_results:
            return AnswerResult(
                question=question,
                answer=INSUFFICIENT_CONTEXT_MESSAGE,
                sources=[],
                web_sources=[],
                insufficient_context=True,
                retrieval=retrieval_info,
            )

        messages = build_messages(question, contexts, web_results, retrieval=retrieval_info)
        answer = self.llm_client.chat(messages)
        return AnswerResult(
            question=question,
            answer=answer,
            sources=sources,
            web_sources=web_sources,
            insufficient_context=False,
            retrieval=retrieval_info,
        )


def _build_retrieval_info(retrieval, filters: SearchFilters | None) -> RetrievalInfo:
    analysis = retrieval.analysis
    gte = filters.published_at_gte if filters else None
    lte = filters.published_at_lte if filters else None
    if gte is None and analysis is not None:
        gte = analysis.published_at_gte
    if lte is None and analysis is not None:
        lte = analysis.published_at_lte

    return RetrievalInfo(
        search_mode=retrieval.applied_mode.value,
        intent=analysis.intent if analysis else None,
        published_at_gte=gte.isoformat() if gte else None,
        published_at_lte=lte.isoformat() if lte else None,
        date_filter_relaxed=retrieval.date_filter_relaxed,
    )


def _select_contexts(
    hits: list[VectorSearchResult],
    context_top_k: int,
    min_score: float,
) -> list[VectorSearchResult]:
    seen: set[str] = set()
    selected: list[VectorSearchResult] = []

    for hit in hits:
        if hit.score < min_score:
            continue
        if hit.chunk_id in seen:
            continue
        seen.add(hit.chunk_id)
        selected.append(hit)
        if len(selected) >= context_top_k:
            break

    return selected


def _to_citation(item: VectorSearchResult) -> SourceCitation:
    excerpt = item.display_text.replace("\n", " ").strip()
    if len(excerpt) > 200:
        excerpt = excerpt[:200] + "..."
    return SourceCitation(
        chunk_id=item.chunk_id,
        doc_id=item.doc_id,
        score=item.score,
        semantic_score=item.semantic_score,
        recency_score=item.recency_score,
        title=item.title,
        brokerage=item.brokerage,
        anl_dt=item.anl_dt,
        page_start=item.page_start,
        page_end=item.page_end,
        section_title=item.section_title,
        excerpt=excerpt,
    )


def _to_web_citation(item: WebSearchResult) -> WebSourceCitation:
    excerpt = item.snippet.replace("\n", " ").strip()
    if len(excerpt) > 200:
        excerpt = excerpt[:200] + "..."
    return WebSourceCitation(title=item.title, url=item.url, excerpt=excerpt)
