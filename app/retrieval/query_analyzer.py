from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.retrieval.search_mode import SearchMode

LATEST_KEYWORDS = ("최근", "현재", "요즘", "지금", "최신", "근래")
OUTLOOK_KEYWORDS = ("전망", "목표가", "리스크", "실적", "주가", "영향", "우려")
HISTORICAL_KEYWORDS = ("과거", "당시", "예전", "변화", "추이", "변천", "대비", "맞았", "검증")
TREND_KEYWORDS = ("추이", "변화", "변천", "관점")

YEAR_PATTERN = re.compile(r"(20\d{2})\s*년?")
QUARTER_PATTERN = re.compile(
    r"(20\d{2})\s*(?:년\s*)?(?:[Qq]|(?:[1-4]\s*분기)|(?:[1-4]\s*Q))"
)


@dataclass
class QueryAnalysis:
    mode: SearchMode
    intent: str
    published_at_gte: date | None = None
    published_at_lte: date | None = None


def analyze_query(query: str, *, today: date | None = None) -> QueryAnalysis:
    today = today or date.today()
    text = query.strip()

    quarter_match = QUARTER_PATTERN.search(text)
    if quarter_match:
        year = int(quarter_match.group(1))
        quarter_text = quarter_match.group(0)
        quarter = _extract_quarter(quarter_text)
        if quarter is not None:
            start_month = (quarter - 1) * 3 + 1
            end_month = start_month + 2
            start = date(year, start_month, 1)
            if end_month == 12:
                end = date(year, 12, 31)
            else:
                end = date(year, end_month + 1, 1) - timedelta(days=1)
            return QueryAnalysis(
                mode=SearchMode.SPECIFIC_PERIOD,
                intent="specific_quarter",
                published_at_gte=start,
                published_at_lte=end,
            )

    year_matches = YEAR_PATTERN.findall(text)
    if year_matches:
        year = int(year_matches[-1])
        return QueryAnalysis(
            mode=SearchMode.SPECIFIC_PERIOD,
            intent="specific_year",
            published_at_gte=date(year, 1, 1),
            published_at_lte=date(year, 12, 31),
        )

    if _contains_any(text, HISTORICAL_KEYWORDS) or _contains_any(text, TREND_KEYWORDS):
        return QueryAnalysis(
            mode=SearchMode.HISTORICAL,
            intent="historical_or_trend",
        )

    if _contains_any(text, LATEST_KEYWORDS):
        return QueryAnalysis(
            mode=SearchMode.LATEST,
            intent="latest",
            published_at_gte=today - timedelta(days=90),
        )

    if _contains_any(text, OUTLOOK_KEYWORDS):
        return QueryAnalysis(
            mode=SearchMode.BALANCED,
            intent="outlook",
            published_at_gte=today - timedelta(days=365),
        )

    return QueryAnalysis(
        mode=SearchMode.BALANCED,
        intent="default",
        published_at_gte=today - timedelta(days=180),
    )


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def _extract_quarter(text: str) -> int | None:
    upper = text.upper()
    if "1분기" in text or "1Q" in upper or " Q1" in upper:
        return 1
    if "2분기" in text or "2Q" in upper or " Q2" in upper:
        return 2
    if "3분기" in text or "3Q" in upper or " Q3" in upper:
        return 3
    if "4분기" in text or "4Q" in upper or " Q4" in upper:
        return 4
    match = re.search(r"[Qq]([1-4])", text)
    if match:
        return int(match.group(1))
    return None
