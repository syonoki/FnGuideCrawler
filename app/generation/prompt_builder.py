from __future__ import annotations

from dataclasses import dataclass

from app.indexing.vector_store import VectorSearchResult

SYSTEM_PROMPT = """\
당신은 FnGuide 애널리스트 리포트와 웹 검색 결과를 종합해 답변하는 분석 어시스턴트입니다.

규칙:
- 제공된 **애널리스트 리포트** context와 **웹 검색** context를 모두 검토하세요.
- 두 출처를 **통합·비교**해 답변하되, 각 주장의 출처를 명확히 구분하세요.
- 애널리스트 리포트 근거: 문서명과 페이지 번호를 표시하세요.
- 웹 검색 근거: 제목과 URL을 표시하세요.
- 리포트와 웹 정보가 상충하면 상충한다고 명시하고, 출처별 내용을 분리해 설명하세요.
- 리포트에 없고 웹에만 있는 정보는 "웹 검색 결과에 따르면" 등으로 표시하세요.
- 웹에도 없고 리포트에도 없는 내용은 추측하지 말고 "확인되지 않습니다"라고 답하세요.
- 추론과 원문 근거를 구분하세요.
- 답변 시 참고한 리포트의 **발행일(분석일)** 범위를 명시하세요.
- 오래된 리포트와 최신 리포트의 관점이 다르면 그 차이를 설명하세요.

답변 형식:
1. 질문에 대한 종합 답변 (기준 시점 포함)
2. "근거:" 섹션 — 리포트 출처(문서명, p.N, 발행일)와 웹 출처(제목, URL)를 bullet list로 정리
"""


def build_messages(
    question: str,
    report_contexts: list[VectorSearchResult],
    web_results: list[WebSearchResult] | None = None,
    *,
    retrieval=None,
) -> list[dict[str, str]]:
    report_text = format_report_context_blocks(report_contexts)
    web_text = format_web_context_blocks(web_results or [])
    retrieval_note = _format_retrieval_note(retrieval)

    user_prompt = f"""사용자 질문:
{question}
{retrieval_note}
=== 애널리스트 리포트 ===
{report_text}

=== 웹 검색 결과 ===
{web_text}

위 두 출처를 종합해 답변하세요. 리포트와 웹 정보를 연결·대조하고, 각 주장의 출처를 구분해 표시하세요."""

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def _format_retrieval_note(retrieval) -> str:
    if retrieval is None:
        return ""

    parts = [f"검색 모드: {retrieval.search_mode}"]
    if retrieval.intent:
        parts.append(f"질문 의도: {retrieval.intent}")
    if retrieval.published_at_gte or retrieval.published_at_lte:
        date_range = f"{retrieval.published_at_gte or '제한 없음'} ~ {retrieval.published_at_lte or '제한 없음'}"
        parts.append(f"리포트 발행일 필터: {date_range}")
    if retrieval.date_filter_relaxed:
        parts.append("참고: 발행일 필터 결과가 없어 전체 기간에서 재검색했습니다.")
    return "\n".join(parts) + "\n"


def format_report_context_blocks(contexts: list[VectorSearchResult]) -> str:
    if not contexts:
        return "(관련 리포트 없음)"

    blocks: list[str] = []
    for index, item in enumerate(contexts, start=1):
        title = item.title or item.file_name or item.doc_id
        page = item.page_start or "-"
        section = item.section_title or "-"
        header = (
            f"[리포트 {index}] chunk_id={item.chunk_id} | doc_id={item.doc_id} | "
            f"문서={title} | 증권사={item.brokerage or '-'} | "
            f"발행일={item.anl_dt or '-'} | p.{page} | 섹션={section}"
        )
        blocks.append(f"{header}\n{item.display_text.strip()}")
    return "\n\n---\n\n".join(blocks)


@dataclass
class WebSearchResult:
    title: str
    url: str
    snippet: str


def format_web_context_blocks(results: list[WebSearchResult]) -> str:
    if not results:
        return "(웹 검색 결과 없음)"

    blocks: list[str] = []
    for index, item in enumerate(results, start=1):
        header = f"[웹 {index}] 제목={item.title} | URL={item.url}"
        blocks.append(f"{header}\n{item.snippet.strip()}")
    return "\n\n---\n\n".join(blocks)
