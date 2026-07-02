#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from app.db.chunks import ChunkStore
from app.db.documents import DocumentStore
from app.generation.answer_generator import AnswerGenerator
from app.generation.llm_client import LLMClient, LLMConfig
from app.indexing.embedder import Embedder, EmbeddingConfig
from app.indexing.index_pipeline import index_pending_documents
from app.indexing.vector_store import VectorStore
from app.ingestion.backfill import backfill_from_reports
from app.ingestion.pipeline import parse_pending_documents
from app.ingestion.report_metadata import register_download
from app.models.document import DocumentStatus
from app.retrieval.retriever import Retriever, SearchFilters
from app.retrieval.search_mode import SearchMode
from fnguide import FnGuideClient, ReportSearchParams, extract_report_items

DEFAULT_DB_PATH = Path("output/documents.db")
DEFAULT_CHUNKS_DIR = Path("output/chunks")
DEFAULT_QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DEFAULT_QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "fnguide_chunks")
DEFAULT_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
DEFAULT_CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")


def parse_date(value: str):
    for fmt in ("%Y.%m.%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"날짜 형식 오류: {value} (예: 2026.04.02)")


def add_collect_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("collect", help="FnGuide 리포트 조회 및 PDF 다운로드")
    parser.add_argument("--user-id", default=os.getenv("FNGUIDE_USER_ID"))
    parser.add_argument("--password", default=os.getenv("FNGUIDE_PASSWORD"))
    parser.add_argument("--from-dt", type=parse_date, help="시작일 (예: 2026.04.02)")
    parser.add_argument("--to-dt", type=parse_date, help="종료일 (예: 2026.07.01)")
    parser.add_argument("--keyword", default="", help="검색 키워드")
    parser.add_argument("--code", default="", help="종목코드")
    parser.add_argument("--page", type=int, default=1, help="페이지 번호")
    parser.add_argument("--per-page", type=int, default=15, help="페이지당 건수")
    parser.add_argument("--all-pages", action="store_true", help="전체 페이지 조회")
    parser.add_argument("--max-pages", type=int, default=None, help="최대 페이지 수")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output/reports.json"),
        help="JSON 저장 경로",
    )
    parser.add_argument(
        "--download-pdfs",
        action="store_true",
        help="조회한 리포트의 PDF를 다운로드",
    )
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("output/pdfs"),
        help="PDF 저장 디렉터리",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="documents SQLite DB 경로",
    )
    parser.add_argument(
        "--rpt-id",
        type=int,
        default=None,
        help="단일 RPT_ID PDF만 다운로드 (목록 조회 생략)",
    )
    parser.set_defaults(func=cmd_collect)


def add_documents_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("documents", help="문서 레지스트리 관리")
    doc_sub = parser.add_subparsers(dest="documents_cmd", required=True)

    list_parser = doc_sub.add_parser("list", help="등록된 문서 목록")
    list_parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="documents SQLite DB 경로",
    )
    list_parser.add_argument(
        "--status",
        choices=[s.value for s in DocumentStatus],
        help="상태 필터",
    )
    list_parser.add_argument("--limit", type=int, default=None, help="최대 건수")
    list_parser.add_argument("--json", action="store_true", help="JSON 형식 출력")
    list_parser.set_defaults(func=cmd_documents_list)

    backfill_parser = doc_sub.add_parser("backfill", help="기존 PDF/reports.json 등록")
    backfill_parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="documents SQLite DB 경로",
    )
    backfill_parser.add_argument(
        "--reports",
        type=Path,
        default=Path("output/reports.json"),
        help="reports.json 경로",
    )
    backfill_parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("output/pdfs"),
        help="PDF 디렉터리",
    )
    backfill_parser.add_argument("--code", default="", help="종목코드 (메타데이터용)")
    backfill_parser.set_defaults(func=cmd_documents_backfill)

    stats_parser = doc_sub.add_parser("stats", help="상태별 문서 통계")
    stats_parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="documents SQLite DB 경로",
    )
    stats_parser.set_defaults(func=cmd_documents_stats)


def add_parse_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("parse", help="PDF 파싱 및 chunk 생성")
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="documents SQLite DB 경로",
    )
    parser.add_argument(
        "--chunks-dir",
        type=Path,
        default=DEFAULT_CHUNKS_DIR,
        help="chunk JSON 저장 디렉터리",
    )
    parser.add_argument("--doc-id", help="특정 doc_id만 파싱")
    parser.add_argument("--all", action="store_true", help="collected 상태 문서 전체 파싱")
    parser.add_argument("--force", action="store_true", help="parsed/indexed 문서도 재파싱")
    parser.add_argument("--limit", type=int, default=None, help="최대 처리 건수")
    parser.add_argument("--chunk-size", type=int, default=2400, help="chunk 최대 글자 수")
    parser.add_argument("--chunk-overlap", type=int, default=400, help="chunk overlap 글자 수")
    parser.add_argument("--json", action="store_true", help="결과 JSON 출력")
    parser.set_defaults(func=cmd_parse)


def add_index_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("index", help="chunk embedding 및 Qdrant 색인")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--qdrant-url", default=DEFAULT_QDRANT_URL)
    parser.add_argument("--collection", default=DEFAULT_QDRANT_COLLECTION)
    parser.add_argument("--embedding-model", default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--doc-id", help="특정 doc_id만 색인")
    parser.add_argument("--all", action="store_true", help="parsed 상태 문서 전체 색인")
    parser.add_argument("--force", action="store_true", help="indexed 문서도 재색인")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=cmd_index)


def add_search_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("search", help="벡터 검색")
    parser.add_argument("query", help="검색 질문")
    parser.add_argument("--qdrant-url", default=DEFAULT_QDRANT_URL)
    parser.add_argument("--collection", default=DEFAULT_QDRANT_COLLECTION)
    parser.add_argument("--embedding-model", default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--doc-id", help="특정 문서로 제한")
    parser.add_argument("--brokerage", help="증권사 필터")
    parser.add_argument("--category", help="카테고리 필터")
    parser.add_argument(
        "--search-mode",
        choices=[mode.value for mode in SearchMode],
        default=SearchMode.AUTO.value,
        help="검색 모드 (auto=질문에서 자동 분류)",
    )
    parser.add_argument(
        "--no-auto-temporal",
        action="store_true",
        help="질문 기반 발행일 필터/재랭킹 비활성화",
    )
    parser.add_argument("--score-threshold", type=float, default=None)
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=cmd_search)


def add_chat_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("chat", help="RAG 기반 LLM 답변")
    parser.add_argument("question", help="질문")
    parser.add_argument("--qdrant-url", default=DEFAULT_QDRANT_URL)
    parser.add_argument("--collection", default=DEFAULT_QDRANT_COLLECTION)
    parser.add_argument("--embedding-model", default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--chat-model", default=DEFAULT_CHAT_MODEL)
    parser.add_argument("--retrieval-top-k", type=int, default=20, help="1차 검색 chunk 수")
    parser.add_argument("--context-top-k", type=int, default=8, help="LLM context chunk 수")
    parser.add_argument("--min-score", type=float, default=0.25, help="context 최소 유사도")
    parser.add_argument("--doc-id", help="특정 문서로 제한")
    parser.add_argument("--brokerage", help="증권사 필터")
    parser.add_argument("--category", help="카테고리 필터")
    parser.add_argument(
        "--search-mode",
        choices=[mode.value for mode in SearchMode],
        default=SearchMode.AUTO.value,
        help="검색 모드 (auto=질문에서 자동 분류)",
    )
    parser.add_argument(
        "--no-auto-temporal",
        action="store_true",
        help="질문 기반 발행일 필터/재랭킹 비활성화",
    )
    parser.add_argument(
        "--web-search",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="웹 검색 결과를 리포트와 함께 답변에 반영 (기본: 사용)",
    )
    parser.add_argument("--web-max-results", type=int, default=5, help="웹 검색 결과 수")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=cmd_chat)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="FnGuide 애널리스트 리포트 수집 및 문서 관리")
    subparsers = parser.add_subparsers(dest="command")

    add_collect_parser(subparsers)
    add_documents_parser(subparsers)
    add_parse_parser(subparsers)
    add_index_parser(subparsers)
    add_search_parser(subparsers)
    add_chat_parser(subparsers)

    # 하위 호환: subcommand 없이 기존 플래그만 사용하는 경우 collect로 처리
    parser.add_argument("--user-id", default=os.getenv("FNGUIDE_USER_ID"))
    parser.add_argument("--password", default=os.getenv("FNGUIDE_PASSWORD"))
    parser.add_argument("--from-dt", type=parse_date, help=argparse.SUPPRESS)
    parser.add_argument("--to-dt", type=parse_date, help=argparse.SUPPRESS)
    parser.add_argument("--keyword", default="", help=argparse.SUPPRESS)
    parser.add_argument("--code", default="", help=argparse.SUPPRESS)
    parser.add_argument("--page", type=int, default=1, help=argparse.SUPPRESS)
    parser.add_argument("--per-page", type=int, default=15, help=argparse.SUPPRESS)
    parser.add_argument("--all-pages", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--max-pages", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, default=Path("output/reports.json"), help=argparse.SUPPRESS)
    parser.add_argument("--download-pdfs", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pdf-dir", type=Path, default=Path("output/pdfs"), help=argparse.SUPPRESS)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH, help=argparse.SUPPRESS)
    parser.add_argument("--rpt-id", type=int, default=None, help=argparse.SUPPRESS)

    return parser


def cmd_collect(args: argparse.Namespace) -> int:
    if not args.user_id or not args.password:
        print(
            "아이디/비밀번호가 필요합니다. "
            "--user-id/--password 또는 .env 파일(FNGUIDE_USER_ID, FNGUIDE_PASSWORD)을 설정하세요.",
            file=sys.stderr,
        )
        return 1

    store = DocumentStore(args.db_path)
    params = ReportSearchParams(
        from_dt=args.from_dt,
        to_dt=args.to_dt,
        srch_keyword=args.keyword,
        srch_code=args.code,
        cur_page=args.page,
        per_page=args.per_page,
    )

    client = FnGuideClient(user_id=args.user_id, password=args.password)
    client.login()

    if args.rpt_id is not None:
        info = client.get_pdf_viewer_info(args.rpt_id)
        filename = info.download_filename
        if not filename.endswith(".pdf"):
            filename = f"{filename}.pdf"
        dest = client.download_pdf(
            args.rpt_id,
            args.pdf_dir / filename,
            viewer_info=info,
        )
        report = {"RPT_ID": args.rpt_id, "RPT_TITLE": dest.stem}
        register_download(store, report, dest, stock_code=args.code)
        print(f"PDF 저장 완료: {dest}")
        print(f"문서 등록: doc_id={args.rpt_id} (status=collected)")
        return 0

    if args.all_pages:
        results = list(client.iter_all_reports(params, max_pages=args.max_pages))
    else:
        results = [client.get_reports(params)]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"저장 완료: {args.output}")
    if len(results) == 1:
        print(json.dumps(results[0], ensure_ascii=False, indent=2)[:2000])
    else:
        print(f"총 {len(results)}페이지 조회")

    if args.download_pdfs:
        reports = []
        for page in results:
            reports.extend(extract_report_items(page))
        downloads = client.download_pdfs(reports, args.pdf_dir)
        registered = 0
        failed = 0
        for item in downloads:
            if item.error:
                failed += 1
                title = item.report.get("RPT_TITLE") or item.report.get("RPT_ID")
                print(f"FAIL {item.report.get('RPT_ID')}: {title} ({item.error})", file=sys.stderr)
                continue
            if item.path is None:
                continue
            register_download(store, item.report, item.path, stock_code=args.code)
            registered += 1
        new_count = sum(1 for item in downloads if not item.skipped and not item.error and item.path)
        print(f"PDF {len(downloads)}개 처리 ({new_count}개 신규 다운로드, {failed}개 실패): {args.pdf_dir}")
        print(f"문서 {registered}건 등록/갱신: {args.db_path}")

    return 0


def cmd_documents_list(args: argparse.Namespace) -> int:
    store = DocumentStore(args.db_path)
    status = DocumentStatus(args.status) if args.status else None
    docs = store.list_documents(status=status, limit=args.limit)

    if args.json:
        payload = [
            {
                "doc_id": doc.doc_id,
                "rpt_id": doc.rpt_id,
                "file_name": doc.file_name,
                "title": doc.title,
                "brokerage": doc.brokerage,
                "anl_dt": doc.anl_dt,
                "status": doc.status.value,
                "file_hash": doc.file_hash,
                "collected_at": doc.collected_at.isoformat() if doc.collected_at else None,
            }
            for doc in docs
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not docs:
        print("등록된 문서가 없습니다.")
        return 0

    print(f"{'DOC_ID':<10} {'STATUS':<10} {'ANL_DT':<10} {'BROKERAGE':<12} TITLE")
    print("-" * 80)
    for doc in docs:
        title = (doc.title or "")[:40]
        brokerage = (doc.brokerage or "")[:12]
        anl_dt = doc.anl_dt or ""
        print(f"{doc.doc_id:<10} {doc.status.value:<10} {anl_dt:<10} {brokerage:<12} {title}")
    print(f"\n총 {len(docs)}건")
    return 0


def cmd_documents_backfill(args: argparse.Namespace) -> int:
    store = DocumentStore(args.db_path)
    try:
        registered = backfill_from_reports(
            store,
            args.reports,
            args.pdf_dir,
            stock_code=args.code,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"backfill 완료: {len(registered)}건 등록/갱신")
    print(f"DB: {args.db_path}")
    return 0


def _require_openai_key() -> str | None:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print(
            "OPENAI_API_KEY가 필요합니다. .env 파일에 설정하세요.",
            file=sys.stderr,
        )
        return None
    return api_key


def _build_embedder(api_key: str, model: str) -> Embedder:
    return Embedder(
        api_key=api_key,
        config=EmbeddingConfig(model=model),
    )


def _build_vector_store(qdrant_url: str, collection: str) -> VectorStore:
    return VectorStore(url=qdrant_url, collection=collection)


def _build_search_filters(args: argparse.Namespace) -> SearchFilters:
    return SearchFilters(
        doc_id=args.doc_id,
        brokerage=args.brokerage,
        category=args.category,
        search_mode=SearchMode(args.search_mode),
    )


def _auto_temporal_enabled(args: argparse.Namespace) -> bool:
    return not getattr(args, "no_auto_temporal", False)


def cmd_documents_stats(args: argparse.Namespace) -> int:
    store = DocumentStore(args.db_path)
    chunk_store = ChunkStore(args.db_path)
    counts = store.count_by_status()
    if not counts:
        print("등록된 문서가 없습니다.")
        return 0

    total = sum(counts.values())
    for status in DocumentStatus:
        count = counts.get(status.value, 0)
        if count:
            print(f"{status.value:<10} {count:>5}")
    print(f"{'total':<10} {total:>5}")
    print(f"{'chunks':<10} {chunk_store.total_count():>5}")

    try:
        vector_store = _build_vector_store(DEFAULT_QDRANT_URL, DEFAULT_QDRANT_COLLECTION)
        print(f"{'vectors':<10} {vector_store.count_points():>5}")
    except Exception:
        print(f"{'vectors':<10} {'-':>5}")

    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    if not args.doc_id and not args.all and not args.force:
        print("--doc-id, --all, 또는 --force 중 하나를 지정하세요.", file=sys.stderr)
        return 1

    document_store = DocumentStore(args.db_path)
    chunk_store = ChunkStore(args.db_path)

    results = parse_pending_documents(
        document_store=document_store,
        chunk_store=chunk_store,
        chunks_dir=args.chunks_dir,
        doc_id=args.doc_id,
        force=args.force,
        limit=args.limit,
        chunk_size=args.chunk_size,
        chunk_overlap=args.chunk_overlap,
    )

    if args.json:
        payload = [
            {
                "doc_id": result.doc_id,
                "chunk_count": result.chunk_count,
                "page_count": result.page_count,
                "output_path": str(result.output_path) if result.output_path else None,
                "skipped": result.skipped,
                "error": result.error,
            }
            for result in results
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not results:
        print("처리할 문서가 없습니다.")
        return 0

    ok = 0
    skipped = 0
    failed = 0
    for result in results:
        if result.skipped:
            skipped += 1
            print(f"SKIP {result.doc_id}")
        elif result.error:
            failed += 1
            print(f"FAIL {result.doc_id}: {result.error}")
        else:
            ok += 1
            path = result.output_path or "-"
            print(
                f"OK   {result.doc_id}: pages={result.page_count}, "
                f"chunks={result.chunk_count}, json={path}"
            )

    print(f"\n완료: ok={ok}, skipped={skipped}, failed={failed}")
    return 1 if failed else 0


def cmd_index(args: argparse.Namespace) -> int:
    if not args.doc_id and not args.all and not args.force:
        print("--doc-id, --all, 또는 --force 중 하나를 지정하세요.", file=sys.stderr)
        return 1

    api_key = _require_openai_key()
    if api_key is None:
        return 1

    document_store = DocumentStore(args.db_path)
    chunk_store = ChunkStore(args.db_path)
    embedder = _build_embedder(api_key, args.embedding_model)
    vector_store = _build_vector_store(args.qdrant_url, args.collection)

    results = index_pending_documents(
        document_store=document_store,
        chunk_store=chunk_store,
        vector_store=vector_store,
        embedder=embedder,
        doc_id=args.doc_id,
        force=args.force,
        limit=args.limit,
    )

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "doc_id": result.doc_id,
                        "chunk_count": result.chunk_count,
                        "skipped": result.skipped,
                        "error": result.error,
                    }
                    for result in results
                ],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if not results:
        print("처리할 문서가 없습니다.")
        return 0

    ok = skipped = failed = 0
    total_chunks = 0
    for result in results:
        if result.skipped:
            skipped += 1
            print(f"SKIP {result.doc_id}")
        elif result.error:
            failed += 1
            print(f"FAIL {result.doc_id}: {result.error}")
        else:
            ok += 1
            total_chunks += result.chunk_count
            print(f"OK   {result.doc_id}: chunks={result.chunk_count}")

    print(
        f"\n완료: ok={ok}, skipped={skipped}, failed={failed}, "
        f"vectors={vector_store.count_points()}"
    )
    return 1 if failed else 0


def cmd_search(args: argparse.Namespace) -> int:
    api_key = _require_openai_key()
    if api_key is None:
        return 1

    retriever = Retriever(
        embedder=_build_embedder(api_key, args.embedding_model),
        vector_store=_build_vector_store(args.qdrant_url, args.collection),
    )

    try:
        retrieval = retriever.search_with_context(
            args.query,
            top_k=args.top_k,
            filters=_build_search_filters(args),
            score_threshold=args.score_threshold,
            auto_temporal=_auto_temporal_enabled(args),
        )
        results = retrieval.hits
    except Exception as exc:
        print(f"검색 실패: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = {
            "search_mode": retrieval.applied_mode.value,
            "intent": retrieval.analysis.intent if retrieval.analysis else None,
            "date_filter_relaxed": retrieval.date_filter_relaxed,
            "results": [
                {
                    "chunk_id": item.chunk_id,
                    "doc_id": item.doc_id,
                    "score": round(item.score, 4),
                    "semantic_score": round(item.semantic_score or 0.0, 4),
                    "recency_score": round(item.recency_score or 0.0, 4),
                    "title": item.title,
                    "brokerage": item.brokerage,
                    "anl_dt": item.anl_dt,
                    "page_start": item.page_start,
                    "page_end": item.page_end,
                    "section_title": item.section_title,
                    "display_text": item.display_text,
                }
                for item in results
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not results:
        print("검색 결과가 없습니다.")
        return 0

    print(f"질문: {args.query}")
    print(f"검색 모드: {retrieval.applied_mode.value}\n")
    for rank, item in enumerate(results, start=1):
        title = item.title or item.file_name or item.doc_id
        page = item.page_start or "-"
        section = item.section_title or "-"
        preview = item.display_text.replace("\n", " ")[:160]
        print(
            f"{rank}. score={item.score:.4f} "
            f"(sem={item.semantic_score or 0:.4f}, rec={item.recency_score or 0:.4f}) | "
            f"{title} p.{page} | {item.anl_dt or '-'} | "
            f"{item.brokerage or '-'} | {section}"
        )
        print(f"   {preview}")
        print()
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    api_key = _require_openai_key()
    if api_key is None:
        return 1

    retriever = Retriever(
        embedder=_build_embedder(api_key, args.embedding_model),
        vector_store=_build_vector_store(args.qdrant_url, args.collection),
    )
    generator = AnswerGenerator(
        retriever=retriever,
        llm_client=LLMClient(
            api_key=api_key,
            config=LLMConfig(model=args.chat_model),
        ),
        retrieval_top_k=args.retrieval_top_k,
        context_top_k=args.context_top_k,
        min_score=args.min_score,
        use_web_search=args.web_search,
        web_max_results=args.web_max_results,
        auto_temporal=_auto_temporal_enabled(args),
    )

    try:
        result = generator.answer(
            args.question,
            filters=_build_search_filters(args),
            auto_temporal=_auto_temporal_enabled(args),
        )
    except Exception as exc:
        print(f"답변 생성 실패: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = {
            "question": result.question,
            "answer": result.answer,
            "insufficient_context": result.insufficient_context,
            "retrieval": (
                {
                    "search_mode": result.retrieval.search_mode,
                    "intent": result.retrieval.intent,
                    "published_at_gte": result.retrieval.published_at_gte,
                    "published_at_lte": result.retrieval.published_at_lte,
                    "date_filter_relaxed": result.retrieval.date_filter_relaxed,
                }
                if result.retrieval
                else None
            ),
            "sources": [
                {
                    "chunk_id": source.chunk_id,
                    "doc_id": source.doc_id,
                    "score": round(source.score, 4),
                    "semantic_score": round(source.semantic_score or 0.0, 4),
                    "recency_score": round(source.recency_score or 0.0, 4),
                    "title": source.title,
                    "brokerage": source.brokerage,
                    "anl_dt": source.anl_dt,
                    "page_start": source.page_start,
                    "page_end": source.page_end,
                    "section_title": source.section_title,
                    "excerpt": source.excerpt,
                }
                for source in result.sources
            ],
            "web_sources": [
                {
                    "title": source.title,
                    "url": source.url,
                    "excerpt": source.excerpt,
                }
                for source in result.web_sources
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"질문: {result.question}\n")
    if result.retrieval:
        print(
            f"검색 모드: {result.retrieval.search_mode}"
            + (f" ({result.retrieval.intent})" if result.retrieval.intent else "")
        )
    print(result.answer)

    if result.sources:
        print("\n참고 리포트:")
        for source in result.sources:
            title = source.title or source.doc_id
            page = source.page_start or "-"
            print(
                f"- [{source.chunk_id}] score={source.score:.4f} "
                f"(sem={source.semantic_score or 0:.4f}, rec={source.recency_score or 0:.4f}) | "
                f"{title} p.{page} | {source.anl_dt or '-'} | {source.brokerage or '-'}"
            )

    if result.web_sources:
        print("\n참고 웹:")
        for source in result.web_sources:
            print(f"- {source.title} | {source.url}")
    return 0


def main() -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args()

    if args.command is None:
        # 하위 호환: python main.py --download-pdfs ...
        args.command = "collect"
        return cmd_collect(args)

    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 1
    return func(args)


if __name__ == "__main__":
    raise SystemExit(main())
