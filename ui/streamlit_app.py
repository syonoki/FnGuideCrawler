from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import base64

import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

from app.models.document import DocumentStatus
from app.retrieval.search_mode import SearchMode
from ui import services

load_dotenv()

st.set_page_config(page_title="FnGuide Crawl", page_icon="📊", layout="wide")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "selected_doc_id" not in st.session_state:
    st.session_state.selected_doc_id = None
if "active_tab" not in st.session_state:
    st.session_state.active_tab = "채팅"


def _show_pdf(pdf_path: Path) -> None:
    """st.pdf 대신 iframe으로 PDF를 표시합니다 (streamlit-pdf 컴포넌트 의존성 없음)."""
    pdf_bytes = pdf_path.read_bytes()
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(
        f'<iframe src="data:application/pdf;base64,{b64}" '
        f'width="100%" height="700" style="border:none;"></iframe>',
        height=720,
    )


def _init_session_defaults() -> None:
    if "collect_from" not in st.session_state:
        st.session_state.collect_from = date.today() - timedelta(days=90)
    if "collect_to" not in st.session_state:
        st.session_state.collect_to = date.today()


def render_stats() -> None:
    stats = services.get_pipeline_stats()
    cols = st.columns(5)
    labels = [
        ("전체", stats.total_documents),
        ("collected", stats.status_counts.get("collected", 0)),
        ("parsed", stats.status_counts.get("parsed", 0)),
        ("indexed", stats.status_counts.get("indexed", 0)),
        ("failed", stats.status_counts.get("failed", 0)),
    ]
    for col, (label, value) in zip(cols, labels):
        col.metric(label, value)
    extra_cols = st.columns(2)
    extra_cols[0].metric("chunks", stats.chunk_count)
    vector_label = str(stats.vector_count) if stats.vector_count is not None else "-"
    extra_cols[1].metric("vectors", vector_label)


def _make_collect_progress_ui():
    """리포트 조회/PDF 다운로드 진행률 UI."""
    progress = st.progress(0, text="준비 중...")
    detail = st.empty()
    stats = st.empty()

    def on_progress(phase: str, current: int, total: int | None, message: str) -> None:
        if total and total > 0:
            progress.progress(min(current / total, 1.0), text=message)
        else:
            progress.progress(0, text=message)

        phase_label = "목록 조회" if phase == "fetch" else "PDF 다운로드"
        if total and total > 0:
            detail.markdown(f"**{phase_label}** · {current}/{total} — {message}")
        else:
            detail.markdown(f"**{phase_label}** — {message}")

    return progress, detail, stats, on_progress


def render_pipeline_tab() -> None:
    st.subheader("파이프라인")
    render_stats()
    st.divider()

    st.markdown("#### 리포트 조회 및 PDF 다운로드")
    _init_session_defaults()

    has_credentials = bool(os.getenv("FNGUIDE_USER_ID") and os.getenv("FNGUIDE_PASSWORD"))
    if not has_credentials:
        st.warning(".env에 FNGUIDE_USER_ID, FNGUIDE_PASSWORD를 설정하세요.")

    col1, col2 = st.columns(2)
    with col1:
        from_dt = st.date_input("시작일", key="collect_from")
    with col2:
        to_dt = st.date_input("종료일", key="collect_to")

    col3, col4 = st.columns(2)
    with col3:
        keyword = st.text_input("키워드", placeholder="예: 반도체")
    with col4:
        stock_code = st.text_input("종목코드", placeholder="예: 005930")

    col5, col6, col7 = st.columns(3)
    with col5:
        all_pages = st.checkbox("전체 페이지 조회", value=True)
    with col6:
        download_pdfs = st.checkbox("PDF 다운로드", value=True)
    with col7:
        max_pages = st.number_input("최대 페이지 (0=무제한)", min_value=0, value=0, step=1)

    with st.expander("단일 리포트 PDF 다운로드 (RPT_ID)"):
        rpt_id_input = st.text_input("RPT_ID", placeholder="예: 1109451")
        if st.button("단일 PDF 다운로드", disabled=not has_credentials):
            if not rpt_id_input.strip().isdigit():
                st.error("RPT_ID는 숫자여야 합니다.")
            else:
                progress, detail, stats, on_progress = _make_collect_progress_ui()
                try:
                    result = services.collect_reports(
                        user_id=os.environ["FNGUIDE_USER_ID"],
                        password=os.environ["FNGUIDE_PASSWORD"],
                        rpt_id=int(rpt_id_input.strip()),
                        code=stock_code,
                        download_pdfs=True,
                        on_progress=on_progress,
                    )
                    progress.progress(1.0, text="완료")
                    detail.empty()
                    stats.empty()
                    st.success(f"PDF 저장 완료: {result.single_path}")
                    st.info(f"문서 등록: doc_id={result.single_rpt_id}")
                except Exception as exc:
                    progress.empty()
                    detail.empty()
                    stats.empty()
                    st.error(f"다운로드 실패: {exc}")

    if st.button("리포트 조회 실행", type="primary", disabled=not has_credentials):
        progress, detail, stats, on_progress = _make_collect_progress_ui()
        try:
            result = services.collect_reports(
                user_id=os.environ["FNGUIDE_USER_ID"],
                password=os.environ["FNGUIDE_PASSWORD"],
                from_dt=from_dt,
                to_dt=to_dt,
                keyword=keyword,
                code=stock_code,
                all_pages=all_pages,
                max_pages=max_pages if max_pages > 0 else None,
                download_pdfs=download_pdfs,
                on_progress=on_progress,
            )
            progress.progress(1.0, text="완료")
            detail.empty()
        except Exception as exc:
            progress.empty()
            detail.empty()
            stats.empty()
            st.error(f"조회 실패: {exc}")
        else:
            stats.markdown(
                f"리포트 **{result.report_count}**건 · PDF 신규 **{result.pdf_new}** · "
                f"등록 **{result.registered}** · 실패 **{result.pdf_failed}**"
            )
            st.success(
                f"조회 {result.page_count}페이지, 리포트 {result.report_count}건 | "
                f"reports.json 저장: {result.reports_path}"
            )
            if download_pdfs:
                st.success(
                    f"PDF {result.pdf_total}개 처리 ({result.pdf_new}개 신규), "
                    f"문서 {result.registered}건 등록"
                )
                if result.pdf_failed:
                    st.warning(
                        f"{result.pdf_failed}개 PDF 다운로드 실패 "
                        "(일부 AIR KOR 등 단문 리포트는 PDF API 미지원)"
                    )
                    with st.expander("실패한 리포트"):
                        for failure in result.pdf_failures or []:
                            st.error(
                                f"RPT_ID {failure['rpt_id']}: {failure['title']} — {failure['error']}"
                            )
            elif result.report_count > 0:
                st.info("PDF 다운로드 체크박스를 켜면 조회한 리포트 PDF를 함께 받을 수 있습니다.")

    st.divider()
    st.markdown("#### 파싱 및 색인")

    parse_col, index_col = st.columns(2)
    with parse_col:
        if st.button("collected 문서 파싱 (--all)"):
            with st.spinner("파싱 중..."):
                try:
                    results = services.parse_documents()
                    ok = sum(1 for r in results if not r["skipped"] and not r["error"])
                    failed = sum(1 for r in results if r["error"])
                    skipped = sum(1 for r in results if r["skipped"])
                    st.success(f"파싱 완료: ok={ok}, skipped={skipped}, failed={failed}")
                    if failed:
                        for r in results:
                            if r["error"]:
                                st.error(f"{r['doc_id']}: {r['error']}")
                except Exception as exc:
                    st.error(f"파싱 실패: {exc}")

    with index_col:
        if st.button("parsed 문서 색인 (--all)"):
            with st.spinner("색인 중..."):
                try:
                    results, vector_count = services.index_documents()
                    ok = sum(1 for r in results if not r["skipped"] and not r["error"])
                    failed = sum(1 for r in results if r["error"])
                    skipped = sum(1 for r in results if r["skipped"])
                    st.success(
                        f"색인 완료: ok={ok}, skipped={skipped}, failed={failed}, "
                        f"vectors={vector_count if vector_count is not None else '-'}"
                    )
                    if failed:
                        for r in results:
                            if r["error"]:
                                st.error(f"{r['doc_id']}: {r['error']}")
                except Exception as exc:
                    st.error(f"색인 실패: {exc}")


def render_pdf_tab() -> None:
    st.subheader("PDF 열람")

    docs = services.list_documents()
    if not docs:
        st.info("등록된 문서가 없습니다. 파이프라인 탭에서 PDF를 다운로드하세요.")
        return

    filter_col, search_col = st.columns([1, 2])
    with filter_col:
        status_filter = st.selectbox(
            "상태 필터",
            ["전체", "collected", "parsed", "indexed", "failed"],
        )
    with search_col:
        search_text = st.text_input("검색 (제목/증권사)", placeholder="키워드 입력")

    filtered = docs
    if status_filter != "전체":
        filtered = [d for d in filtered if d.status.value == status_filter]
    if search_text.strip():
        q = search_text.strip().lower()
        filtered = [
            d
            for d in filtered
            if q in (d.title or "").lower() or q in (d.brokerage or "").lower()
        ]

    if not filtered:
        st.warning("조건에 맞는 문서가 없습니다.")
        return

    doc_labels = {
        d.doc_id: f"{d.title or d.file_name} | {d.brokerage or '-'} | {d.anl_dt or '-'} | {d.status.value}"
        for d in filtered
    }
    doc_ids = list(doc_labels.keys())

    default_index = 0
    if st.session_state.selected_doc_id in doc_ids:
        default_index = doc_ids.index(st.session_state.selected_doc_id)

    selected_id = st.selectbox(
        "문서 선택",
        doc_ids,
        index=default_index,
        format_func=lambda doc_id: doc_labels[doc_id],
    )
    st.session_state.selected_doc_id = selected_id

    doc = next(d for d in filtered if d.doc_id == selected_id)
    pdf_path = Path(doc.file_path)

    meta_col1, meta_col2, meta_col3 = st.columns(3)
    meta_col1.write(f"**증권사:** {doc.brokerage or '-'}")
    meta_col2.write(f"**분석일:** {doc.anl_dt or '-'}")
    meta_col3.write(f"**상태:** {doc.status.value}")

    if not pdf_path.exists():
        st.error(f"PDF 파일을 찾을 수 없습니다: {pdf_path}")
        return

    if pdf_path.stat().st_size > 0:
        _show_pdf(pdf_path)

    with open(pdf_path, "rb") as f:
        st.download_button(
            label="PDF 파일 다운로드",
            data=f,
            file_name=doc.file_name,
            mime="application/pdf",
        )


def render_source_citation(source, *, key_prefix: str) -> None:
    title = source.title or source.doc_id
    page = source.page_start or "-"
    score_bits = f"score={source.score:.3f}"
    if source.semantic_score is not None and source.recency_score is not None:
        score_bits += f" (sem={source.semantic_score:.3f}, rec={source.recency_score:.3f})"
    st.markdown(
        f"**{title}** · p.{page} · {source.brokerage or '-'} · "
        f"발행일 {source.anl_dt or '-'} · {score_bits}"
    )
    if source.section_title:
        st.caption(source.section_title)
    st.text(source.excerpt)
    if st.button("PDF에서 보기", key=f"{key_prefix}_view_{source.chunk_id}"):
        st.session_state.selected_doc_id = source.doc_id
        st.info("PDF 열람 탭에서 해당 문서를 선택했습니다.")


def render_chat_tab() -> None:
    st.subheader("채팅")

    has_openai = bool(os.getenv("OPENAI_API_KEY"))
    if not has_openai:
        st.warning(".env에 OPENAI_API_KEY를 설정하세요.")

    with st.sidebar:
        st.markdown("### 채팅 필터")
        brokerage = st.text_input("증권사 필터", key="chat_brokerage")
        doc_id = st.text_input("doc_id 제한", key="chat_doc_id")
        search_mode = st.selectbox(
            "검색 모드",
            options=[mode.value for mode in SearchMode],
            format_func=lambda value: {
                "auto": "자동 (질문에서 분류)",
                "latest": "최신 우선",
                "balanced": "균형",
                "historical": "과거/추이 분석",
                "specific_period": "특정 기간",
            }.get(value, value),
            key="chat_search_mode",
        )
        use_web_search = st.checkbox("웹 검색 사용", value=True, key="chat_web_search")

    for msg_idx, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message["role"] == "assistant" and message.get("sources"):
                with st.expander("참고 리포트"):
                    for src_idx, source in enumerate(message["sources"]):
                        render_source_citation(
                            source,
                            key_prefix=f"hist_{msg_idx}_{src_idx}",
                        )
            if message["role"] == "assistant" and message.get("web_sources"):
                with st.expander("참고 웹"):
                    for source in message["web_sources"]:
                        st.markdown(f"[{source.title}]({source.url})")
                        st.caption(source.excerpt)

    if prompt := st.chat_input("애널리스트 리포트에 대해 질문하세요"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            if not has_openai:
                answer = "OPENAI_API_KEY가 설정되지 않았습니다."
                st.markdown(answer)
                st.session_state.messages.append({"role": "assistant", "content": answer})
            else:
                with st.spinner("답변 생성 중..."):
                    try:
                        result = services.chat(
                            prompt,
                            brokerage=brokerage or None,
                            doc_id=doc_id or None,
                            search_mode=search_mode,
                            use_web_search=use_web_search,
                        )
                        if result.retrieval:
                            st.caption(
                                f"검색 모드: {result.retrieval.search_mode}"
                                + (
                                    f" · {result.retrieval.intent}"
                                    if result.retrieval.intent
                                    else ""
                                )
                            )
                        st.markdown(result.answer)
                        if result.sources:
                            with st.expander("참고 리포트"):
                                msg_idx = len(st.session_state.messages)
                                for src_idx, source in enumerate(result.sources):
                                    render_source_citation(
                                        source,
                                        key_prefix=f"live_{msg_idx}_{src_idx}",
                                    )
                        if result.web_sources:
                            with st.expander("참고 웹"):
                                for source in result.web_sources:
                                    st.markdown(f"[{source.title}]({source.url})")
                                    st.caption(source.excerpt)
                        st.session_state.messages.append(
                            {
                                "role": "assistant",
                                "content": result.answer,
                                "sources": result.sources,
                                "web_sources": result.web_sources,
                            }
                        )
                    except Exception as exc:
                        error_msg = f"오류: {exc}"
                        st.error(error_msg)
                        st.session_state.messages.append(
                            {"role": "assistant", "content": error_msg}
                        )


def main() -> None:
    st.title("FnGuide Crawl")
    st.caption("애널리스트 리포트 수집 · PDF 열람 · RAG 채팅")

    page = st.radio(
        "메뉴",
        ["💬 채팅", "📄 PDF 열람", "⚙️ 파이프라인"],
        horizontal=True,
        label_visibility="collapsed",
    )

    if page == "💬 채팅":
        render_chat_tab()
    elif page == "📄 PDF 열람":
        render_pdf_tab()
    else:
        render_pipeline_tab()


main()
