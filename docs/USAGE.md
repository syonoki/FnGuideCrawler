# FnGuide Crawl 사용법

FnGuide 애널리스트 리포트를 수집하고, PDF를 파싱한 뒤, 벡터 검색 및 RAG 기반 질의응답을 수행하는 CLI 도구입니다.

## 목차

1. [설치 및 준비](#설치-및-준비)
2. [환경 변수](#환경-변수)
3. [전체 워크플로우](#전체-워크플로우)
4. [명령어 참조](#명령어-참조)
5. [문서 상태](#문서-상태)
6. [출력 파일](#출력-파일)
7. [문제 해결](#문제-해결)

---

## 설치 및 준비

### 1. Python 가상환경

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 환경 변수 설정

```bash
cp .env.example .env
# .env 파일을 편집해 계정/API 키 입력
```

### 3. Qdrant 실행 (검색·채팅 기능에 필요)

```bash
docker compose up -d qdrant
```

Qdrant 대시보드: http://localhost:6333/dashboard

---

## 환경 변수

| 변수 | 필수 | 설명 | 기본값 |
|------|------|------|--------|
| `FNGUIDE_USER_ID` | collect 시 | FnGuide 로그인 ID | - |
| `FNGUIDE_PASSWORD` | collect 시 | FnGuide 로그인 비밀번호 | - |
| `OPENAI_API_KEY` | index/search/chat 시 | OpenAI API 키 | - |
| `OPENAI_EMBEDDING_MODEL` | 선택 | Embedding 모델 | `text-embedding-3-small` |
| `OPENAI_CHAT_MODEL` | 선택 | Chat 모델 | `gpt-4o-mini` |
| `QDRANT_URL` | 선택 | Qdrant 서버 URL | `http://localhost:6333` |
| `QDRANT_COLLECTION` | 선택 | Qdrant collection 이름 | `fnguide_chunks` |

---

## 전체 워크플로우

```text
[1] collect     FnGuide 리포트 조회 + PDF 다운로드
      ↓
[2] parse       PDF → 텍스트 추출 → chunk 생성
      ↓
[3] index       chunk → embedding → Qdrant 저장
      ↓
[4] search/chat 벡터 검색 또는 LLM 답변
```

### 처음부터 끝까지 (예시)

```bash
# 1. 리포트 조회 + PDF 다운로드
python main.py collect --all-pages --download-pdfs

# 2. PDF 파싱
python main.py parse --all

# 3. Qdrant 색인
python main.py index --all

# 4. 질의응답
python main.py chat "2026년 하반기 원자재 전망 요약"
```

### 이미 PDF를 받아 둔 경우

```bash
python main.py documents backfill
python main.py parse --all
python main.py index --all
python main.py chat "반도체 수요 전망"
```

---

## 명령어 참조

모든 명령은 프로젝트 루트에서 실행합니다.

```bash
python main.py <command> [options]
```

하위 호환을 위해 `collect` subcommand 없이도 기존 플래그를 사용할 수 있습니다.

```bash
python main.py --download-pdfs --all-pages
```

---

### `collect` — 리포트 조회 및 PDF 다운로드

FnGuide에 로그인해 애널리스트 리포트 목록을 조회하고, 선택적으로 PDF를 다운로드합니다. 다운로드 시 `documents.db`에 문서가 자동 등록됩니다.

```bash
# 기간·키워드 조건으로 조회
python main.py collect \
  --from-dt 2026.04.01 \
  --to-dt 2026.07.01 \
  --keyword "반도체"

# 전체 페이지 조회 + PDF 다운로드
python main.py collect --all-pages --download-pdfs

# 종목코드로 필터
python main.py collect --code 005930 --download-pdfs

# 단일 리포트 PDF만 다운로드 (RPT_ID)
python main.py collect --rpt-id 1109451
```

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--from-dt` | 시작일 (`YYYY.MM.DD` 또는 `YYYY-MM-DD`) | 90일 전 |
| `--to-dt` | 종료일 | 오늘 |
| `--keyword` | 검색 키워드 | (없음) |
| `--code` | 종목코드 | (없음) |
| `--all-pages` | 모든 페이지 조회 | off |
| `--max-pages` | 최대 페이지 수 | (없음) |
| `--download-pdfs` | PDF 다운로드 | off |
| `--pdf-dir` | PDF 저장 경로 | `output/pdfs` |
| `--output` | 리포트 JSON 저장 경로 | `output/reports.json` |
| `--db-path` | documents DB 경로 | `output/documents.db` |
| `--rpt-id` | 단일 RPT_ID PDF 다운로드 | (없음) |

---

### `documents` — 문서 레지스트리 관리

#### `documents list` — 등록된 문서 목록

```bash
python main.py documents list
python main.py documents list --status parsed
python main.py documents list --json --limit 10
```

#### `documents backfill` — 기존 PDF/reports.json 일괄 등록

이미 다운로드된 PDF와 `reports.json`을 매칭해 DB에 등록합니다.

```bash
python main.py documents backfill \
  --reports output/reports.json \
  --pdf-dir output/pdfs
```

#### `documents stats` — 상태별 통계

```bash
python main.py documents stats
```

문서 수, chunk 수, Qdrant vector 수를 확인할 수 있습니다.

---

### `parse` — PDF 파싱 및 chunk 생성

`collected` 상태 문서의 PDF에서 텍스트를 추출하고 chunk로 분할합니다. 완료 후 상태는 `parsed`로 변경됩니다.

```bash
# collected 문서 전체 파싱
python main.py parse --all

# 특정 문서만
python main.py parse --doc-id 1109451

# 재파싱 (parsed/indexed 포함)
python main.py parse --doc-id 1109451 --force

# 1건만 테스트
python main.py parse --all --limit 1
```

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--chunk-size` | chunk 최대 글자 수 | 2400 |
| `--chunk-overlap` | chunk overlap 글자 수 | 400 |
| `--chunks-dir` | chunk JSON 저장 경로 | `output/chunks` |

---

### `index` — Embedding 및 Qdrant 색인

`parsed` 상태 문서의 chunk를 OpenAI embedding으로 변환해 Qdrant에 저장합니다. 완료 후 상태는 `indexed`로 변경됩니다.

```bash
# parsed 문서 전체 색인
python main.py index --all

# 1건 테스트
python main.py index --limit 1

# 특정 문서
python main.py index --doc-id 1109451

# 재색인
python main.py index --doc-id 1109451 --force
```

**사전 조건:** Qdrant 실행, `.env`에 `OPENAI_API_KEY` 설정

---

### `search` — 벡터 검색

질문과 유사한 chunk를 Qdrant에서 검색합니다. LLM 없이 검색 결과만 확인할 때 사용합니다.

```bash
python main.py search "OPEC+ 생산 전망"
python main.py search "반도체 수요" --brokerage "신한투자증권" --top-k 5
python main.py search "ETF 섹터" --json
```

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--top-k` | 반환할 결과 수 | 10 |
| `--brokerage` | 증권사 필터 | (없음) |
| `--category` | 카테고리 필터 | (없음) |
| `--doc-id` | 특정 문서로 제한 | (없음) |
| `--score-threshold` | 최소 유사도 점수 | (없음) |

---

### `chat` — RAG 기반 LLM 답변

벡터 검색으로 관련 chunk를 찾은 뒤, LLM이 context 기반으로 답변합니다. 문서명·페이지 등 출처 정보를 함께 제공합니다.

```bash
python main.py chat "2026년 하반기 원자재 전망 요약"
python main.py chat "주요 리스크 요인은?" --brokerage "DB증권"
python main.py chat "반도체 전망" --json
```

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--retrieval-top-k` | 1차 검색 chunk 수 | 20 |
| `--context-top-k` | LLM에 전달할 chunk 수 | 8 |
| `--min-score` | context 포함 최소 유사도 | 0.25 |
| `--chat-model` | OpenAI chat 모델 | `gpt-4o-mini` |
| `--brokerage` | 증권사 필터 | (없음) |
| `--doc-id` | 특정 문서로 제한 | (없음) |

검색 결과가 부족하면 LLM을 호출하지 않고 *"제공된 문서에서 관련 내용을 찾지 못했습니다"* 메시지를 반환합니다.

#### JSON 출력 예시

```bash
python main.py chat "원자재 전망" --json
```

```json
{
  "question": "원자재 전망",
  "answer": "...",
  "insufficient_context": false,
  "sources": [
    {
      "chunk_id": "1109451_0003",
      "doc_id": "1109451",
      "score": 0.8123,
      "title": "2026년 하반기 원자재 전망",
      "brokerage": "삼성선물",
      "page_start": 4,
      "section_title": "OPEC+의태동",
      "excerpt": "..."
    }
  ]
}
```

---

## 문서 상태

각 PDF는 `documents.db`에서 아래 상태로 관리됩니다.

| 상태 | 의미 |
|------|------|
| `collected` | PDF 다운로드 완료, 파싱 대기 |
| `parsed` | 텍스트 추출·chunk 생성 완료, 색인 대기 |
| `indexed` | Qdrant 색인 완료, 검색·채팅 가능 |
| `failed` | 파싱 또는 색인 실패 |

상태 확인:

```bash
python main.py documents list --status failed
python main.py documents stats
```

---

## 출력 파일

| 경로 | 설명 |
|------|------|
| `output/reports.json` | FnGuide 리포트 목록 API 응답 |
| `output/pdfs/` | 다운로드된 PDF 파일 |
| `output/documents.db` | 문서·chunk SQLite DB |
| `output/chunks/{doc_id}.json` | 문서별 chunk JSON (디버깅용) |

> `output/` 디렉터리는 `.gitignore`에 포함되어 있습니다.

---

## 문제 해결

### 로그인 실패

- `.env`의 `FNGUIDE_USER_ID`, `FNGUIDE_PASSWORD` 확인
- FnGuide에서 다른 기기 로그인 중이면 세션 해제 후 재시도

### `OPENAI_API_KEY가 필요합니다`

- `.env`에 OpenAI API 키 설정
- `index`, `search`, `chat` 명령에 필요

### Qdrant 연결 실패

```bash
docker compose up -d qdrant
curl http://localhost:6333/collections
```

### 파싱 실패 (`status=failed`)

- 스캔 PDF 등 텍스트 추출이 안 되는 경우 발생
- `python main.py documents list --status failed`로 확인
- `error_message`는 DB에 저장됨

### 검색/채팅 결과가 없음

1. `python main.py documents stats` — `indexed` 문서·vectors 수 확인
2. `python main.py index --all` — 색인 재실행
3. `--min-score`를 낮춰 재시도: `python main.py chat "..." --min-score 0.15`

### 재처리

```bash
# 파싱 재실행
python main.py parse --doc-id 1109451 --force

# 색인 재실행
python main.py index --doc-id 1109451 --force
```

---

## 도움말

각 명령의 상세 옵션은 `-h`로 확인할 수 있습니다.

```bash
python main.py --help
python main.py collect --help
python main.py parse --help
python main.py index --help
python main.py search --help
python main.py chat --help
```
