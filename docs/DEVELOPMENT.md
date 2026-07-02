# FnGuide Crawl 개발자 문서

프로젝트 구조, 데이터 모델, 파이프라인, 확장 방법을 설명합니다.

## 목차

1. [개요](#개요)
2. [아키텍처](#아키텍처)
3. [디렉터리 구조](#디렉터리-구조)
4. [데이터 모델](#데이터-모델)
5. [파이프라인 단계](#파이프라인-단계)
6. [모듈 상세](#모듈-상세)
7. [CLI 구조](#cli-구조)
8. [외부 의존성](#외부-의존성)
9. [로컬 개발 환경](#로컬-개발-환경)
10. [확장 가이드](#확장-가이드)

---

## 개요

FnGuide Crawl은 FnGuide 애널리스트 리포트 PDF를 수집하고 RAG(Retrieval-Augmented Generation) 파이프라인으로 검색·질의응답할 수 있게 하는 Python CLI 프로젝트입니다.

핵심 설계 원칙:

- **PDF 전체를 LLM에 넣지 않는다.** 질문과 관련된 chunk만 검색해 context로 전달한다.
- **문서 상태를 추적한다.** `collected → parsed → indexed` 흐름으로 재처리·실패 복구가 가능하다.
- **메타데이터를 chunk에 포함한다.** 문서명, 증권사, 발행일, 페이지, 섹션 정보를 검색 품질과 출처 표시에 활용한다.

---

## 아키텍처

```text
┌─────────────────────────────────────────────────────────────────┐
│                         main.py (CLI)                           │
└─────────────────────────────────────────────────────────────────┘
         │              │              │              │
         ▼              ▼              ▼              ▼
   ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────┐
   │ fnguide/ │  │ingestion/│  │indexing/ │  │ generation/  │
   │  collect │  │  parse   │  │  index   │  │  chat (RAG)  │
   └──────────┘  └──────────┘  └──────────┘  └──────────────┘
         │              │              │              │
         ▼              ▼              ▼              ▼
   output/pdfs/   documents.db    Qdrant        OpenAI Chat
                  output/chunks/  (vectors)     API
```

### RAG 답변 흐름 (`chat`)

```text
사용자 질문
  → Embedder.embed_query()
  → VectorStore.search()        # top-20
  → AnswerGenerator             # score 필터, 중복 제거, top-8
  → prompt_builder.build_messages()
  → LLMClient.chat()
  → AnswerResult (answer + sources)
```

---

## 디렉터리 구조

```text
fnguidecrawl/
├── main.py                 # CLI 진입점
├── docker-compose.yml      # Qdrant
├── requirements.txt
├── .env.example
│
├── fnguide/                # Phase 0: FnGuide 수집
│   ├── client.py           # 로그인, 리포트 조회, PDF 다운로드
│   └── __init__.py
│
├── app/
│   ├── models/             # 데이터 클래스
│   │   ├── document.py     # DocumentRecord, DocumentStatus
│   │   └── chunk.py        # ChunkRecord
│   │
│   ├── db/                 # SQLite 영속화
│   │   ├── documents.py    # DocumentStore
│   │   └── chunks.py       # ChunkStore
│   │
│   ├── ingestion/          # Phase 0~1: 수집·파싱
│   │   ├── report_metadata.py
│   │   ├── backfill.py
│   │   ├── pdf_parser.py
│   │   ├── text_cleaner.py
│   │   └── pipeline.py     # parse_document()
│   │
│   ├── indexing/           # Phase 1~2: chunk·embedding·Qdrant
│   │   ├── chunker.py
│   │   ├── embedder.py
│   │   ├── vector_store.py
│   │   └── index_pipeline.py
│   │
│   ├── retrieval/          # Phase 2: 검색
│   │   └── retriever.py
│   │
│   ├── generation/         # Phase 3: LLM 답변
│   │   ├── prompt_builder.py
│   │   ├── llm_client.py
│   │   └── answer_generator.py
│   │
│   └── utils/
│       └── file_hash.py
│
├── docs/
│   ├── USAGE.md            # 사용자 문서
│   └── DEVELOPMENT.md      # 이 문서
│
└── output/                 # gitignore (런타임 산출물)
    ├── reports.json
    ├── pdfs/
    ├── documents.db
    └── chunks/
```

---

## 데이터 모델

### DocumentStatus

```python
class DocumentStatus(StrEnum):
    COLLECTED = "collected"   # PDF 수집 완료
    PARSED = "parsed"         # chunk 생성 완료
    INDEXED = "indexed"       # Qdrant 색인 완료
    FAILED = "failed"         # 처리 실패
```

### documents 테이블 (SQLite)

| 컬럼 | 타입 | 설명 |
|------|------|------|
| `doc_id` | TEXT PK | `str(RPT_ID)` |
| `rpt_id` | INTEGER UNIQUE | FnGuide 리포트 ID |
| `file_name`, `file_path` | TEXT | PDF 파일 정보 |
| `file_hash` | TEXT | SHA-256 |
| `title`, `brokerage`, `anl_dt`, `category` | TEXT | FnGuide 메타 |
| `analysts` | TEXT | 쉼표 구분 애널리스트명 |
| `page_count`, `stock_code` | INTEGER/TEXT | |
| `status` | TEXT | DocumentStatus 값 |
| `collected_at`, `parsed_at`, `indexed_at` | TEXT | ISO 8601 |
| `error_message` | TEXT | 실패 시 메시지 |

### chunks 테이블 (SQLite)

| 컬럼 | 타입 | 설명 |
|------|------|------|
| `chunk_id` | TEXT PK | `{doc_id}_{index:04d}` |
| `doc_id` | TEXT FK | documents.doc_id |
| `chunk_index` | INTEGER | 문서 내 순서 |
| `page_start`, `page_end` | INTEGER | 페이지 범위 |
| `section_title` | TEXT | 섹션 제목 |
| `search_text` | TEXT | embedding 대상 (메타 prefix 포함) |
| `display_text` | TEXT | 답변·출처용 원문 |
| `token_count` | INTEGER | 대략적 토큰 수 |

### Qdrant payload

chunk별 vector와 함께 저장되는 필드:

```json
{
  "chunk_id": "1109451_0003",
  "doc_id": "1109451",
  "file_name": "...",
  "title": "...",
  "brokerage": "삼성선물",
  "anl_dt": "26.07.01",
  "category": null,
  "page_start": 4,
  "page_end": 5,
  "section_title": "OPEC+의태동",
  "display_text": "...",
  "chunk_index": 3,
  "embedding_model": "text-embedding-3-small"
}
```

Point ID는 `uuid5(NAMESPACE_URL, chunk_id)`로 deterministic하게 생성합니다.

---

## 파이프라인 단계

### Phase 0: 수집 (`collect`)

- **입력:** FnGuide API (로그인 + GetReports)
- **출력:** `output/reports.json`, `output/pdfs/*.pdf`, `documents.db` (status=`collected`)
- **핵심:** `FnGuideClient.download_pdfs()` → `register_download()`

### Phase 1: 파싱 (`parse`)

- **입력:** `collected` 문서 PDF
- **처리:** PyMuPDF 추출 → 헤더/푸터 제거 → chunk 분할
- **출력:** `chunks` 테이블, `output/chunks/{doc_id}.json`, status=`parsed`
- **핵심:** `parse_document()` in `app/ingestion/pipeline.py`

### Phase 2: 색인 (`index`)

- **입력:** `parsed` 문서의 chunks
- **처리:** OpenAI embedding → Qdrant upsert
- **출력:** Qdrant vectors, status=`indexed`
- **핵심:** `index_document()` in `app/indexing/index_pipeline.py`

### Phase 3: 답변 (`chat`)

- **입력:** 사용자 질문
- **처리:** vector search → context 선별 → LLM
- **출력:** `AnswerResult` (answer, sources, insufficient_context)
- **핵심:** `AnswerGenerator.answer()` in `app/generation/answer_generator.py`

---

## 모듈 상세

### `fnguide/client.py`

| 클래스/함수 | 역할 |
|-------------|------|
| `FnGuideClient` | 세션 관리, RSA 로그인, API 호출 |
| `ReportSearchParams` | GetReports 검색 파라미터 |
| `download_pdf()` | 단일 PDF 다운로드 |
| `download_pdfs()` | 일괄 다운로드, `DownloadResult` 반환 |
| `extract_report_items()` | API 응답에서 reports 배열 추출 |

### `app/ingestion/pdf_parser.py`

- PyMuPDF `get_text("dict")`로 블록·폰트 크기 추출
- 폰트 크기 기반 heading 감지 (`body_size + 1.5` 이상, 120자 이하)

### `app/ingestion/text_cleaner.py`

- 반복 헤더/푸터: 50% 이상 페이지에 등장하는 짧은 줄 제거
- 페이지 번호, 불필요 공백 정리

### `app/indexing/chunker.py`

청킹 우선순위:

1. heading → 섹션 경계
2. 문단 (`\n\n`)
3. 글자 수 기준 병합 (기본 2400자, overlap 400자)

`search_text` 형식:

```text
[문서명] ...
[증권사] ...
[발행일] ...
[섹션] ...
[페이지] N
[내용] ...
```

### `app/indexing/embedder.py`

- OpenAI `embeddings.create()` batch 호출
- 기본: `text-embedding-3-small`, 1536차원

### `app/indexing/vector_store.py`

- Qdrant collection 생성·upsert·search·delete_by_doc_id
- Cosine distance
- 메타데이터 필터: `doc_id`, `brokerage`, `category`

### `app/generation/answer_generator.py`

Context 선별 로직:

- `retrieval_top_k=20` 으로 1차 검색
- `min_score=0.25` 미만 제외
- `chunk_id` 중복 제거
- 상위 `context_top_k=8` 개를 LLM에 전달
- 결과 없으면 LLM 미호출

---

## CLI 구조

`main.py`는 argparse subparser 패턴을 사용합니다.

| Command | Handler | 설명 |
|---------|---------|------|
| `collect` | `cmd_collect` | FnGuide 수집 |
| `documents list` | `cmd_documents_list` | 문서 목록 |
| `documents backfill` | `cmd_documents_backfill` | 기존 PDF 등록 |
| `documents stats` | `cmd_documents_stats` | 통계 |
| `parse` | `cmd_parse` | PDF 파싱 |
| `index` | `cmd_index` | Qdrant 색인 |
| `search` | `cmd_search` | 벡터 검색 |
| `chat` | `cmd_chat` | RAG 답변 |

공통 헬퍼:

- `_require_openai_key()` — OpenAI API 키 검증
- `_build_embedder()` — Embedder 인스턴스
- `_build_vector_store()` — VectorStore 인스턴스

기본 경로 상수:

```python
DEFAULT_DB_PATH = Path("output/documents.db")
DEFAULT_CHUNKS_DIR = Path("output/chunks")
DEFAULT_QDRANT_URL = "http://localhost:6333"
DEFAULT_QDRANT_COLLECTION = "fnguide_chunks"
```

---

## 외부 의존성

| 패키지 | 용도 |
|--------|------|
| `requests`, `cryptography` | FnGuide HTTP·RSA 로그인 |
| `python-dotenv` | `.env` 로드 |
| `pymupdf` | PDF 텍스트 추출 |
| `openai` | Embedding + Chat |
| `qdrant-client` | Vector DB |

인프라:

| 서비스 | 용도 | 기본 포트 |
|--------|------|-----------|
| Qdrant | Vector storage | 6333 (HTTP), 6334 (gRPC) |

---

## 로컬 개발 환경

### 설치

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
docker compose up -d qdrant
```

### 문법 검사

```bash
python -m py_compile main.py app/**/*.py fnguide/*.py
```

### 파이프라인 단계별 테스트

```bash
# 수집 (FnGuide 계정 필요)
python main.py collect --download-pdfs --max-pages 1

# 파싱
python main.py parse --all --limit 1

# 색인 (OpenAI API 키 필요)
python main.py index --limit 1

# 검색·채팅
python main.py search "테스트"
python main.py chat "테스트"
```

### In-memory Qdrant (단위 테스트)

`VectorStore(url=":memory:")` 로 Docker 없이 vector store 로직을 테스트할 수 있습니다.

---

## 확장 가이드

### Phase 4 후보: 검색 품질 개선

| 기능 | 추가 위치 | 설명 |
|------|-----------|------|
| Hybrid search (BM25 + dense) | `app/retrieval/hybrid_retriever.py` | 키워드·고유명사 검색 보강 |
| Reranker | `app/retrieval/reranker.py` | bge-reranker 등으로 precision 향상 |
| Query rewriting | `app/retrieval/query_rewriter.py` | LLM으로 검색 쿼리 확장 |

`AnswerGenerator`에서 `Retriever.search()` 결과를 reranker에 통과시키면 됩니다.

### OCR 지원

`pdf_parser.py`에서 추출 텍스트가 `MIN_TOTAL_TEXT_CHARS`(100) 미만이면 OCR fallback을 추가합니다. 후보: PaddleOCR, Tesseract.

### 표 처리

표가 중요한 리포트는 pdfplumber/camelot으로 표를 Markdown table 형태로 별도 chunk에 저장합니다.

### API 서버

FastAPI로 `search`/`chat` 엔드포인트를 노출:

```text
POST /search  { "query": "...", "filters": {...} }
POST /chat    { "question": "...", "filters": {...} }
```

기존 `Retriever`, `AnswerGenerator`를 그대로 재사용하면 됩니다.

### 새 CLI 명령 추가 방법

1. `add_*_parser()` 함수에서 subparser 정의
2. `cmd_*()` 핸들러 구현
3. `build_parser()`에서 subparser 등록

### 문서 재처리 정책

| 작업 | status 영향 | Qdrant |
|------|-------------|--------|
| `parse --force` | → `parsed` | 기존 vector 유지 (재색인 필요) |
| `index --force` | → `indexed` | `delete_by_doc_id` 후 재upsert |
| `collect` (재다운로드) | `parsed`/`indexed` 유지 | 변경 없음 |

파싱 후 반드시 재색인(`index --force`)이 필요합니다.

### 환경 변수 추가 시

1. `.env.example` 업데이트
2. `main.py` 또는 해당 모듈에서 `os.getenv()` 참조
3. `docs/USAGE.md` 환경 변수 표 업데이트

---

## 알려진 제한사항

- **스캔 PDF:** 텍스트 추출 실패 시 `failed` 처리 (OCR 미구현)
- **표/차트:** 일반 텍스트로 flatten되어 구조 손실 가능
- **Hybrid search 미구현:** 순수 vector search만 지원
- **FnGuide RSA 공개키:** `fnguide/client.py`에 하드코딩, 변경 시 수동 갱신 필요
- **chunk 재파싱:** `--force` 시 Qdrant vector는 자동 갱신되지 않음

---

## 관련 문서

- [USAGE.md](./USAGE.md) — CLI 사용법 및 문제 해결
