"""Multi-day cricket Test match daily re-issue helpers (#14178).

The Odds API emits a fresh 32-hex ``external_id`` whenever overnight Test
match odds re-open between stumps and the next day's first ball, stamping each
day's listing with that day's scheduled start (Day 1 + 1..4 days at the same
session hour, with minor weather/over-rate shifts up to ~30m).

The constants and predicates live here so ingestion
(:mod:`app.services.event_registry`), serve-time folding
(:mod:`app.utils.event_twin_fold`), and event-page resolution
(:mod:`app.utils.serve_fold_absorbed` / :mod:`app.routes.events`) share one
definition of a multi-day Test continuation window.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.services.anchor_channel import DUPLICATE_TAG_PREFIX
from app.utils.name_normalization import strip_diacritics

MULTIDAY_TEST_SPORT_KEYS = frozenset({"cricket_test_match"})
MULTIDAY_TEST_MIN_GAP = timedelta(hours=16)
MULTIDAY_TEST_CONSECUTIVE_MAX_GAP = timedelta(hours=32)
MULTIDAY_TEST_MAX_SPAN = timedelta(days=4, hours=4)
MULTIDAY_TEST_CLOCK_DRIFT = timedelta(hours=2)

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SECONDS_PER_DAY = 86_400


def squash_multiday_team(name: Optional[str]) -> str:
    """Lowercase alphanumeric-only team spelling for exact ordered Test pairing."""
    if not name:
        return ""
    return _NON_ALNUM.sub("", strip_diacritics(name).lower())


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None or not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _time_of_day_diff_seconds(a: datetime, b: datetime) -> int:
    sec_a = a.hour * 3600 + a.minute * 60 + a.second
    sec_b = b.hour * 3600 + b.minute * 60 + b.second
    raw = abs(sec_a - sec_b)
    return min(raw, _SECONDS_PER_DAY - raw)


def _within_multiday_window(
    start_commence: Optional[datetime],
    candidate_commence: Optional[datetime],
    max_gap: timedelta,
) -> bool:
    t0 = _as_utc(start_commence)
    tk = _as_utc(candidate_commence)
    if t0 is None or tk is None:
        return False
    delta = tk - t0
    if not (MULTIDAY_TEST_MIN_GAP <= delta <= max_gap):
        return False
    return (
        _time_of_day_diff_seconds(t0, tk)
        <= int(MULTIDAY_TEST_CLOCK_DRIFT.total_seconds())
    )


def is_same_multiday_test_day(
    day1_commence: Optional[datetime],
    candidate_commence: Optional[datetime],
) -> bool:
    """True when ``candidate_commence`` lies within one Test match span of Day 1."""
    return _within_multiday_window(
        day1_commence, candidate_commence, MULTIDAY_TEST_MAX_SPAN
    )


def is_consecutive_multiday_test_day(
    prev_commence: Optional[datetime],
    next_commence: Optional[datetime],
) -> bool:
    """True when ``next_commence`` starts one day after ``prev_commence`` at the same hour."""
    return _within_multiday_window(
        prev_commence, next_commence, MULTIDAY_TEST_CONSECUTIVE_MAX_GAP
    )


def has_proven_duplicate_tag(event_tags: Any) -> bool:
    """True when ``event_tags`` already names a ``provenance:duplicate-of:`` target."""
    if isinstance(event_tags, str):
        try:
            event_tags = json.loads(event_tags)
        except ValueError:
            return DUPLICATE_TAG_PREFIX in event_tags
    if not isinstance(event_tags, (list, tuple)):
        return False
    return any(
        isinstance(tag, str) and tag.startswith(DUPLICATE_TAG_PREFIX)
        for tag in event_tags
    )
