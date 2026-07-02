from __future__ import annotations

from datetime import date, datetime, timezone


def parse_anl_dt(value: str | None) -> date | None:
    """FnGuide ANL_DT (예: '26.07.01', '260701')를 date로 변환합니다."""
    if not value:
        return None

    text = value.strip().replace(".", "").replace("-", "").replace("/", "")
    if len(text) != 6 or not text.isdigit():
        return None

    yy = int(text[0:2])
    mm = int(text[2:4])
    dd = int(text[4:6])
    year = 2000 + yy

    try:
        return date(year, mm, dd)
    except ValueError:
        return None


def date_to_epoch(value: date | datetime) -> int:
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    return int(dt.timestamp())


def datetime_to_epoch(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp())
