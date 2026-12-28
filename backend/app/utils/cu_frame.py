"""Pure helpers for the CU v2 quantitative frame (C1) and grounded subject (C2).

No DB, no LLM, no imports from ``app.tasks`` — everything decidable from
``(raw LLM output, market title)`` alone lives here so it is cheap to test and
safe to import from anywhere. The writer owns the DB half of grounding (the
alias lookup); this module owns the shapes, the vocabularies, and the
invariant.

**The frame invariant (#1809).** ``value`` and ``unit`` must appear LITERALLY in
the market title. This is a property, not a label: a number the title does not
contain is a hallucination, and the eight regex parsers this profile is meant
to retire (`market_grouping`, `discover_card_archetypes` rung extraction,
`prop_families._parse`, …) each shipped their own version of that bug —
"Pan Am 103" -> 103, "2026-27" -> 27, "W7M" -> 7,000,000. On violation the
sanitizer drops the WHOLE frame and keeps the rest of the profile: a
half-verified frame is worse than none, because a consumer cannot tell which
slot was the invented one.

Literal presence is an ANTI-HALLUCINATION check, not a semantic one. "Pan Am
103" still yields a literal 103; what stops that becoming a rung is the
``measure`` slot, not this predicate. The check's job is only to guarantee that
every number in the frame came out of the title.

**The window (#16673).** ``window_date`` is a date or a season the title states, at
the precision the title gives. The model was asked to copy it and never did: on
Dec 25 2026 none of 15,609 stored profiles had one. It answers in the form
``2026-12-31``, which titles do not use, and usually with the settlement date printed
in the prompt. So code reads the title, and the model's answer only says which date is
meant when a title states several that the settlement date cannot tell apart.

The window is the period the title states, exactly, or it is left out. Markets are
compared by it, so a coarser one puts different periods in one table: "month ending
5 March" beside "month ending 19 March" as March, "Q1 2027" beside "Q2 2027" as 2027,
the 2032/33 season beside the year 2032. A period with no stored form of its own (a
quarter, a half, a fiscal year, a span of dates) is not stored as the year around it.

**Grounding markers (#1809, gotcha #53 discipline).** An unresolved subject is
written as an explicit ``unresolved:<string>`` marker and a market with no
entities at all as ``unresolved:__none__``. Never a silent empty: "the registry
had no match for 'Lionel Messi'" and "the model returned no entities" are
different facts, and a consumer that sees ``None`` for both cannot tell a
coverage gap from a resolver bug.
"""

from __future__ import annotations

import calendar
import math
import re
from datetime import date, datetime, timedelta
from typing import Any, Iterable

FRAME_SLOTS = ("measure", "comparator", "value", "unit", "horizon_kind", "window_date")

# Terms name what is measured. The subject, unit and window are separate
# fields, so a monthly price high and an all-time record have distinct terms.
MEASURES = frozenset({
    "appointment", "approval_rating", "asset_price", "atp_points", "award_result",
    "bankruptcy_filing", "box_office_revenue", "ceasefire", "close_price",
    "daily_views", "data_center_moratorium", "economic_growth", "election_result",
    "employment", "event_count", "exchange_rate", "goals", "high_temperature",
    "housing_starts", "index_close", "inflation_rate", "interest_rate",
    "low_temperature", "market_cap", "magnitude", "nomination", "poll_share", "points",
    "precipitation", "price_high", "price_low", "price_record_high",
    "price_record_low", "ranking", "release_date", "result", "revenue", "rt_score", "runs",
    "snowfall", "subscriber_count", "touchdowns", "tweet_count",
    "unemployment_rate", "victory_margin", "vote_share", "wins",
})
_MEASURE_ALIASES = {
    "fed_funds_rate": "interest_rate",
    "margin": "victory_margin",
    "market_capitalization": "market_cap",
    "rotten_tomatoes_score": "rt_score",
    "subscribers": "subscriber_count",
}

# Comparator vocabulary. Closed set — an unrecognised comparator becomes None
# rather than dropping the frame, because a measure+value with an unreadable
# comparator is still a usable (and verifiable) extraction.
COMPARATORS = frozenset({"gte", "gt", "lte", "lt", "eq", "ne", "range"})

_COMPARATOR_ALIASES = {
    ">=": "gte", "=>": "gte", "≥": "gte", "at_least": "gte", "at least": "gte",
    "no_less_than": "gte", "or_more": "gte", "minimum": "gte",
    ">": "gt", "above": "gt", "over": "gt", "more_than": "gt", "greater_than": "gt",
    "<=": "lte", "=<": "lte", "≤": "lte", "at_most": "lte", "at most": "lte",
    "no_more_than": "lte", "or_fewer": "lte", "or_less": "lte", "maximum": "lte",
    "<": "lt", "below": "lt", "under": "lt", "less_than": "lt", "fewer_than": "lt",
    "=": "eq", "==": "eq", "eq": "eq", "exactly": "eq", "equals": "eq", "is": "eq",
    "!=": "ne", "≠": "ne", "not_equal": "ne", "not": "ne",
    "between": "range", "range": "range", "within": "range",
}

# Horizon vocabulary — the SHAPE of the resolution window, not its date. Kept
# deliberately coarse: consumers bucket by it, they do not do arithmetic on it.
HORIZON_KINDS = frozenset({
    "intraday", "daily", "weekly", "monthly", "quarterly",
    "annual", "multi_year", "open_ended",
})

# Entity types the v2 prompt emits, in primary-subject preference order. A
# resolved entity always outranks an unresolved one; this order only breaks
# ties among equals (a market about "Lionel Messi at the World Cup" is about
# the team/person, not the place).
ENTITY_TYPES = ("team", "person", "org", "event", "work", "place")
_ENTITY_TYPE_RANK = {t: i for i, t in enumerate(ENTITY_TYPES)}

UNRESOLVED_PREFIX = "unresolved:"
# Distinguishes "the model gave us nothing to resolve" from "we tried and
# missed" — two different facts, per the module docstring.
NO_SUBJECT_MARKER = "unresolved:__none__"

# Frame drop reasons. Returned alongside the frame so the writer can count them
# separately: a frame the model declined to emit ("absent") and a frame we threw
# away for failing the invariant are not the same event.
DROP_ABSENT = "absent"
DROP_NOT_AN_OBJECT = "not_an_object"
DROP_NO_MEASURE = "no_measure"
DROP_UNKNOWN_MEASURE = "unknown_measure"
DROP_VALUE_NOT_NUMERIC = "value_not_numeric"
DROP_VALUE_IS_DATE = "value_is_date"
DROP_VALUE_NOT_IN_TITLE = "value_not_in_title"
DROP_UNIT_NOT_IN_TITLE = "unit_not_in_title"

_WS = re.compile(r"\s+")
_MEASURE_STRIP = re.compile(r"[^a-z0-9_]+")
_NULL_TOKENS = {"", "null", "none", "n/a"}
_NUMBER = re.compile(
    r"[+\-−]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)[kmbt]?",
    re.IGNORECASE,
)
_MONTH_NAME = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_TITLE_DATES = re.compile(
    rf"\b(?:(?:{_MONTH_NAME})\.?\s+"
    r"(?:[0-9]{1,2}(?:st|nd|rd|th)?(?:,?\s+[0-9]{4})?|[0-9]{4})"
    r"|[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}"
    r"|[0-9]{4}[-–][0-9]{2,4}(?:-[0-9]{2})?)\b",
    re.IGNORECASE,
)
_BARE_YEAR = re.compile(r"(?<![\w.+\-−])(?:19|20|21)[0-9]{2}(?!\w|\.\d)")
_CURRENCY_SIGNS = ("$", "£", "€", "¥", "₹", "₩")
_AFTER_YEAR_UNIT = re.compile(
    r"\s*(?:[%°]|(?:USD|EUR|GBP|JPY|CAD|AUD|dollars?|cents?|basis points?|bps|"
    r"points?|runs?|goals?|votes?|fans?|people|views?|subscribers?|followers?|"
    r"games?|wins?|days?|hours?|minutes?|seconds?|miles?|kilomet(?:er|re)s?|"
    r"yards?|feet|meters?|units?|cases?|million|billion|trillion)\b)",
    re.IGNORECASE,
)
_WINDOW_DATE_FORMATS = (
    ("%Y-%m-%d", "%Y-%m-%d"),
    ("%m/%d/%Y", "%Y-%m-%d"),
    ("%Y-%m", "%Y-%m"),
    ("%Y", "%Y"),
    ("%B %d, %Y", "%Y-%m-%d"),
    ("%b %d, %Y", "%Y-%m-%d"),
    ("%B %d %Y", "%Y-%m-%d"),
    ("%b %d %Y", "%Y-%m-%d"),
    ("%B %Y", "%Y-%m"),
    ("%b %Y", "%Y-%m"),
    ("%d %B %Y", "%Y-%m-%d"),
    ("%d %b %Y", "%Y-%m-%d"),
)
_MONTH_DAY_FORMATS = ("%B %d", "%b %d")
# "2026-27", "2026–27", "2026/27" and "2026-2027". Consecutive years only: "2026-08" is a month.
_SEASON = re.compile(r"((?:19|20|21)[0-9]{2})[-–—/]((?:19|20|21)?[0-9]{2})")
# The season forms the value check's pattern above does not read.
_SLASH_SEASON = re.compile(r"(?<![\w/.])(?:19|20|21)[0-9]{2}[/—](?:[0-9]{4}|[0-9]{2})(?![\w/])")
# "before 1 July 2027" and "month ending 5 March 2032" give a day. In "win 10 March 2027
# games" the number is a count. With no such word before the number nothing here can tell
# which, so that title states no window at all.
_DAY_BEFORE_MONTH = re.compile(
    r"\b(?:on|by|before|until|till|after|since|through|from|to|dated"
    r"|end(?:s|ed|ing)|start(?:s|ed|ing)|begin(?:s|ning))\s+(?:the\s+)?"
    r"([0-9]{1,2}(?:st|nd|rd|th)?\s+)$",
    re.IGNORECASE,
)
_NUMBER_BEFORE = re.compile(r"(?<![\w.,/–—-])([0-9]{1,2})(?:st|nd|rd|th)?\s+$")
# A part of a year or of a month: "Q4 2026", "fiscal 2027", "Fall 2027", "mid-March 2027".
_PART_COUNT = (
    r"(?:[0-9]{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"fourteen|fifteen|twenty|thirty)"
)
_PART_BEFORE = re.compile(
    r"\b(?:Q[1-4]|[1-4]Q|H[12]|[12]H|FY|fiscal(?:\s+year)?"
    r"|(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|final|next|"
    rf"opening|closing|remaining|past|initial|early|late)\s+(?:{_PART_COUNT}\s+)?"
    r"(?:days?|weeks?|weekends?|fortnights?|months?)\s+(?:of|in)"
    r"|(?:first|second|third|fourth|1st|2nd|3rd|4th|last|final)\s+(?:quarter|half)"
    rf"|{_PART_COUNT}\s+(?:days?|weeks?|weekends?|fortnights?)\s+of"
    r"|weeks?\s+[0-9]{1,2}(?:\s*(?:[-–—]|to|through|thru|and)\s*[0-9]{1,2})?\s+(?:of|in)"
    r"|spring|summer|fall|autumn|winter|early|mid|late)[\s-]+(?:of\s+)?(?:the\s+)?$",
    re.IGNORECASE,
)
_PART_AFTER = re.compile(r"\s*(?:Q[1-4]|H[12])\b", re.IGNORECASE)
# What joins two dates into a span: "March 5 - March 19", "2025 and 2035", "May–June 2027".
_SPAN = r"(?:[-–—/&]|to|through|thru|until|till|and)"
_SPAN_BETWEEN = re.compile(rf"\s*{_SPAN}\s*", re.IGNORECASE)
_MONTH_SPAN_BEFORE = re.compile(rf"\b(?:{_MONTH_NAME})\.?\s*{_SPAN}\s*$", re.IGNORECASE)
_DAY_RANGE_BEFORE_MONTH = re.compile(
    rf"(?<![\w.,])([0-9]{{1,2}})(?:st|nd|rd|th)?\s*{_SPAN}\s*([0-9]{{1,2}})(?:st|nd|rd|th)?\s+$",
    re.IGNORECASE,
)
_DAY_RANGE_AFTER_MONTH_DAY = re.compile(
    r"(?:\s*[-–—]\s*|\s+to\s+|\s+through\s+|\s+thru\s+)([0-9]{1,2})(?:st|nd|rd|th)?"
    r"(?=\s*(?:,?\s*(?:19|20|21)[0-9]{2}\b|[?,.;:)]|$))",
    re.IGNORECASE,
)
_DIGITS_AFTER = re.compile(r"\s*[-–—/]\s*[0-9]")
_DIGITS_BEFORE = re.compile(r"[0-9]\s*[-–—/]\s*$")
_DEADLINE_BEFORE = re.compile(
    r"\b(?:before|by|until|till|through|after|since|ahead of|prior to|(?:end|start) of)"
    r"\s+(?:the\s+)?$",
    re.IGNORECASE,
)
# How long after its window a market may still settle. A stated day or month settles
# within weeks; a season or a year can wait for a yearly report.
_SETTLES_BEFORE = timedelta(days=7)
_SETTLES_AFTER_DAY = timedelta(days=92)
_SETTLES_AFTER_YEAR = timedelta(days=366)


def normalize_measure(value: Any) -> str | None:
    """Return the canonical measure only when the vocabulary defines it."""
    if not isinstance(value, str):
        return None
    token = _WS.sub("_", value.strip().lower())
    token = _MEASURE_STRIP.sub("_", token).strip("_")
    token = re.sub(r"_{2,}", "_", token)
    token = _MEASURE_ALIASES.get(token, token)
    return token if token in MEASURES else None


def normalize_comparator(value: Any) -> str | None:
    """Map a comparator (symbol or word) into :data:`COMPARATORS`, else None."""
    if not isinstance(value, str):
        return None
    raw = value.strip().lower()
    if not raw or raw in {"null", "none", "n/a"}:
        return None
    if raw in COMPARATORS:
        return raw
    collapsed = _WS.sub("_", raw)
    return _COMPARATOR_ALIASES.get(raw) or _COMPARATOR_ALIASES.get(collapsed)


def normalize_horizon_kind(value: Any) -> str | None:
    """Map a horizon into :data:`HORIZON_KINDS`, else None."""
    if not isinstance(value, str):
        return None
    token = _WS.sub("_", value.strip().lower())
    return token if token in HORIZON_KINDS else None


def normalize_value(value: Any) -> str | None:
    """Accept a finite numeric token, preserving commas, signs and magnitudes."""
    if type(value) is int:
        token = str(value)
    elif isinstance(value, float) and math.isfinite(value):
        token = str(int(value)) if value.is_integer() else repr(value)
    elif isinstance(value, str):
        token = value.strip()
    else:
        return None
    return token if len(token) <= 40 and _NUMBER.fullmatch(token) else None


def _supplied(raw: Any) -> bool:
    return raw is not None and (not isinstance(raw, str) or raw.strip().lower() not in _NULL_TOKENS)


def _is_season(window: str) -> bool:
    """"2026-27" is a season; "2026-08" is a month and "--12-31" a day without a year."""
    return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}", window)) and int(window[5:]) > 12


def _stored_window(token: str) -> str | None:
    """One written date or season in its stored form, at the precision it was written."""
    season = _SEASON.fullmatch(token)
    if season and int(season[2][-2:]) > 12:
        start, end = int(season[1]), season[2]
        follows = end == str(start + 1) if len(end) == 4 else int(end) == (start + 1) % 100
        return f"{start}-{end[-2:]}" if follows else None
    token = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", token, flags=re.IGNORECASE)
    token = re.sub(r"(?<=[A-Za-z])\.(?=\s)", "", token)
    token = re.sub(r"\bSept\b", "Sep", token, flags=re.IGNORECASE)
    for source_format, target_format in _WINDOW_DATE_FORMATS:
        try:
            parsed = datetime.strptime(token, source_format)
        except ValueError:
            continue
        return parsed.strftime(target_format) if 1900 <= parsed.year < 2200 else None
    for source_format in _MONTH_DAY_FORMATS:
        try:
            # Use a leap year to validate month and day without inventing a year.
            return datetime.strptime(f"{token} 2000", f"{source_format} %Y").strftime("--%m-%d")
        except ValueError:
            continue
    return None


def _title_windows(title: str) -> list[tuple[int, str | None]]:
    """Where the title states a date or a season, and its stored form.

    None is a period that cannot be stored exactly: a span, a part of a year or of a month,
    or a number before a month that may be its day.
    """
    found: list[tuple[int, int, str | None]] = []
    for match in _TITLE_DATES.finditer(title):
        start, end = match.span()
        window = _stored_window(match[0])
        if match[0][0].isalpha() and match[0][-4:].isdigit() and len(match[0].split()) == 2:
            day_range = _DAY_RANGE_BEFORE_MONTH.search(title, 0, start)
            day = _DAY_BEFORE_MONTH.search(title, 0, start)
            number = _NUMBER_BEFORE.search(title, 0, start)
            if day_range and 1 <= int(day_range[1]) <= 31 and 1 <= int(day_range[2]) <= 31:
                window = None
            elif day:
                start = day.start(1)
                window = _stored_window(title[start:end])
            elif number and 1 <= int(number[1]) <= 31:
                window = None
        if window and window.startswith("--"):
            after_range = _DAY_RANGE_AFTER_MONTH_DAY.match(title, end)
            if after_range and 1 <= int(after_range[1]) <= 31:
                window = None
        if match[0][0].isalpha() and _MONTH_SPAN_BEFORE.search(title, 0, start):
            window = None
        found.append((start, end, window))
    rest = _TITLE_DATES.sub(lambda match: " " * len(match[0]), title)
    for match in _SLASH_SEASON.finditer(rest):
        found.append((*match.span(), _stored_window(match[0])))
    rest = _SLASH_SEASON.sub(lambda match: " " * len(match[0]), rest)
    for match in _BARE_YEAR.finditer(rest):
        if _is_an_amount(match):
            continue
        glued = _DIGITS_AFTER.match(title, match.end()) or _DIGITS_BEFORE.search(
            title, 0, match.start()
        )
        found.append((*match.span(), None if glued else match[0]))
    found.sort()
    stated = []
    for at, (start, end, window) in enumerate(found):
        part = window and (len(window) == 4 or (len(window) == 7 and not _is_season(window)))
        if part and (_PART_BEFORE.search(title, 0, start) or _PART_AFTER.match(title, end)):
            window = None
        before = title[found[at - 1][1] : start] if at else None
        after = title[end : found[at + 1][0]] if at + 1 < len(found) else None
        if any(gap is not None and _SPAN_BETWEEN.fullmatch(gap) for gap in (before, after)):
            window = None
        stated.append((start, window))
    return stated


def _window_days(window: str, near: date) -> tuple[date, date]:
    """The first and last day of a stored window; a day without a year is the one nearest."""
    if window.startswith("--"):
        month, day = int(window[2:4]), int(window[5:])
        years = range(near.year - 4, near.year + 5)  # February 29 needs a leap year
        days = [date(y, month, day) for y in years if day <= calendar.monthrange(y, month)[1]]
        nearest = min(days, key=lambda each: abs(each - near))
        return nearest, nearest
    if len(window) == 10:
        return date.fromisoformat(window), date.fromisoformat(window)
    year = int(window[:4])
    if _is_season(window):
        return date(year, 7, 1), date(year + 1, 6, 30)
    if len(window) == 7:
        month = int(window[5:])
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    return date(year, 1, 1), date(year, 12, 31)


def _normalize_window_date(raw: Any, title: str) -> str | None:
    """Keep only a date or season stated in the title: as stored, or in the title's words."""
    if not isinstance(raw, str) or len(raw) > 40:
        return None
    token = raw.strip()
    stated = {window for _, window in _title_windows(title)}
    if token in stated:
        return token
    meant = _stored_window(token)
    if meant is None or meant in stated:
        return meant
    if not value_appears_in_title(token, title):
        return None
    # A year out of "March 2027" is coarse and true. Out of "2026-27" it is neither.
    cut = any(window and _is_season(window) and token in window for window in stated)
    if cut:
        return None
    if len(meant) == 7 and not _is_season(meant):
        # Never accept a month literal ("March 2032") out of a day range ("1-30 March 2032"),
        # a day ("on 5 March 2032"), a month span ("Feb-March 2032"), or a partial month ("mid-March 2032").
        matches = list(
            re.finditer(
                r"(?<![0-9A-Za-z.])" + re.escape(token) + r"(?![0-9A-Za-z])",
                title,
                re.IGNORECASE,
            )
        )
        if matches and all(
            (
                (dr := _DAY_RANGE_BEFORE_MONTH.search(title, 0, m.start()))
                and 1 <= int(dr[1]) <= 31
                and 1 <= int(dr[2]) <= 31
            )
            or _DAY_BEFORE_MONTH.search(title, 0, m.start())
            or _MONTH_SPAN_BEFORE.search(title, 0, m.start())
            or _PART_BEFORE.search(title, 0, m.start())
            for m in matches
        ):
            return None
    return meant


def _settles_around(window: str, settles_on: date) -> bool:
    """Does the market settle in this window, or soon enough after it?"""
    first, last = _window_days(window, settles_on)
    long = len(window) == 4 or _is_season(window)
    latest = last + (_SETTLES_AFTER_YEAR if long else _SETTLES_AFTER_DAY)
    return first - _SETTLES_BEFORE <= settles_on <= latest


def _window_to_write(answer: Any, title: str, settles_on: date) -> str | None:
    """The title's own date or season, for a writer that knows when the market settles.

    Settling around it is what tells a window from a number that only looks like one: a
    club founded in 1911, or a season a team qualifies for before it starts. When the
    market settles around several, the model's answer says which: the one it names, or the
    one its day falls in. Nothing else the model answers is ever written.
    """
    stated = {window for _, window in _title_windows(title)}
    if not stated or None in stated:
        return None
    fits = sorted(window for window in stated if _settles_around(window, settles_on))
    if len(fits) < 2:
        return fits[0] if fits else None
    named = isinstance(answer, str) and len(answer) <= 40
    meant = _stored_window(answer.strip()) if named else None
    if meant in fits:
        return meant
    if meant is None or len(meant) != 10:
        return None
    day = date.fromisoformat(meant)
    holding = [w for w in fits if _window_days(w, day)[0] <= day <= _window_days(w, day)[1]]
    return holding[0] if len(holding) == 1 else None


def _stated_horizon(title: str, window: str) -> str | None:
    """``annual``, when the title's own words put the market inside a season it names."""
    if not _is_season(window):
        return None
    before = [title[:at] for at, stated in _title_windows(title) if stated == window]
    return "annual" if len(before) == 1 and not _DEADLINE_BEFORE.search(before[0]) else None


def _is_an_amount(match: re.Match) -> bool:
    """Is this bare year a quantity instead, as in "$2050" or "2000 points"?"""
    return bool(
        match.string[:match.start()].rstrip().endswith(_CURRENCY_SIGNS)
        or _AFTER_YEAR_UNIT.match(match.string, match.end())
    )


_DAY_NUM = r"(?:0?[1-9]|[12][0-9]|3[01])"
_DAY_FIRST_TAIL = (
    rf"(?:{_MONTH_NAME})\.?(?:,?\s+(?:19|20|21)[0-9]{{2}}\b)?(?![A-Za-z])"
)
_COUNTED_NOUN_VOCAB = (
    r"(?:games?|matches?|songs?|albums?|movies?|shows?|episodes?|tickets?"
    r"|releases?|launches?|flights?|events?|races?|wins?|points?|goals?|runs?)"
)
_COUNTED_NOUN_AFTER = rf"(?!\s+{_COUNTED_NOUN_VOCAB}\b)"
_COUNTED_NOUN_RE = re.compile(rf"\s+{_COUNTED_NOUN_VOCAB}\b", re.IGNORECASE)
_MONTH_FIRST_DAY_RANGE = re.compile(
    rf"(?:(\bbetween\s+)|\b)(?:{_MONTH_NAME})\.?\s+({_DAY_NUM})(?:st|nd|rd|th)?"
    rf"(\s*[-–—]\s*|\s+(?:to|through|thru|and)\s+)({_DAY_NUM})(?:st|nd|rd|th)?(?![0-9A-Za-z])"
    r"(\s*,?\s*(?:19|20|21)[0-9]{2}\b)?",
    re.IGNORECASE,
)
_AMOUNT_TAIL_PREFIX = re.compile(r"^(?:\+|\.\d|,\d{3}(?!\d)|/|[A-Za-z])")


def _strip_month_first_day_range(match: re.Match) -> str:
    has_between = bool(match.group(1))
    d1, d2 = int(match.group(2)), int(match.group(4))
    connector = match.group(3).strip().lower()
    if d2 <= d1:
        return match.group(0)
    if connector == "and" and not has_between:
        return match.group(0)
    if match.group(5) is not None:
        return (match.group(1) or "") + " "
    tail = match.string[match.end() :]
    if (
        _AMOUNT_TAIL_PREFIX.match(tail)
        or _AFTER_YEAR_UNIT.match(match.string, match.end())
        or _COUNTED_NOUN_RE.match(match.string, match.end())
    ):
        return match.group(0)
    return (match.group(1) or "") + " "


_DAY_FIRST_DATE_ATOM = rf"(?:the\s+)?{_DAY_NUM}(?:st|nd|rd|th)?\s+(?:of\s+)?{_DAY_FIRST_TAIL}"
_DAY_FIRST_LIST_SEP = (
    r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or|to|through|thru|until|till)\s+|\s*[-–—]\s*)"
)
_DAY_FIRST_PAIR_RANGE = re.compile(
    rf"(\b(?:between|from)\s+){_DAY_FIRST_DATE_ATOM}"
    rf"(?:{_DAY_FIRST_LIST_SEP}{_DAY_FIRST_DATE_ATOM}{_COUNTED_NOUN_AFTER})+"
    rf"|(?<![\w.,/–—-]){_DAY_FIRST_DATE_ATOM}"
    rf"\s*(?:[-–—]|\b(?:to|through|thru)\b)\s*{_DAY_FIRST_DATE_ATOM}{_COUNTED_NOUN_AFTER}",
    re.IGNORECASE,
)
_DAY_FIRST_RANGE = re.compile(
    rf"(?<![\w.,/–—-]){_DAY_NUM}(?:st|nd|rd|th)?\s*{_SPAN}\s*"
    rf"{_DAY_NUM}(?:st|nd|rd|th)?\s+(?:of\s+)?{_DAY_FIRST_TAIL}",
    re.IGNORECASE,
)
_DAY_FIRST_CUE = re.compile(
    r"(\b(?:on(?:\s+(?:either|both))?|by|before|until|till|after|since|through|thru|from|to|dated|as\s+of"
    r"|end(?:s|ed|ing)|start(?:s|ed|ing)|begin(?:s|ning)|effective|expires?(?:\s+on)?)"
    rf"\s+){_DAY_FIRST_DATE_ATOM}"
    rf"(?:{_DAY_FIRST_LIST_SEP}{_DAY_FIRST_DATE_ATOM}{_COUNTED_NOUN_AFTER})*",
    re.IGNORECASE,
)
_DAY_FIRST_ORD_OR_OF = re.compile(
    rf"(?<![\w.,/–—-])(?:{_DAY_NUM}(?:st|nd|rd|th)\s+(?:of\s+)?|{_DAY_NUM}\s+of\s+)"
    rf"{_DAY_FIRST_TAIL}",
    re.IGNORECASE,
)
_DAY_FIRST_BOUNDARY = re.compile(
    rf"(^|[\(\[,:;—–]\s*){_DAY_NUM}(?:st|nd|rd|th)?\s+(?:of\s+)?{_DAY_FIRST_TAIL}"
    rf"{_COUNTED_NOUN_AFTER}",
    re.IGNORECASE,
)
_NUMERIC_DATE_EXTRA = re.compile(
    r"(?<![\w/.])(?:"
    r"(?:19|20|21)[0-9]{2}/(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12][0-9]|3[01])"
    r"|(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12][0-9]|3[01])-(?:19|20|21)[0-9]{2}"
    r"|(?:0?[1-9]|1[0-2])/(?:19|20|21)[0-9]{2}"
    r")(?![\w/])"
)
_SPACED_SEASON = re.compile(
    r"(?<![\w/.])((?:19|20|21)[0-9]{2})\s*[-–—/]\s*"
    r"(?:((?:19|20|21)[0-9]{2})|['’‘ʼ]?([0-9]{2}))\b(?!\+)"
)
_POSSESSIVE_OR_THE_BEFORE = re.compile(r"(?:['’]s|\bthe)\s+$", re.IGNORECASE)
_SEASON_UNIT_TAIL = re.compile(
    r"\s+(?:total|totals|average|avg|leader|leaders|race|title|record|pace|"
    r"scoring|stats|standings|season|campaign|playoffs|finals|championship|"
    r"cup|league|series|tour)\b",
    re.IGNORECASE,
)


def _strip_slash_season(match: re.Match) -> str:
    token = match[0]
    if _stored_window(token) is None:
        return token
    if "/" not in token and match.string[match.end() : match.end() + 1] == "+":
        return token
    return " "


def _strip_spaced_season(match: re.Match) -> str:
    start_year = int(match[1])
    if match[2] is not None:
        return " " if int(match[2]) == start_year + 1 else match[0]
    end_short = int(match[3])
    if end_short != (start_year + 1) % 100:
        return match[0]
    if "/" in match[0]:
        return " "
    unit_match = _AFTER_YEAR_UNIT.match(match.string, match.end())
    if unit_match:
        if _POSSESSIVE_OR_THE_BEFORE.search(match.string, 0, match.start()):
            return " "
        if _SEASON_UNIT_TAIL.match(match.string, unit_match.end()):
            return " "
        return match[0]
    return " "


def _title_without_dates(title: str) -> str:
    out = _MONTH_FIRST_DAY_RANGE.sub(_strip_month_first_day_range, title)
    out = _DAY_FIRST_PAIR_RANGE.sub(lambda m: (m.group(1) or "") + " ", out)
    out = _DAY_FIRST_RANGE.sub(" ", out)
    out = _DAY_FIRST_CUE.sub(lambda m: m.group(1) + " ", out)
    out = _DAY_FIRST_ORD_OR_OF.sub(" ", out)
    out = _DAY_FIRST_BOUNDARY.sub(lambda m: m.group(1) + " ", out)
    out = _TITLE_DATES.sub(" ", out)
    out = _SLASH_SEASON.sub(_strip_slash_season, out)
    out = _NUMERIC_DATE_EXTRA.sub(" ", out)
    out = _SPACED_SEASON.sub(_strip_spaced_season, out)
    return _BARE_YEAR.sub(lambda match: match[0] if _is_an_amount(match) else " ", out)


def value_appears_in_title(value: str, title: str) -> bool:
    r"""Is ``value`` present in ``title`` as a standalone literal?

    Boundary-anchored on BOTH sides so a value cannot be satisfied by a
    fragment of a larger number: ``5`` must not match inside ``2025``, and ``2``
    must not match inside ``2.5``. The comma-stripped title is accepted as well,
    so a title's ``7,000`` satisfies a value of ``7000`` (same digits, same
    order — still literal).

    The ``(?<!\d-)`` guard kills the "2026-27" -> 27 rung class by construction:
    the tail of a compact digit-hyphen-digit range (a season, a date, a
    scoreline) is never a standalone value. A spaced range ("August 10 - August
    16") is untouched, and so is a genuinely negative value, which carries its
    own sign into ``value``.
    """
    if not value or not title:
        return False
    numeric = _NUMBER.fullmatch(value)
    left = r"(?<![+\-−])(?<!\d,)" if numeric else ""
    right = r"(?!,\d{3}(?:\D|$))" if numeric else ""
    pattern = re.compile(
        r"(?<![0-9A-Za-z.])(?<!\d[-–—])" + left + re.escape(value)
        + r"(?![0-9A-Za-z])(?!\.\d)" + right,
        re.IGNORECASE,
    )
    if pattern.search(title):
        return True
    grouped_title = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", title)
    return grouped_title != title and bool(pattern.search(grouped_title))


def unit_appears_in_title(unit: str, title: str) -> bool:
    r"""Is ``unit`` present in ``title`` literally?

    Alphanumeric units ("points", "goals") are boundary-matched so ``m`` cannot
    be satisfied by the ``m`` in "Market". The leading boundary also accepts a
    preceding DIGIT, because a magnitude suffix is written flush against its
    number — "13M", "300K", "8.0km" — and rejecting those would throw away the
    exact unit shape the frame most needs to keep verbatim. Symbol units ("%",
    "°F", "$") fall back to a case-insensitive substring, having no word
    boundary to anchor against.
    """
    if not unit or not title:
        return False
    token = unit.strip()
    if not token:
        return False
    if token.isalnum():
        return bool(
            re.search(
                r"(?:\b|(?<=\d))" + re.escape(token) + r"\b", title, re.IGNORECASE
            )
        )
    return token.lower() in title.lower()


def sanitize_cu_frame(
    raw: Any,
    *,
    title: str | None,
    slot_drops: dict[str, str] | None = None,
    settles_on: date | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate the LLM's frame against the title.

    Returns ``(frame, drop_reason)``. Exactly one is non-None: a surviving frame
    carries all frame slots (``measure`` always populated, the rest nullable), and
    a dropped frame carries the reason it was dropped so the writer can count
    invariant violations apart from frames the model simply did not emit. The
    optional slot log records rejected inputs on an otherwise valid frame.

    ``settles_on`` is the venue's settlement date, given by a writer. With it the title
    supplies the window, or there is none: what the model answered is never written in
    its place. Without it a stored window is kept or refused, never changed.
    """
    if raw is None:
        return None, DROP_ABSENT
    if not isinstance(raw, dict):
        return None, DROP_NOT_AN_OBJECT

    measure = normalize_measure(raw.get("measure"))
    if not measure:
        return None, DROP_UNKNOWN_MEASURE if _supplied(raw.get("measure")) else DROP_NO_MEASURE

    title_text = title or ""

    raw_value = raw.get("value")
    value = normalize_value(raw_value)
    if value is None and _supplied(raw_value):
        return None, DROP_VALUE_NOT_NUMERIC
    if value is not None and not value_appears_in_title(value, title_text):
        return None, DROP_VALUE_NOT_IN_TITLE
    if value is not None and not value_appears_in_title(value, _title_without_dates(title_text)):
        return None, DROP_VALUE_IS_DATE

    raw_unit = raw.get("unit")
    unit = raw_unit.strip() if isinstance(raw_unit, str) and _supplied(raw_unit) else None
    if _supplied(raw_unit) and (unit is None or len(unit) > 20):
        return None, DROP_UNIT_NOT_IN_TITLE
    if unit is not None and not unit_appears_in_title(unit, title_text):
        return None, DROP_UNIT_NOT_IN_TITLE

    frame = {
        "measure": measure,
        "comparator": normalize_comparator(raw.get("comparator")),
        "value": value,
        "unit": unit,
        "horizon_kind": normalize_horizon_kind(raw.get("horizon_kind")),
        "window_date": _normalize_window_date(raw.get("window_date"), title_text),
    }
    if settles_on is not None:
        if isinstance(settles_on, datetime):
            settles_on = settles_on.date()
        frame["window_date"] = _window_to_write(raw.get("window_date"), title_text, settles_on)
        if frame["window_date"] and frame["horizon_kind"] is None:
            frame["horizon_kind"] = _stated_horizon(title_text, frame["window_date"])
    if slot_drops is not None:
        for slot in ("comparator", "horizon_kind", "window_date"):
            if frame[slot] is None and _supplied(raw.get(slot)):
                slot_drops[slot] = "invalid_window_date" if slot == "window_date" else "unknown_token"
    return frame, None


def clean_entity_mentions(raw: Any, *, max_items: int = 8) -> list[dict[str, str]]:
    """Normalize the v2 ``entities`` array into ``{name, type}`` dicts.

    Tolerates the bare-string form (v1's shape, and what the model falls back to
    under pressure): such a mention keeps an empty ``type``, which ranks last for
    primary-subject selection but still resolves and can still become the
    subject when it is all we have.
    """
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            name, etype = item, ""
        elif isinstance(item, dict):
            name = item.get("name") if isinstance(item.get("name"), str) else ""
            etype = item.get("type") if isinstance(item.get("type"), str) else ""
        else:
            continue
        name = _WS.sub(" ", (name or "").strip())[:80]
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        etype = (etype or "").strip().lower()
        out.append({"name": name, "type": etype if etype in _ENTITY_TYPE_RANK else ""})
        if len(out) >= max_items:
            break
    return out


def unresolved_ref(name: str) -> str:
    """The explicit marker for a mention the registry could not resolve."""
    return f"{UNRESOLVED_PREFIX}{name}"


def is_resolved_ref(ref: Any) -> bool:
    """True for a grounded ref (``entity:12``, ``team:7``), False for a marker.

    The ref prefix is the authoritative resolution signal — NOT ``entity_id``,
    which is populated only for registry entities and is legitimately None on a
    ``team:`` ref from the team-identity fallback.
    """
    return isinstance(ref, str) and bool(ref) and not ref.startswith(UNRESOLVED_PREFIX)


def ground_subjects(
    mentions: Iterable[dict[str, str]],
    resolved: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], str, int | None, bool]:
    """Attach registry refs to entity mentions and pick the primary subject.

    ``resolved`` maps a mention's name to ``{"ref", "entity_id", "kind",
    "source"}`` as produced by the writer's DB lookup (registry alias first,
    team-identity mapping as fallback). Anything absent from that map is written
    with an explicit ``unresolved:`` ref — never dropped, never silently empty.

    Returns ``(subjects, subject_ref, subject_entity_id, subject_resolved)``.
    The primary subject is the highest-preference RESOLVED mention; resolution
    always outranks the model's own ordering, since a grounded ref is the point
    of C2. With nothing resolved it is the highest-preference mention's
    unresolved marker, and with no mentions at all it is
    :data:`NO_SUBJECT_MARKER`.

    ``subject_resolved`` is carried explicitly so no consumer has to infer
    resolution from a null ``subject_entity_id`` — a ``team:`` ref is grounded
    and still has no entity id.
    """
    subjects: list[dict[str, Any]] = []
    for index, mention in enumerate(mentions):
        name = mention.get("name") or ""
        etype = mention.get("type") or ""
        hit = resolved.get(name)
        rank = (_ENTITY_TYPE_RANK.get(etype, len(ENTITY_TYPES)), index)
        if hit:
            subjects.append({
                "name": name,
                "type": etype,
                "ref": hit["ref"],
                "entity_id": hit.get("entity_id"),
                "entity_kind": hit.get("kind"),
                "match": hit.get("source", "alias"),
                "_rank": rank,
            })
        else:
            subjects.append({
                "name": name,
                "type": etype,
                "ref": unresolved_ref(name),
                "entity_id": None,
                "entity_kind": None,
                "match": "unresolved",
                "_rank": rank,
            })

    if not subjects:
        return [], NO_SUBJECT_MARKER, None, False

    resolved_subjects = [s for s in subjects if is_resolved_ref(s["ref"])]
    primary = min(resolved_subjects or subjects, key=lambda s: s["_rank"])
    subject_ref = primary["ref"]
    subject_entity_id = primary["entity_id"]
    subject_resolved = is_resolved_ref(subject_ref)

    for s in subjects:
        s.pop("_rank", None)
    return subjects, subject_ref, subject_entity_id, subject_resolved
