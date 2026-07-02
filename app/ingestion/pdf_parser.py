from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import fitz


@dataclass
class PageBlock:
    page_number: int
    text: str
    is_heading: bool = False
    font_size: float = 0.0


@dataclass
class ParsedPage:
    page_number: int
    blocks: list[PageBlock]


def extract_pages(pdf_path: str | Path) -> list[ParsedPage]:
    """PDF에서 페이지별 텍스트 블록을 추출합니다."""
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF 없음: {path}")

    doc = fitz.open(path)
    pages: list[ParsedPage] = []

    try:
        for page_index in range(len(doc)):
            page = doc[page_index]
            blocks = _extract_page_blocks(page, page_index + 1)
            pages.append(ParsedPage(page_number=page_index + 1, blocks=blocks))
    finally:
        doc.close()

    return pages


def _extract_page_blocks(page: fitz.Page, page_number: int) -> list[PageBlock]:
    data = page.get_text("dict")
    body_size = _estimate_body_font_size(data)
    blocks: list[PageBlock] = []

    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue

        lines: list[str] = []
        max_size = 0.0
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            line_text = "".join(span.get("text", "") for span in spans).strip()
            if not line_text:
                continue
            lines.append(line_text)
            for span in spans:
                max_size = max(max_size, float(span.get("size", 0.0)))

        text = " ".join(lines).strip()
        if not text:
            continue

        is_heading = max_size >= body_size + 1.5 and len(text) <= 120
        blocks.append(
            PageBlock(
                page_number=page_number,
                text=text,
                is_heading=is_heading,
                font_size=max_size,
            )
        )

    if blocks:
        return blocks

    fallback = page.get_text("text").strip()
    if fallback:
        return [PageBlock(page_number=page_number, text=fallback)]
    return []


def _estimate_body_font_size(data: dict) -> float:
    sizes: list[float] = []
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                size = float(span.get("size", 0.0))
                if size > 0:
                    sizes.append(size)

    if not sizes:
        return 10.0

    sizes.sort()
    return sizes[len(sizes) // 2]
