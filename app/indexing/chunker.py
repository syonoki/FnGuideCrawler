from __future__ import annotations

from dataclasses import dataclass

from app.ingestion.pdf_parser import PageBlock, ParsedPage
from app.models.chunk import ChunkRecord
from app.models.document import DocumentRecord

DEFAULT_CHUNK_SIZE = 2400
DEFAULT_CHUNK_OVERLAP = 400
MIN_CHUNK_CHARS = 80


@dataclass
class Paragraph:
    page: int
    text: str
    section_title: str | None = None


def chunk_document(
    pages: list[ParsedPage],
    doc: DocumentRecord,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[ChunkRecord]:
    """페이지 텍스트를 검색/답변용 chunk로 분할합니다."""
    paragraphs = _pages_to_paragraphs(pages)
    if not paragraphs:
        return []

    raw_chunks = _merge_paragraphs(paragraphs, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    return [
        _to_chunk_record(doc, index, chunk)
        for index, chunk in enumerate(raw_chunks)
    ]


def estimate_tokens(text: str) -> int:
    """토큰 수를 대략 추정합니다 (한글/영문 혼합)."""
    return max(1, len(text) // 3)


@dataclass
class _RawChunk:
    paragraphs: list[Paragraph]


def _pages_to_paragraphs(pages: list[ParsedPage]) -> list[Paragraph]:
    paragraphs: list[Paragraph] = []
    current_section: str | None = None

    for page in pages:
        buffer: list[str] = []
        for block in page.blocks:
            if block.is_heading:
                if buffer:
                    paragraphs.extend(_split_paragraph_text(page.page_number, "\n".join(buffer), current_section))
                    buffer = []
                current_section = block.text
                continue
            buffer.append(block.text)

        if buffer:
            paragraphs.extend(_split_paragraph_text(page.page_number, "\n".join(buffer), current_section))

    return [p for p in paragraphs if len(p.text) >= MIN_CHUNK_CHARS]


def _split_paragraph_text(page: int, text: str, section_title: str | None) -> list[Paragraph]:
    parts = [part.strip() for part in text.split("\n\n") if part.strip()]
    if not parts:
        parts = [text.strip()] if text.strip() else []
    return [Paragraph(page=page, text=part, section_title=section_title) for part in parts]


def _merge_paragraphs(
    paragraphs: list[Paragraph],
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> list[_RawChunk]:
    chunks: list[_RawChunk] = []
    current: list[Paragraph] = []
    current_len = 0

    for paragraph in paragraphs:
        para_len = len(paragraph.text)
        if current and current_len + para_len + 1 > chunk_size:
            chunks.append(_RawChunk(paragraphs=list(current)))
            current = _apply_overlap(current, chunk_overlap)
            current_len = sum(len(p.text) for p in current) + max(0, len(current) - 1)

        current.append(paragraph)
        current_len += para_len + (1 if current_len else 0)

    if current:
        chunks.append(_RawChunk(paragraphs=current))

    return chunks


def _apply_overlap(paragraphs: list[Paragraph], overlap: int) -> list[Paragraph]:
    if overlap <= 0 or not paragraphs:
        return []

    kept: list[Paragraph] = []
    total = 0
    for paragraph in reversed(paragraphs):
        kept.insert(0, paragraph)
        total += len(paragraph.text)
        if total >= overlap:
            break
    return kept


def _to_chunk_record(doc: DocumentRecord, index: int, chunk: _RawChunk) -> ChunkRecord:
    display_text = "\n\n".join(p.text for p in chunk.paragraphs)
    page_start = min(p.page for p in chunk.paragraphs)
    page_end = max(p.page for p in chunk.paragraphs)
    section_title = _resolve_section_title(chunk.paragraphs)

    search_text = _build_search_text(
        title=doc.title,
        brokerage=doc.brokerage,
        anl_dt=doc.anl_dt,
        section_title=section_title,
        page_start=page_start,
        body=display_text,
    )

    return ChunkRecord(
        chunk_id=f"{doc.doc_id}_{index:04d}",
        doc_id=doc.doc_id,
        chunk_index=index,
        page_start=page_start,
        page_end=page_end,
        section_title=section_title,
        search_text=search_text,
        display_text=display_text,
        token_count=estimate_tokens(search_text),
    )


def _resolve_section_title(paragraphs: list[Paragraph]) -> str | None:
    for paragraph in reversed(paragraphs):
        if paragraph.section_title:
            return paragraph.section_title
    return None


def _build_search_text(
    *,
    title: str | None,
    brokerage: str | None,
    anl_dt: str | None,
    section_title: str | None,
    page_start: int,
    body: str,
) -> str:
    parts = []
    if title:
        parts.append(f"[문서명] {title}")
    if brokerage:
        parts.append(f"[증권사] {brokerage}")
    if anl_dt:
        parts.append(f"[발행일] {anl_dt}")
    if section_title:
        parts.append(f"[섹션] {section_title}")
    parts.append(f"[페이지] {page_start}")
    parts.append(f"[내용] {body}")
    return "\n".join(parts)
