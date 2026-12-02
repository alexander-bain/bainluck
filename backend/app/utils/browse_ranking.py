"""Browse-by-category ranking helpers for Ruling 480: A (#140xx).

Categories on the website Search tab open on their biggest markets first
(derived from already-stored volume, liquidity, cross-source coverage, and
tier), while demoting short-horizon intraday up-or-down contracts and capping
repeated market templates to at most two entries in the first ten results.

Note: when Builder E's shared size number from the ranking program lands, Browse should read that instead.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable, Sequence, TypeVar

from sqlalchemy import and_, or_

from app.utils.feed_market_quality import is_daily_direction_filler

T = TypeVar("T")

#: Bounded prefix window within which template diversity / intraday demotion
#: permutes rows while preserving an exact bijection over all browse pages.
BROWSE_REORDER_WINDOW = 100

# Single definition of 15-minute / short-horizon up-or-down markets shared
# between the SQL ORDER BY demotion and the Python browse helper so neither can
# disagree about which markets move to the end (handles ASCII `-`, en-dash `–`,
# and em-dash `—` time ranges as well as explicit duration labels).
_UP_OR_DOWN_LIKE = "%up or down%"
_SHORT_WINDOW_LIKE_PATTERNS: tuple[str, ...] = (
    "%15 min%",
    "%5 min%",
    "%10 min%",
    "%30 min%",
    "%1 min%",
    "%15m%",
    "%5m%",
    "%30m%",
    "%1 hour%",
    "%hourly%",
    "%am-%am%",
    "%am-%pm%",
    "%pm-%am%",
    "%pm-%pm%",
    "%am\u2013%am%",
    "%am\u2013%pm%",
    "%pm\u2013%am%",
    "%pm\u2013%pm%",
    "%am\u2014%am%",
    "%am\u2014%pm%",
    "%pm\u2014%am%",
    "%pm\u2014%pm%",
)
_UP_OR_DOWN_RE = re.compile(r"\bup\s+or\s+down\b", re.IGNORECASE)
_SHORT_WINDOW_LIKE_REGEXES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(
        ".*".join(re.escape(part) for part in pattern.split("%")),
        re.IGNORECASE | re.DOTALL,
    )
    for pattern in _SHORT_WINDOW_LIKE_PATTERNS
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


def browse_intraday_sql_condition(name_column: Any):
    """Return the SQLAlchemy filter matching intraday / 15-minute up-or-down titles."""
    return and_(
        name_column.ilike(_UP_OR_DOWN_LIKE),
        or_(*(name_column.ilike(pattern) for pattern in _SHORT_WINDOW_LIKE_PATTERNS)),
    )


def is_browse_intraday_up_or_down(name: str | None) -> bool:
    """Return True if *name* matches the shared intraday / 15-minute up-or-down rule."""
    if not name:
        return False
    lower = name.lower()
    if "up or down" not in lower:
        return False
    return any(regex.search(lower) for regex in _SHORT_WINDOW_LIKE_REGEXES)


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


def reorder_browse_window(
    markets: Sequence[T],
    *,
    cap: int = 2,
    head_size: int = 10,
    is_intraday: Callable[[T], bool] | None = None,
    template_key: Callable[[T], str] = browse_template_key,
) -> list[T]:
    """Permute *markets* for template diversity & intraday demotion without dropping items.

    * Preserves relative biggest-first order inside every bucket.
    * Demotes intraday up-or-down contracts behind all primary markets.
    * Fills the first *head_size* (10) slots with at most *cap* (2) items per template.
    * Returns a full permutation (``len(result) == len(markets)``) so every page slice
      over ``[0, BROWSE_REORDER_WINDOW)`` yields every market exactly once.
    """
    if not markets:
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

    return head + deferred + primary[idx:] + intraday


def apply_browse_first_ten_cap(
    markets: Sequence[T],
    *,
    limit: int,
    cap: int = 2,
    head_size: int = 10,
    is_intraday: Callable[[T], bool] | None = None,
    template_key: Callable[[T], str] = browse_template_key,
) -> list[T]:
    """Slice *limit* items from :func:`reorder_browse_window`."""
    if not markets or limit <= 0:
        return []
    return reorder_browse_window(
        markets,
        cap=cap,
        head_size=head_size,
        is_intraday=is_intraday,
        template_key=template_key,
    )[:limit]
