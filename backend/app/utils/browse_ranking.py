"""Browse-by-category ranking helpers for Ruling 480: A (#140xx).

Categories on the website Search tab open on their biggest markets first
(derived from already-stored volume, liquidity, cross-source coverage, and
tier), while demoting short-horizon intraday up-or-down contracts and capping
repeated market templates to at most two entries in the first ten results.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable, Sequence, TypeVar

from app.utils.feed_market_quality import (
    is_daily_direction_filler,
    is_intraday_asset_direction,
)

T = TypeVar("T")

# Broader intraday/short-window up-or-down detection for browse ranking so that
# 15-minute FX, commodity, and crypto contracts never flood Economics slots 1-10
# regardless of whether their ticker is in feed_market_quality's asset list.
_UP_OR_DOWN_RE = re.compile(r"\bup\s+or\s+down\b", re.IGNORECASE)
_SHORT_WINDOW_RE = re.compile(
    r"(\b\d+\s*(?:min(?:ute)?s?|m|hr|hour)\b"
    r"|\bhourly\b"
    r"|\b\d{1,2}:\d{2}\s*(?:am|pm)\s*[-–—]\s*\d{1,2}:\d{2}\s*(?:am|pm)\b)",
    re.IGNORECASE,
)

_NAMED_TEMPLATES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("rotten_tomatoes", re.compile(r"\b(?:rotten\s+tomatoes|tomatometer)\b", re.I)),
    ("billboard_chart", re.compile(r"\bbillboard\b", re.I)),
    ("box_office", re.compile(r"\b(?:box\s+office|opening\s+weekend)\b", re.I)),
    ("fed_decision", re.compile(r"\b(?:fed\s+decision|federal\s+reserve\b.*\brate|fomc)\b", re.I)),
    ("cpi_inflation", re.compile(r"\b(?:cpi|consumer\s+price|inflation)\b", re.I)),
    ("gdp", re.compile(r"\bgdp\b", re.I)),
    ("jobs_payroll", re.compile(r"\b(?:nonfarm|payroll|unemployment|jobs\s+report)\b", re.I)),
    ("price_threshold", re.compile(r"\b(?:closes?\s+above|price\s+above|finish\s+above)\b", re.I)),
    ("weather_bucket", re.compile(r"\b(?:high\s+temp|temperature|rainfall|snowfall)\b", re.I)),
    ("social_count", re.compile(r"\b(?:tweets?|truth\s+social|posts\b.*\b\d+)\b", re.I)),
)

_MENTIONS_RE = re.compile(
    r"\b(?:what\s+will|will)\s+([a-z0-9][a-z0-9\s.'-]{1,30}?)\s+say\b",
    re.IGNORECASE,
)
_STREAMING_CHART_RE = re.compile(
    r"\b(spotify|apple\s+music|netflix)\b.*\b(#\d+|top\s+\d+|chart|most\s+streamed)\b",
    re.IGNORECASE,
)
_SERIES_PREFIX_ALLOWLIST = frozenset({
    "oscars",
    "grammys",
    "emmys",
    "golden globes",
    "nba",
    "nfl",
    "mlb",
    "nhl",
    "f1",
    "ufc",
    "fed",
})

_MONTH_PATTERN = (
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\b"
)
_DATE_MONTH_RE = re.compile(_MONTH_PATTERN, re.IGNORECASE)
_YEAR_RE = re.compile(r"\b20\d{2}(?:[-–]\d{2,4})?\b")
_ORDINAL_RANK_RE = re.compile(r"(?:#\d+|\btop\s+\d+\b|\b\d+(?:st|nd|rd|th)\b)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\$?\d+(?:[.,:/-]\d+)*%?")
_WHITESPACE_RE = re.compile(r"\s+")


def is_browse_intraday_up_or_down(name: str | None) -> bool:
    """Return True if *name* is an intraday / 15-minute up-or-down market."""
    if not name:
        return False
    if is_intraday_asset_direction(name):
        return True
    return bool(_UP_OR_DOWN_RE.search(name) and _SHORT_WINDOW_RE.search(name))


def _normalize_token(text: str) -> str:
    cleaned = _YEAR_RE.sub("", text.lower())
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" :-–—·?.,")
    return cleaned


def browse_template_key(market: Any) -> str:
    """Return a canonical template key for bounding repeated market templates."""
    name = (getattr(market, "name", None) or "").strip()
    lower = name.lower()

    if is_browse_intraday_up_or_down(name) or is_daily_direction_filler(name) or _UP_OR_DOWN_RE.search(name):
        return "tpl:up_or_down"

    for key, pattern in _NAMED_TEMPLATES:
        if pattern.search(name):
            return f"tpl:{key}"

    streaming = _STREAMING_CHART_RE.search(name)
    if streaming:
        platform = re.sub(r"\s+", "_", streaming.group(1).lower())
        return f"tpl:streaming_chart:{platform}"

    mentions = _MENTIONS_RE.search(name)
    if mentions:
        speaker = re.sub(r"\s+", " ", mentions.group(1).lower()).strip()
        return f"tpl:mentions:{speaker}"

    # Group recurring series such as "Spain General Election: ..." or "Oscars 2027: ..."
    for sep in (":", "·"):
        if sep in name:
            raw_prefix = name.split(sep, 1)[0]
            norm_prefix = _normalize_token(raw_prefix)
            tokens = norm_prefix.split()
            if len(tokens) >= 2 or norm_prefix in _SERIES_PREFIX_ALLOWLIST:
                return f"tpl:prefix:{norm_prefix}"

    group_id = getattr(market, "group_id", None)
    if group_id:
        return f"tpl:group:{group_id}"

    skeleton = _YEAR_RE.sub("<yr>", lower)
    skeleton = _DATE_MONTH_RE.sub("<mo>", skeleton)
    skeleton = _ORDINAL_RANK_RE.sub("<rank>", skeleton)
    skeleton = _NUMBER_RE.sub("<num>", skeleton)
    skeleton = _WHITESPACE_RE.sub(" ", skeleton).strip()
    return f"tpl:name:{skeleton}"


def apply_browse_first_ten_cap(
    markets: Sequence[T],
    *,
    limit: int,
    cap: int = 2,
    head_size: int = 10,
    is_intraday: Callable[[T], bool] | None = None,
    template_key: Callable[[T], str] = browse_template_key,
) -> list[T]:
    """Enforce template diversity and intraday demotion on page 1 without shrinking output.

    * Preserves relative biggest-first order inside every bucket.
    * Demotes intraday up-or-down contracts behind all primary markets.
    * Fills the first *head_size* (10) slots with at most *cap* (2) items per template.
    * Appends deferred primary items and then intraday items so ``len(result) == min(limit, len(markets))``.
    """
    if not markets or limit <= 0:
        return []

    check_intraday = is_intraday or (lambda m: is_browse_intraday_up_or_down(getattr(m, "name", None)))
    primary: list[T] = []
    intraday: list[T] = []
    for market in markets:
        if check_intraday(market):
            intraday.append(market)
        else:
            primary.append(market)

    head: list[T] = []
    deferred: list[T] = []
    template_counts: Counter[str] = Counter()
    idx = 0
    while idx < len(primary) and len(head) < head_size:
        item = primary[idx]
        idx += 1
        key = template_key(item)
        if template_counts[key] < cap:
            template_counts[key] += 1
            head.append(item)
        else:
            deferred.append(item)

    ordered: list[T] = head + deferred + primary[idx:] + intraday
    return ordered[:limit]
