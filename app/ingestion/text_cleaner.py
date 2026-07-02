from __future__ import annotations

import re
from collections import Counter

from app.ingestion.pdf_parser import PageBlock, ParsedPage

_PAGE_NUMBER_RE = re.compile(r"^\s*\d{1,4}\s*$")
_BULLET_ONLY_RE = re.compile(r"^\s*[-•·]\s*$")


def clean_pages(pages: list[ParsedPage]) -> list[ParsedPage]:
    """헤더/푸터, 페이지 번호, 불필요 공백을 정제합니다."""
    repeated_lines = _find_repeated_lines(pages)
    cleaned: list[ParsedPage] = []

    for page in pages:
        blocks: list[PageBlock] = []
        for block in page.blocks:
            text = _normalize_text(block.text)
            if not text or _should_drop_line(text, repeated_lines):
                continue
            blocks.append(
                PageBlock(
                    page_number=block.page_number,
                    text=text,
                    is_heading=block.is_heading,
                    font_size=block.font_size,
                )
            )
        if blocks:
            cleaned.append(ParsedPage(page_number=page.page_number, blocks=blocks))

    return cleaned


def _find_repeated_lines(pages: list[ParsedPage], *, min_ratio: float = 0.5) -> set[str]:
    if len(pages) < 3:
        return set()

    counter: Counter[str] = Counter()
    for page in pages:
        seen_on_page: set[str] = set()
        for block in page.blocks:
            normalized = _normalize_text(block.text)
            if not normalized or len(normalized) > 80:
                continue
            seen_on_page.add(normalized)
        counter.update(seen_on_page)

    threshold = max(2, int(len(pages) * min_ratio))
    return {line for line, count in counter.items() if count >= threshold}


def _should_drop_line(text: str, repeated_lines: set[str]) -> bool:
    if text in repeated_lines:
        return True
    if _PAGE_NUMBER_RE.match(text):
        return True
    if _BULLET_ONLY_RE.match(text):
        return True
    if len(text) < 2:
        return True
    return False


def _normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()
