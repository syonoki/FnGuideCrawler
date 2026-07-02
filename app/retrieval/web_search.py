from __future__ import annotations

from app.generation.prompt_builder import WebSearchResult

DEFAULT_WEB_MAX_RESULTS = 5


def search_web(query: str, *, max_results: int = DEFAULT_WEB_MAX_RESULTS) -> list[WebSearchResult]:
    """DuckDuckGo 웹 검색을 수행합니다."""
    from duckduckgo_search import DDGS

    results: list[WebSearchResult] = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, max_results=max_results):
            title = (item.get("title") or "").strip()
            url = (item.get("href") or "").strip()
            snippet = (item.get("body") or "").strip()
            if not title and not snippet:
                continue
            results.append(
                WebSearchResult(
                    title=title or url,
                    url=url,
                    snippet=snippet,
                )
            )
    return results
