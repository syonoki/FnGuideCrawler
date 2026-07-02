from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SearchMode(StrEnum):
    AUTO = "auto"
    LATEST = "latest"
    BALANCED = "balanced"
    HISTORICAL = "historical"
    SPECIFIC_PERIOD = "specific_period"


@dataclass(frozen=True)
class ModeProfile:
    w_semantic: float
    w_recency: float
    w_source: float
    half_life_days: int
    lookback_days: int | None = None


MODE_PROFILES: dict[SearchMode, ModeProfile] = {
    SearchMode.LATEST: ModeProfile(
        w_semantic=0.50,
        w_recency=0.40,
        w_source=0.10,
        half_life_days=90,
        lookback_days=90,
    ),
    SearchMode.BALANCED: ModeProfile(
        w_semantic=0.65,
        w_recency=0.25,
        w_source=0.10,
        half_life_days=180,
        lookback_days=180,
    ),
    SearchMode.HISTORICAL: ModeProfile(
        w_semantic=0.80,
        w_recency=0.05,
        w_source=0.15,
        half_life_days=730,
        lookback_days=None,
    ),
    SearchMode.SPECIFIC_PERIOD: ModeProfile(
        w_semantic=0.70,
        w_recency=0.10,
        w_source=0.20,
        half_life_days=365,
        lookback_days=None,
    ),
}


def get_mode_profile(mode: SearchMode) -> ModeProfile:
    if mode == SearchMode.AUTO:
        return MODE_PROFILES[SearchMode.BALANCED]
    return MODE_PROFILES[mode]
