"""Find the markets about one subject that moved in the same window.

A ripple is two to six different markets about one verified subject that each moved
at least five whole points inside one window (1, 6 or 24 hours). It says what moved and
by how much. It never says why, and never that one move led to another.

Pure: no database, no network, no model call and no clock. ``now`` is an argument.

THE INPUT, one contract
-----------------------
``markets``  rows as ``discover_cu_catalog.read_cu_catalog`` builds them: ``id``,
    ``source``, ``name``, ``status``, ``group_id``, ``mutually_exclusive``,
    ``resolution_date``, ``expiration_time``, ``market_metadata`` and ``outcomes``, each
    outcome with ``id``, ``market_id``, ``team_id``, ``name``, ``current_probability``,
    ``current_yes_bid``, ``current_yes_ask``, ``is_winner`` and ``resolution_source``.
    ``volume_24h`` is optional. ``twin_equivalence_id``, ``entailment_group_id``,
    ``story_cluster_id``, ``story_key`` and ``competition_key`` are read from
    ``market_metadata``, and only when they are there.
``readings`` ``{outcome id: [stored snapshot, ...]}`` in any order. A snapshot has
    ``captured_at``, ``probability``, ``yes_bid``, ``yes_ask`` and ``bookmaker``. A row
    that storage folded from several equal readings also has ``reading_count`` and
    ``valid_until``.
``entities`` ``{entity id: registry row}``, as the same catalog read returns them.

Times are datetimes with a zone. A row that breaks the contract is skipped and counted
in ``RippleResult.refusals``; the rows next to it are not affected.

THE TWO NUMBERS
---------------
The first is the stored reading in force when the window opened, never the first one
inside the window. After a gap in the polls it counts only when the next poll still shows
it: otherwise the change may be older than the window. The second is the newest one, and
it must print the number the market row shows now. Each level must be seen in two polls
some minutes apart, and the move must clear the floor with either poll, so one bad poll
cannot make a move. Highs and lows inside the window are never used.

Only two things prove that a level held: a second stored row at that level, or a row that
storage folded from more than one poll. Silence proves nothing. A fast poll that stores
only changes may also hold a small change back, ``valid_until`` on a single poll only
closes the gap to the next row, and ``last_updated`` is also written by jobs that read no
price. So a market that jumped once in the last hour is often refused in the one-hour
window, and shown in the six-hour one.

ONE CLAIM, ONE MOVER
--------------------
One venue tells the story. Two venues word one claim in ways that no rule can match, and
one venue seldom lists a claim twice in unlike words. So all movers of a ripple are on
one venue, and another venue can only have a twin of one of them or contradict it.

On that venue the rungs of one number, the deadlines of one event, a bank's decision and
the rate it sets, the steps of one knockout up to the title, and the rivals for one prize,
one vote or one place in it count once. How many times a thing happens is a claim beside
it. This is read from the words and from the ids storage keeps. What it costs, and still
misses:

* A subject whose moved markets are spread one per venue is refused.
* A venue that does list one claim twice in unlike words has it counted twice.
* Text in brackets is a venue's label and only its date is read, so one award's
  "(Drama)" and "(Comedy)" count once.
* Who wins a race and by how much count as two, and so do one of several things and
  "this one or that one".
* When all the markets name the same two subjects, nothing says which one the news is
  about: "China invades Taiwan" and "China blockades Taiwan" are refused.
* The winner named in a field is its subject only when the title links a competition or
  an event. Otherwise the title may be about somebody the registry does not know.
* A name that the registry does not know is only a word. Two such subjects with otherwise
  the same title may count once.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache, partial
from itertools import permutations, product
from operator import attrgetter, eq, itemgetter
from typing import Any, Final, NamedTuple

from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    VENUE_SETTLED_KEY,
)
from app.utils.graded_card import rendered_percent
from app.utils.roundup_page_percent import move_on_its_page

# ── policy ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class WindowLimits:
    """How old a number may be at each end of one window, and how long it must hold."""

    hours: int
    #: The longest time before the window opened that its first number was last read. An
    #: older one than ``now_max_age`` needs proof that it still held: see ``_still_held``.
    cutoff_max_age: timedelta
    #: How old a number may be at either end and still be the one in force.
    now_max_age: timedelta
    #: How long each level must have been seen for. One poll lasts no time at all.
    min_hold: timedelta


#: Venues are polled every one to two hours, and some markets every few minutes.
#: * either end: half the one-hour window; one two-hour poll cycle with some lag for six
#:   hours; and the three hours the daily movers already use for a day.
#: * first number, when the next poll still shows it: 6, 24 and 72 hours.
#: * hold: bad venue prices are usually put right within the hour. The longer windows ask
#:   for more of it, and 45 minutes still lets two hourly polls confirm each other.
WINDOW_LIMITS: Final = (
    WindowLimits(1, timedelta(hours=6), timedelta(minutes=30), timedelta(minutes=10)),
    WindowLimits(6, timedelta(hours=24), timedelta(minutes=150), timedelta(minutes=30)),
    WindowLimits(24, timedelta(hours=72), timedelta(hours=3), timedelta(minutes=45)),
)

#: A ripple is a small card: one mover is not a ripple and a seventh row does not fit.
_FEWEST_MOVERS: Final = 2
_MOST_MOVERS: Final = 6


@dataclass(frozen=True, slots=True)
class RipplePolicy:
    """The thresholds. Starting values; none is fitted to how readers behave."""

    #: Whole printed points. Five is the product's line for a large move.
    min_move_points: int = 5
    min_movers: int = _FEWEST_MOVERS
    max_movers: int = _MOST_MOVERS
    #: A wider book has no number worth printing. The same limit as the catalog cards.
    max_spread: float = 0.10
    #: Two readings this close are one level. Under half the floor, so the two levels of
    #: a move can never overlap.
    same_level: float = 0.02
    #: One claim on two venues may differ by this many points before neither is believed.
    twin_gap_points: int = 10
    windows: tuple[WindowLimits, ...] = WINDOW_LIMITS

    def __post_init__(self) -> None:
        if not _FEWEST_MOVERS <= self.min_movers <= self.max_movers <= _MOST_MOVERS:
            raise ValueError("a ripple has two to six movers")
        if self.min_move_points < 1:
            raise ValueError("a move has at least one point")
        if not self.windows:
            raise ValueError("a policy needs at least one window")

    def limits(self, window_hours: int) -> WindowLimits:
        for limits in self.windows:
            if type(window_hours) is int and limits.hours == window_hours:
                return limits
        raise ValueError(f"no such window: {window_hours!r}")


class Refusal(StrEnum):
    """Why something is not in a ripple. Each is counted once per thing refused."""

    # markets
    MALFORMED = "malformed"
    DUPLICATE_ID = "duplicate_id"
    UNSUPPORTED_SOURCE = "unsupported_source"
    NOT_OPEN = "not_open"
    GAME_LINKED = "game_linked"
    VENUE_SETTLED = "venue_settled"
    BOOK_REFUSED = "book_refused"
    EXPIRED = "expired"
    NO_ANCHOR = "no_anchor"
    # answers
    GRADED = "graded"
    NO_SIDE = "no_side"
    NO_READINGS = "no_readings"
    BASIS_CHANGED = "basis_changed"
    NO_CUTOFF_READING = "no_cutoff_reading"
    STALE_CUTOFF_READING = "stale_cutoff_reading"
    STALE_NOW_READING = "stale_now_reading"
    CONFLICTING_READINGS = "conflicting_readings"
    BAD_PRICE = "bad_price"
    NO_BOOK = "no_book"
    PRICE_OUTSIDE_BOOK = "price_outside_book"
    WIDE_BOOK = "wide_book"
    DECIDED = "decided"
    NOT_THE_SHOWN_NUMBER = "not_the_shown_number"
    REPEATED_ANSWER = "repeated_answer"
    UNCONFIRMED_NOW = "unconfirmed_now"
    UNCONFIRMED_CUTOFF = "unconfirmed_cutoff"
    # single readings
    UNDATED_READING = "undated_reading"
    # claims and subjects
    TWINS_DISAGREE = "twins_disagree"
    ONE_MOVER = "one_mover"
    ONE_CLAIM = "one_claim"
    ONE_PER_VENUE = "one_per_venue"
    UNVERIFIED_SENTENCE = "unverified_sentence"
    BROKEN_SUBJECT = "broken_subject"


# ── what comes out ─────────────────────────────────────────────────────────


def _plain(value: Any) -> Any:
    """A result as JSON types: fields by name, lists for tuples, text for times."""
    if isinstance(value, _Result):
        return value.to_dict()
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value.isoformat() if isinstance(value, datetime) else value


class _Result:
    __slots__ = ()

    def to_dict(self) -> dict[str, Any]:
        return {field.name: _plain(getattr(self, field.name)) for field in fields(self)}


@dataclass(frozen=True, slots=True)
class RippleAnchor(_Result):
    """The one verified subject the markets share."""

    id: str
    #: ``None`` when nothing verified names it, as for a story.
    name: str | None
    #: ``entity``, ``story`` or ``competition``.
    kind: str
    #: How the sentence says it, for example "markets about the Boston Celtics".
    phrase: str


@dataclass(frozen=True, slots=True)
class RippleMover(_Result):
    market_id: int
    outcome_id: int
    label: str
    cutoff_pct: int
    now_pct: int
    cutoff_reading_at: datetime
    now_reading_at: datetime
    #: When it last crossed half of the change.
    half_move_at: datetime
    #: Markets taken as the same claim: twins, rungs, deadlines, mirror claims, rivals.
    absorbed_market_ids: tuple[int, ...] = ()

    @property
    def delta_pts(self) -> int:
        """The difference of the two printed numbers, so the three always agree."""
        return self.now_pct - self.cutoff_pct

    def to_dict(self) -> dict[str, Any]:
        return {**_Result.to_dict(self), "delta_pts": self.delta_pts}


@dataclass(frozen=True, slots=True)
class CoherenceParts(_Result):
    """Three numbers from 0 to 1, to four places. None says the moves agree in
    direction: a claim and its rival often move opposite ways on the same news."""

    #: 1 when every market was half way at the same moment, 0 a whole window apart.
    synchrony: float
    #: The mean size of the moves over the largest. 1 when all are the same size.
    evenness: float
    #: How many different markets moved, out of six.
    breadth: float

    def score(self) -> float:
        """Half timing and a quarter each for the others: timing is what makes moves
        a ripple, while size and number only say how much of one it is."""
        mixed = 0.5 * self.synchrony + 0.25 * self.evenness + 0.25 * self.breadth
        return round(mixed, 4)


@dataclass(frozen=True, slots=True)
class MarketRipple(_Result):
    #: The same for one subject and one set of told claims, whatever the window, the
    #: prices or the market that stands for a claim. Another claim makes another id.
    ripple_id: str
    anchor_entity: RippleAnchor
    window: str
    cutoff_at: datetime
    as_of: datetime
    lead_mover: RippleMover
    companion_movers: tuple[RippleMover, ...]
    #: Movers beyond the six shown.
    more_markets: int
    #: ``up``, ``down`` or ``mixed``: only the signs of the printed changes.
    directions: str
    coherence_score: float
    coherence_parts: CoherenceParts
    summary: str

    @property
    def movers(self) -> tuple[RippleMover, ...]:
        return (self.lead_mover, *self.companion_movers)


@dataclass(frozen=True, slots=True)
class RippleResult(_Result):
    ripples: tuple[MarketRipple, ...]
    #: ``{reason: count}`` in name order.
    refusals: Mapping[str, int]


# ── reading values out of rows ─────────────────────────────────────────────

#: Noise of float arithmetic, far below one stored price step.
_FLOAT_NOISE: Final = 1e-9
#: How far a stored number and the middle of its book may drift apart during a move.
_SAME_BASIS: Final = 0.01
#: What reading a row of an unforeseen shape can raise.
_BROKEN_ROW: Final = (
    TypeError,
    ValueError,
    ArithmeticError,
    LookupError,
    AttributeError,
)


class _Refused(Exception):
    def __init__(self, reason: Refusal) -> None:
        super().__init__(reason.value)
        self.reason = reason


class _RaceRefused(_Refused):
    """The shares of a whole one-winner field cannot be trusted, not just one answer."""


def _is_id(value: Any) -> bool:
    return type(value) is int and value > 0


def _number(value: Any) -> float | None:
    """A finite number, or ``None``. Text and booleans are not numbers."""
    if type(value) not in (int, float, Decimal):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):  # a huge integer, or a signalling NaN
        return None
    return number if math.isfinite(number) else None


def _utc(value: Any) -> datetime | None:
    """A moment with a zone, in UTC. A time without a zone could be any hour."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return None
    try:
        return value if value.tzinfo is UTC else value.astimezone(UTC)
    except OverflowError:
        return None


def _metadata(market: Mapping[str, Any]) -> Mapping[str, Any]:
    return market.get("market_metadata") or {}


def _clean(text: Any, limit: int) -> str:
    """One safe line: no control or direction characters, no double quotes, and cut
    between words when it is too long. Titles are written by other people."""
    if not isinstance(text, str):
        return ""
    line = " ".join(text[: limit * 20].split())
    if not line.isprintable():
        line = "".join(c for c in line if unicodedata.category(c)[0] != "C")
    line = " ".join(line.translate(_QUOTES).split())
    if len(line) <= limit:
        return line
    cut = line[: limit - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut) + "…"


_QUOTES: Final = {ord(c): "'" for c in '"“”„‟«»＂'}

# ── which markets may be read at all ───────────────────────────────────────

#: Each of these prices a claim on its own scale. A sportsbook's stored number still has
#: its margin in it, so it is not a probability to print.
_SOURCES: Final = ("kalshi", "polymarket")


def _market_fault(market: Any, now: datetime) -> Refusal | None:
    if not (
        isinstance(market, Mapping)
        and _is_id(market.get("id"))
        and _clean(market.get("name"), _TITLE_LENGTH)
        and isinstance(market.get("outcomes"), (list, tuple))
        and market["outcomes"]
        and isinstance(_metadata(market), Mapping)
    ):
        return Refusal.MALFORMED
    if market.get("source") not in _SOURCES:
        return Refusal.UNSUPPORTED_SOURCE
    if market.get("status") != "open" or market.get("settled_at") is not None:
        return Refusal.NOT_OPEN
    if market.get("event_id") is not None:
        # The catalog leaves these out: a finished game can stay open here for hours.
        return Refusal.GAME_LINKED
    if _metadata(market).get(VENUE_SETTLED_KEY) is not None:
        return Refusal.VENUE_SETTLED
    if _metadata(market).get(BOOK_REFUSED_KEY) is not None:
        return Refusal.BOOK_REFUSED
    ends = [_utc(market.get("resolution_date"))]
    if market.get("expiration_time") is not None:
        ends.append(_utc(market["expiration_time"]))
    if any(end is None or end <= now for end in ends):
        return Refusal.EXPIRED
    answers = market["outcomes"]
    # One grade decides a field with one winner, and both sides of a yes or no. Only on a
    # longer board of separate claims are the other answers still open.
    decided_together = market.get("mutually_exclusive") is not False or len(answers) < 3
    if decided_together and any(
        _is_graded(answer) for answer in answers if isinstance(answer, Mapping)
    ):
        return Refusal.GRADED
    return None


def _is_graded(answer: Mapping[str, Any]) -> bool:
    """``False`` is what the winner column holds before anyone has graded it."""
    return (
        answer.get("is_winner") not in (None, False)
        or answer.get("resolution_source") is not None
    )


class _Repeated(NamedTuple):
    markets: set[int]
    answers: set[int]


def _repeated_ids(markets: Sequence[Any]) -> _Repeated:
    """Market and answer ids used twice. Neither row can be trusted to own the id."""
    market_ids: Counter[int] = Counter()
    answer_ids: Counter[int] = Counter()
    for market in markets:
        if not isinstance(market, Mapping) or not _is_id(market.get("id")):
            continue
        market_ids[market["id"]] += 1
        answers = market.get("outcomes")
        if isinstance(answers, (list, tuple)):
            answer_ids.update(
                a["id"]
                for a in answers
                if isinstance(a, Mapping) and _is_id(a.get("id"))
            )
    return _Repeated(
        {i for i, count in market_ids.items() if count > 1},
        {i for i, count in answer_ids.items() if count > 1},
    )


# ── one answer's readings ──────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Reading:
    #: Its place among the stored rows of this answer.
    index: int
    at: datetime
    #: The last time this same number was read. Equal to ``at`` for a single poll.
    seen_until: datetime
    #: NaN when it cannot be read. Such a row says nothing about the level.
    probability: float
    #: The middle of its own book.
    middle: float
    percent: int
    #: Why this reading cannot be an end of a move, if it cannot.
    fault: Refusal | None


#: One answer's stored rows with their times, oldest first.
_Rows = Sequence[tuple[datetime, Mapping[str, Any]]]


@dataclass(frozen=True, slots=True)
class _Stored:
    """What the venue itself stored for one answer, up to now."""

    rows: _Rows
    #: Whether another bookmaker had readings of it.
    others: bool
    #: Rows without a usable time.
    undated: int


@dataclass(frozen=True, slots=True)
class _Run:
    """The arguments of one call, checked."""

    readings: Mapping[int, Any]
    entities: Mapping[int, Any]
    now: datetime
    cutoff: datetime
    limits: WindowLimits
    policy: RipplePolicy
    refusals: Counter[str]
    #: The readings of the market in hand, by answer id. Every window shares them.
    stored: dict[int, _Stored]


_Price = tuple[float | None, float | None, float | None]


def _price(row: Mapping[str, Any], prefix: str = "") -> _Price:
    """The probability, bid and ask of a stored row or, with a prefix, a market row."""
    return (
        _number(row.get(f"{prefix}probability")),
        _number(row.get(f"{prefix}yes_bid")),
        _number(row.get(f"{prefix}yes_ask")),
    )


def _price_fault(price: _Price, policy: RipplePolicy) -> Refusal | None:
    """Why this is not the price of an open, traded answer, if it is not."""
    p, low, high = price
    if p is None or not 0 < p < 1:
        return Refusal.BAD_PRICE
    # Nobody bidding, or nobody offering, leaves a ceiling or a floor and not a price.
    if low is None or high is None or low <= 0 or high <= 0 or high >= 1:
        return Refusal.NO_BOOK
    if not low - _FLOAT_NOISE <= p <= high + _FLOAT_NOISE:
        return Refusal.PRICE_OUTSIDE_BOOK
    if high - low > policy.max_spread + _FLOAT_NOISE:
        return Refusal.WIDE_BOOK
    if not 1 < (rendered_percent(p) or 0) < 99:
        return Refusal.DECIDED
    return None


def _in_order(raw: Any, source: str, now: datetime) -> _Stored:
    """The venue's own rows by time. Rows from the future are ignored.

    A row without a number is a missed poll. It is left out, and never read as zero.
    """
    rows: list[tuple[datetime, Mapping[str, Any]]] = []
    others, undated = False, 0
    for row in raw if isinstance(raw, (list, tuple)) else ():
        if not isinstance(row, Mapping):
            continue
        at = _utc(row.get("captured_at"))
        if at is None:
            undated += 1
        elif at > now or row.get("probability") is None:
            continue
        elif row.get("bookmaker") == source:
            rows.append((at, row))
        else:
            others = True
    rows.sort(key=itemgetter(0))
    return _Stored(rows, others, undated)


def _stored(outcome_id: int, source: str, run: _Run) -> _Stored:
    if outcome_id not in run.stored:
        raw = run.readings.get(outcome_id)
        run.stored[outcome_id] = _in_order(raw, source, run.now)
    return run.stored[outcome_id]


def _last_by(rows: _Rows, moment: datetime) -> int:
    """Index of the last row at or before ``moment``, or -1."""
    return bisect_right(rows, moment, key=itemgetter(0)) - 1


def _seen_until(at: datetime, row: Mapping[str, Any], now: datetime) -> datetime:
    """Storage folds equal polls into one row with a count. It also writes an end time
    on single polls, only to close the gap to the next row, and that proves nothing."""
    count, until = row.get("reading_count"), _utc(row.get("valid_until"))
    if type(count) is int and count > 1 and until is not None:
        return max(at, min(until, now))
    return at


def _read(rows: _Rows, index: int, run: _Run) -> _Reading:
    """One row as a reading. Rows with the same time must all say the same number."""
    at, row = rows[index]
    same = [row]
    for step in (-1, 1):
        other = index + step
        while 0 <= other < len(rows) and rows[other][0] == at:
            same.append(rows[other][1])
            other += step
    price = _price(row)
    fault = _price_fault(price, run.policy)
    if any(_price(r) != price for r in same[1:]):
        fault = Refusal.CONFLICTING_READINGS
    return _Reading(
        index=index,
        at=at,
        seen_until=max(_seen_until(at, r, run.now) for r in same),
        probability=math.nan if price[0] is None else price[0],
        middle=((price[1] or 0.0) + (price[2] or 0.0)) / 2,
        percent=rendered_percent(price[0]) or 0,
        fault=fault,
    )


def _still_held(rows: _Rows, first: _Reading, run: _Run) -> bool:
    """Whether the last number before the window was still in force when it opened.

    After a gap in the polls the change may have come before the window. It did not when
    the first poll inside the window still shows the old number.
    """
    age, after = run.cutoff - first.seen_until, first.index + 1
    if age > run.limits.cutoff_max_age:
        return False
    if age <= run.limits.now_max_age or after == len(rows):
        return True
    then = _read(rows, after, run)
    apart = then.probability - first.probability, then.middle - first.middle
    return (
        then.fault is None
        and max(map(abs, apart)) <= _SAME_BASIS + _FLOAT_NOISE
        and abs(then.percent - first.percent) < run.policy.min_move_points
    )


def _ends(stored: _Stored, run: _Run) -> tuple[_Reading, _Reading]:
    """The readings in force when the window opened and now, or a refusal."""
    rows, others = stored.rows, stored.others
    if not rows:
        raise _Refused(Refusal.BASIS_CHANGED if others else Refusal.NO_READINGS)
    newest = _read(rows, len(rows) - 1, run)
    if run.now - newest.seen_until > run.limits.now_max_age:
        raise _Refused(Refusal.STALE_NOW_READING)
    index = _last_by(rows, run.cutoff)
    if index < 0:
        raise _Refused(Refusal.BASIS_CHANGED if others else Refusal.NO_CUTOFF_READING)
    first = _read(rows, index, run)
    if not _still_held(rows, first, run):
        raise _Refused(Refusal.STALE_CUTOFF_READING)
    for reading in (newest, first):
        if reading.fault is not None:
            raise _Refused(reading.fault)
    return first, newest


def _is_held(rows: _Rows, end: _Reading, other_percent: int, run: _Run) -> bool:
    """Whether the level at one end was seen long enough to be more than one bad poll.

    A neighbour confirms the level only when it could be an end itself and would clear the
    floor against the other end. So the move stands with either poll, not just with one.
    A neighbour at another level ends the search also when its book is no good: the
    number did not hold there, and the good polls beyond it prove nothing.
    """
    rising = end.percent > other_percent
    since, until = end.at, end.seen_until
    for step in (-1, 1):
        index = end.index + step
        while 0 <= index < len(rows) and until - since < run.limits.min_hold:
            reading = _read(rows, index, run)
            apart = abs(reading.probability - end.probability)
            if apart > run.policy.same_level + _FLOAT_NOISE:
                break
            if reading.fault is None:
                change = reading.percent - other_percent
                if abs(change) < run.policy.min_move_points or (change > 0) != rising:
                    break
                since = min(since, reading.at)
                until = max(until, reading.seen_until)
            index += step
    return until - since >= run.limits.min_hold


def _half_move_at(
    rows: _Rows, first: _Reading, newest: _Reading, run: _Run
) -> datetime:
    """When the market last crossed the middle of its change."""
    middle = (first.probability + newest.probability) / 2
    rising = newest.probability > first.probability
    crossed = newest.at
    for index in range(newest.index - 1, first.index, -1):
        reading = _read(rows, index, run)
        if reading.fault is not None:
            continue
        over = reading.probability - middle
        if over < 0 if rising else over > 0:
            break
        crossed = reading.at
    return crossed


def _last_read_by(reading: _Reading, moment: datetime) -> datetime:
    """The latest poll of this number at or before ``moment`` that storage can date."""
    return reading.seen_until if reading.seen_until <= moment else reading.at


# ── the number the market's own page prints ────────────────────────────────


def _page_answer(answer: Any, price: Mapping[str, Any], prefix: str = "") -> Any:
    if not isinstance(answer, Mapping):
        return answer
    return {
        "id": answer.get("id"),
        "name": answer.get("name"),
        "probability": price.get(f"{prefix}probability"),
        "current_yes_bid": price.get(f"{prefix}yes_bid"),
        "current_yes_ask": price.get(f"{prefix}yes_ask"),
    }


def _opening_row(
    answer: Any, market: Mapping[str, Any], run: _Run, held: bool = True
) -> Mapping[str, Any]:
    """An answer's last stored row before the window. Empty when it is not known, or when
    it must have ``held`` until then and did not."""
    if not isinstance(answer, Mapping) or not _is_id(answer.get("id")):
        return {}
    rows = _stored(answer["id"], market["source"], run).rows
    index = _last_by(rows, run.cutoff)
    if index < 0:
        return {}
    reading = _read(rows, index, run)
    too_old = run.cutoff - reading.seen_until > run.limits.cutoff_max_age
    if too_old or reading.fault is Refusal.CONFLICTING_READINGS:
        return {}
    return rows[index][1] if not held or _still_held(rows, reading, run) else {}


def _printed_numbers(
    market: Mapping[str, Any], answer: Mapping[str, Any], first: _Reading, run: _Run
) -> tuple[int, int]:
    """Both numbers as the market's page prints them.

    The answers of a one-winner field share 100 there, so 55 in a list of 131 prints as
    42. Both ends go through the page's own rule. The share must move as much as the
    answer's own price does, on its own scale or on the page's. Anything else is another
    answer's news, or a bad number in the list, and then no share of it can be trusted.
    """
    shown = float(answer["current_probability"])
    plain = (first.percent, rendered_percent(shown) or 0)
    answers = market["outcomes"]
    if market.get("mutually_exclusive") is not True:
        return plain
    names = [a.get("name") for a in answers if isinstance(a, Mapping)]
    if len(set(names)) < len(names):
        # An old copy of an answer takes a share too, and no name says which is which.
        raise _RaceRefused(Refusal.REPEATED_ANSWER)
    page = {
        "source": market["source"],
        "status": market["status"],
        "name": market["name"],
        "mutually_exclusive": True,
        "outcomes": [
            _page_answer(a, a if isinstance(a, Mapping) else {}, "current_")
            for a in answers
        ],
    }
    move = move_on_its_page(
        first.probability,
        shown,
        page,
        partial(eq, answer["name"]),
        answers_then=[_page_answer(a, _opening_row(a, market, run)) for a in answers],
    )
    if move is None:
        raise _RaceRefused(Refusal.NOT_THE_SHOWN_NUMBER)
    own, shown_move = plain[1] - plain[0], move.now - move.then
    least, most = sorted((own, own * move.now / plain[1]))
    gap = 100 * run.policy.same_level
    if (
        abs(shown_move) >= run.policy.min_move_points
        and not least - gap <= shown_move <= most + gap
    ):
        raise _RaceRefused(Refusal.NOT_THE_SHOWN_NUMBER)
    if not (1 < move.then < 99 and 1 < move.now < 99):
        raise _Refused(Refusal.DECIDED)
    return move.then, move.now


# ── subjects ───────────────────────────────────────────────────────────────

_ENTITY, _STORY, _COMPETITION = "entity", "story", "competition"
#: Most specific first.
_KINDS: Final = (_ENTITY, _STORY, _COMPETITION)
_UNRESOLVED: Final = "unresolved:"
_NAME_LENGTH: Final = 80

#: Club names in these leagues are said with "the".
_LEAGUES_WITH_THE: Final = frozenset(
    {"americanfootball_nfl", "baseball_mlb", "icehockey_nhl"}
    | {"basketball_nba", "basketball_wnba"}
)
#: Kinds whose names never take one: "Union Pacific" is a company and no union.
_KINDS_WITHOUT_THE: Final = frozenset({"team", "person", "company", "work"})
#: Places and institutions that do.
_NAMES_WITH_THE: Final = re.compile(
    r"united (?:states|kingdom|nations|arab emirates)\b.*"
    r"|(?:netherlands|philippines|bahamas|maldives|gambia|vatican|kremlin|pentagon)"
    r"|(?:us|uk|eu|un|uae|fed|fbi|cia|irs|sec|imf|ecb|who|fda|cdc|wto)"
    r"|(?:bank of (?:england|japan|canada)|house of \w+|department of .+)"
    r"|.+ (?:republic|islands|emirates|party|reserve|court|union|house|senate"
    r"|congress|parliament|commission|committee|council|ministry|department|agency"
    r"|administration|army|navy|central bank)"
    r"|(?:senate|congress|house|world bank|treasury)",
    re.IGNORECASE,
)
#: Venues and bookmakers, also as the start of a longer name, and the words a sentence of
#: ours never uses. A name that holds one is not printed in it.
_NOT_OUR_WORDS: Final = re.compile(
    r"\b(?:(?:kalshi|polymarket|predictit|manifold|draftkings|fanduel"
    r"|prizepicks|bovada|caesars|pointsbet|unibet|ladbrokes|william hill|paddy power"
    r"|bet(?:mgm|rivers|fair|way|online|\d)|1xbet)"
    r"|(?:bookmakers?|sportsbooks?|odds|bets?|betting|bettors?|wagers?|parlays?"
    r"|favou?rites?|questions?)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _Subject:
    """What one market is about, as far as its links prove it."""

    #: Registry rows its title names: the subjects, and the contests.
    named: tuple[Mapping[str, Any], ...]
    competitions: tuple[Mapping[str, Any], ...]
    #: Every subject that it is offered to.
    anchors: tuple[RippleAnchor, ...]
    #: Kind and id of all that its title names, also of an id that has no row.
    about: frozenset[tuple[str, int]]
    #: Linked options, kept only when the title names a competition and nothing else.
    options: tuple[int, ...]


def _entity(eid: int, entities: Mapping[int, Any]) -> Mapping[str, Any] | None:
    """A registry row that is what its key says and has a real name."""
    row = entities.get(eid)
    if not isinstance(row, Mapping) or row.get("id") != eid or row.get("ambiguous"):
        return None
    name, kind = _clean(row.get("canonical_name"), _NAME_LENGTH), row.get("kind")
    if not name or name.casefold().startswith(_UNRESOLVED):
        return None
    return row if isinstance(kind, str) and kind else None


def _is_contest(row: Mapping[str, Any]) -> bool:
    """A league, a cup, or one event that many take part in."""
    return row["kind"] in ("competition", "event_concept")


def _entity_anchor(row: Mapping[str, Any]) -> RippleAnchor:
    name = _clean(row["canonical_name"], _NAME_LENGTH)
    printable = not _NOT_OUR_WORDS.search(name)
    if _is_contest(row):
        phrase = f"{name} markets" if printable else "markets in one competition"
        return RippleAnchor(str(row["id"]), name, _COMPETITION, phrase)
    club = row["kind"] == "team" and row.get("sport_key") in _LEAGUES_WITH_THE
    place = row["kind"] not in _KINDS_WITHOUT_THE and _NAMES_WITH_THE.fullmatch(name)
    bare = name.casefold().startswith("the ") or not (club or place)
    phrase = f"markets about {'' if bare else 'the '}{name}"
    phrase = phrase if printable else "markets about one subject"
    return RippleAnchor(str(row["id"]), name, _ENTITY, phrase)


def _explicit_id(market: Mapping[str, Any], key: str) -> str | None:
    value = _metadata(market).get(key)
    if _is_id(value):
        return str(value)
    if not isinstance(value, str) or value.strip().casefold().startswith(_UNRESOLVED):
        return None
    # Half of a broken character cannot be stored, hashed or sent to a page.
    text = value.strip()
    return text if text and text.isprintable() else None


def _linked_ids(links: Any, slot: str) -> tuple[int, ...]:
    ids = links.get(slot) if isinstance(links, Mapping) else None
    if not isinstance(ids, (list, tuple)) or not all(_is_id(i) for i in ids):
        return ()
    return tuple(sorted(set(ids)))


def _only_says_when(row: Mapping[str, Any] | None, title: str) -> bool:
    """Whether a title names somebody only in "during her term"."""
    if row is None:
        return False
    plain, name = _small_letters(title), _small_letters(row["canonical_name"])
    words = set(_WORD.findall(name))
    rest = re.sub(_TERM_DATES, " ", plain)
    return words.isdisjoint(_WORD.findall(rest)) and not words.isdisjoint(
        _WORD.findall(plain)
    )


def _subject(market: Mapping[str, Any], entities: Mapping[int, Any]) -> _Subject:
    links = _metadata(market).get(ENTITY_LINKS_METADATA_KEY)
    title = {i: _entity(i, entities) for i in _linked_ids(links, "title")}
    title = {
        i: row for i, row in title.items() if not _only_says_when(row, market["name"])
    }
    rows = [row for row in title.values() if row is not None]
    contests = {row["id"]: row for row in rows if _is_contest(row)}
    named = tuple(row for row in rows if not _is_contest(row))
    # An id without a row may be another subject, so it counts as one.
    only_contests = len(title) == len(contests) > 0
    return _Subject(
        named=named,
        competitions=tuple(contests.values()),
        anchors=(
            *(_entity_anchor(r) for r in named if not _profile_disagrees(market, r)),
            *map(_entity_anchor, contests.values()),
            *_stored_anchors(market, bool(contests)),
        ),
        about=frozenset((_COMPETITION if i in contests else _ENTITY, i) for i in title),
        options=_linked_ids(links, "options") if only_contests else (),
    )


def _profile_disagrees(market: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    """Whether the market's own profile resolved its subject to somebody else."""
    profile = _metadata(market).get(DISCOVER_LLM_METADATA_KEY)
    other = profile.get("subject_entity_id") if isinstance(profile, Mapping) else None
    return other is not None and other != row["id"]


def _stored_anchors(market: Mapping[str, Any], linked: bool) -> list[RippleAnchor]:
    """The story, and the competition when no linked one says which it is."""
    found = [
        RippleAnchor(f"{kind}:{value}", None, _STORY, "markets on one story")
        for key, kind in (("story_cluster_id", "cluster"), ("story_key", "key"))
        if (value := _explicit_id(market, key))
    ][:1]
    key = _explicit_id(market, "competition_key")
    if key and not linked:
        phrase = "markets in one competition"
        found.append(RippleAnchor(f"key:{key}", None, _COMPETITION, phrase))
    return found


def _proved_option(
    answer: Mapping[str, Any], subject: _Subject, entities: Mapping[int, Any]
) -> Mapping[str, Any] | None:
    """The linked entity this answer is, when a name or a team id proves it.

    The options link is a set and not a list of places, so it never says which answer is
    which. A team id that points at another entity than the name does proves nothing.
    """
    options = [row for i in subject.options if (row := _entity(i, entities))]
    name, team_id = answer["name"], answer.get("team_id")
    by_name = [row for row in options if row["canonical_name"] == name]
    if team_id is None:
        return by_name[0] if len(by_name) == 1 else None
    by_team = [
        row
        for row in options
        if row["kind"] == "team" and row.get("source_team_id") == team_id
    ]
    if len(by_team) != 1 or (by_name and by_team[0] not in by_name):
        return None
    return by_team[0]


# ── claims: what makes two markets one and the same ────────────────────────

_TITLE_LENGTH: Final = 100
_ANSWER_LENGTH: Final = 55
#: Longer titles than any venue stores are compared by their start only.
_COMPARED_LENGTH: Final = 600
#: Words remembered between answers and windows. A full catalog has about 4,000 titles.
_REMEMBERED: Final = 8192

#: Different ways to write one thing, as "what is written > what is compared". The
#: longest match is used first, so a party's full name is in it too: without that line the
#: "republican" in it would be written out once more.
_SAME_PHRASE: Final = {
    written.strip(): f" {compared.strip()} "
    for line in """
    pro basketball > nba; pro football > nfl; pro baseball > mlb; pro hockey > nhl
    ny > new york; la > los angeles; american league > al; national league > nl
    world series > mlb title; stanley cup > nhl title; super bowl > nfl title
    english premier league > epl; premier league > epl; champions league > ucl
    la liga > laliga; serie a > seriea; ligue 1 > ligueun; middle east > mideast
    cfb > college; ncaaf > college; ncaa football > college; formula 1 > f1
    national championship > title; national champion > title
    final four > round; elite eight > round; sweet sixteen > round; sweet 16 > round
    step down > leave; steps down > leave; stepping down > leave
    no change > hold; unchanged > hold; up or down >; go public > ipo; goes public > ipo
    all nba > allnba; all star > allstar; all pro > allpro; most valuable player > mvp
    finals mvp > finalsmvp; super bowl mvp > finalsmvp; world series mvp > finalsmvp
    championship mvp > finalsmvp
    cease fire > ceasefire; shut down > shutdown; lower than > below
    all time high > #high; record high > #high
    first game > opener; opening game > opener; prime minister > premier; pm > premier
    potus > president; us > united states; usa > united states
    president of the united states > president; president of the us > president
    house of representatives > house
    american > united states; uk > united kingdom; britain > united kingdom
    eu > european union; gop > republican party; republicans > republican party
    republican > republican party; republican party > republican party
    democratic party > democratic party; dems > democratic party
    democrats > democratic party; democrat > democratic party
    democratic > democratic party; fed > federal reserve; fomc > federal reserve
    scotus > supreme court; okc > oklahoma city thunder
    btc > bitcoin; eth > ethereum; ether > ethereum; sol > solana; doge > dogecoin
    spx > s p 500; sp500 > s p 500; nvda > nvidia; tsla > tesla; aapl > apple
    msft > microsoft; amzn > amazon; russian > russia; ukrainian > ukraine
    israeli > israel; iranian > iran; chinese > china; french > france
    german > germany; brazilian > brazil; argentine > argentina; sixers > 76ers
    niners > 49ers; ath > #high; senate control > win senate; house control > win house
    titled > called; crude > oil; wti > oil
    s&p 500 index > s p 500; s&p 500 > s p 500; s&p > s p 500
    women pro basketball > wnba; next team > nextteam; best new > bestnew
    all of >; part of >; de facto >; people > person
    """.replace("\n", ";").split(";")
    if line.strip()
    for written, compared in [line.split(">")]
}
_THOUSANDS: Final = {"k": 3, "thousand": 3, "m": 6, "mn": 6, "million": 6} | {
    "b": 9, "bn": 9, "billion": 9, "tn": 12, "trillion": 12
}  # fmt: skip
_MONTH_NAMES: Final = (
    *("january", "february", "march", "april", "may", "june"),
    *("july", "august", "september", "october", "november", "december"),
)
_MONTHS: Final = {name[:3]: n for n, name in enumerate(_MONTH_NAMES, start=1)}


def _amount(match: re.Match[str]) -> str:
    """$100k, $100,000 and 100 thousand are one number, marked so that a level of 2,000
    is never read as a year."""
    dollars, whole, part, scale = match.groups()
    if not (dollars or "," in whole or part or scale):
        return match[0]
    number = Decimal(whole.replace(",", "") + (part or ""))
    number = number.scaleb(_THOUSANDS.get(scale or "", 0))
    return f" #{number.normalize():f} "


def _month(match: re.Match[str]) -> str:
    """A deadline in March is written "<3", and something that happens in it "@3"."""
    name = match[2]
    return f" {'<' if match[1] else '@'}{_MONTHS.get(name[:3], name)} "


_ANY_MONTH: Final = "|".join((*_MONTH_NAMES, "q[1-4]"))
#: A short name of a month needs its number: "Dec 31", but "Jan Blachowicz".
_A_MONTH: Final = rf"(?:{_ANY_MONTH}|(?:{'|'.join((*_MONTHS, 'sept'))})(?=\.? \d))\b"
_BY: Final = r"(?:\b(by|before|until|through|prior to) )?(?:the )?(?:end of )?"
#: The only thing that a bracket in a title may add to its claim: a date or a season.
_DATED: Final = re.compile(
    rf"(?:\b(?:by|before|until|through) )?\b{_A_MONTH}\.?(?: \d\d?\b)?(?:,? 20\d\d\b)?"
    r"|\b20\d\d(?:[-–/]\d\d)?\b"
)
#: The term of an office, and the end of it: "the end of her second term".
_TERM: Final = (
    r"(?:(?:the|end|of|president) )*(?:(?!third)\w+ ){0,3}(?:term|presidency)\b"
)
#: A term of office is a deadline that names no date. Who holds it is no subject.
_TERM_DATES: Final = (
    rf"\b(?:in|during|before|by|until|through) {_TERM}(?: (?:ends?|expires)\b)?"
    r"|\b(?:during|until|through) (?:\w+ ){0,3}administration\b"
    r"|\bwhile (?:\w+ ){0,3}in office\b|\bbefore (?:\w+ ){1,2}leaves? office\b"
)
_LAST: Final = (
    r"(?:(?:nba )?finals(?! of| at)|stanley cup finals?|super bowl|world series)"
)
#: The name of a post, up to what follows it.
_POST: Final = r" as .*?(?= (?:by|before|in|on|after|during)\b|[?<@]|$)"
_LEAVE: Final = (
    r"\b(?:leaves?|exits?|(?:out|removed) (?:of|from)) (?:\w+ role in )?(?:the )?"
)
#: What a board asks for. "What gas price" is a figure, and that is a part of the claim.
_ASKED_FOR: Final = (
    r"\b(?:which|what) (?!(?:\w+ ){0,3}(?:prices?|rates?)\b)"
    r"(?:(?!will\b|has\b|have\b|wins?\b)\w+ ){1,4}(?=(?:will|has|have|wins?)\b)"
)
#: The league of a "which NBA team" tells two claims apart.
_A_LEAGUE: Final = re.compile(
    r"\b(?:w?nba|nfl|mlb|nhl|college|(?:women )?pro \w+|\w+ league)\b"
)
_MAKERS: Final = (
    r"\b(?:google (?=gemini\b)|openai (?=(?:chat)?gpt)|anthropic (?=claude\b)"
    r"|xai (?=grok\b)|meta (?=llama\b)|apple (?=iphones?\b))"
)
_HOUSE: Final = r"(?:the )?(?:(?:us|united states) )?house(?: of representatives)?"
_CABINET: Final = r"(?:trump )?(?:cabinet|administration|white house|office)\b"
_BEST: Final = r"(?:next|(?=(?:best|largest|biggest|richest|highest|number 1)\b))"
_CHAMBER: Final = r"(?=(?:senate|house|congress)\b)"
_SCALES: Final = "|".join(_THOUSANDS)
#: Applied in this order to a title in small letters without accents.
_RULES: Final = (
    # Text in brackets is a label of the venue: "(GC)", "[Higher]". One may hold another.
    *[(r"[(\[][^()\[\]]*[)\]]", lambda m: f" {' '.join(_DATED.findall(m[0]))} ")] * 2,
    (_TERM_DATES, " "),
    # "Which countries will she visit: Italy" asks what "Will she visit Italy" does.
    (_ASKED_FOR, lambda m: f" {' '.join(_A_LEAGUE.findall(m[0]))} "),
    # The name of a maker before its own thing, and the House, which alone impeaches.
    (_MAKERS, ""),
    (rf"\b{_HOUSE} (?:votes? to )?(?=impeach)|(?<=impeached) by {_HOUSE}\b", ""),
    (r"\b(?:ayatollah|crown prince) (?=\w)", ""),
    # By how much a race is won is one number, and winning it is another thing.
    (r"\b(?:margins? of victory|(?:winning|victory) margins?)\b", "racemargin"),
    # Rivals win the votes and the seats: "Nevada: Ada vote percent".
    (r"^([^:]+): (.+?) (vote|seat) (?:percent|share)\w*", r"\2 win \1 \3share"),
    (
        r"^([^:]+): (.+?) (?:%|percent) of (?:the )?vote\b",
        r"\2 win \1 voteshare",
    ),
    (r"^([^:]+): (.+?) (?:number|#) of seats\b", r"\2 win \1 seatshare"),
    (
        r"^how many (\w+) seats will (?:the )?(\w+) (?:hold|win)\b",
        r"\2 win \1 seatshare",
    ),
    (r"^(\w+) (\w+) seat count\b", r"\1 win \2 seatshare"),
    # Who comes second is settled by the same count as who wins.
    (r"\b(?:1st|first|2nd|second|3rd|third|\d+th) place\b", "winner"),
    # A bank moves its rate by quarters of a point.
    (r"\bthree[- ]quarter[- ]point\b", "75 bps"),
    (r"\bhalf[- ]point\b", "50 bps"),
    (r"\bquarter[- ]point\b", "25 bps"),
    (r"\bor larger\b", "or more"),
    # The number of an article is its name. Growth is always that of the real GDP.
    (r"\barticle (?=\d)", "article"),
    (r"\breal (?=gdp\b)", ""),
    # These two signs mark the months below.
    (r"[@<>]", lambda m: {"<": " below ", ">": " above "}.get(m[0], " ")),
    (r"\b[a-z]\.(?:[a-z]\.)+", lambda m: m[0].replace(".", "")),
    (r"\bno\. ?(?=\d)", "number "),
    # A time of day, and the second year of a season.
    (r"\b\d{1,2}(?::\d\d)? ?[ap]m\b(?: e[sd]?t\b)?", " "),
    (r"\b(20)\d\d[-–/](\d\d)\b(?![-–/])", r"\1\2"),
    # The number of a seat in the House is a part of its name.
    (r"\b([a-z]{2})-(\d\d?)\b", r"\1\2"),
    (r"(?<=\d)\+", " or more"),
    # The number of games won in a season is not the prize.
    (r"\b(?:win total|(?:total|regular season) wins)\b", "wintotal"),
    (r"\bwins?(?= [a-z ]{0,15}\d{1,3}(?:\.5)?(?: [a-z]+){0,4} games\b)", "wintotal"),
    (r"\b(\d{1,3}(?:\.5)?(?: or more)?(?: [a-z]{3})?) wins\b", r"\1 wintotal"),
    (r"\bwin (?:the )?most (?:[a-z]+ ){0,2}games\b|\bmost wins\b", "best record"),
    # How many is one word, and so are prizes and figures made of plain words.
    (r"\b(?:how many|(?:total )?number of)\b|# of\b", "howmany"),
    (r"\b(\d+) or more of\b", r"howmany \1 or more"),
    (r"\b(\w+) counts?\b", r"howmany \1"),
    (r"\b(?:end|rest|start) of the (?:year|month|season)\b", "year"),
    (r"\b(\w+)[- ]of[- ]the[- ](year|month|season)\b", r"\1ofthe\2"),
    (
        r"\b([ymq])(?:ear|onth|uarter)?(?:[- ]o(?:ver|n)[- ]|/)\1(?:ear|onth|uarter)?\b",
        r"\1o\1",
    ),
    # A bond is known by its years, and a ticker repeats the name before it.
    (r"\b(\d\d?)[ -]?y(?:ea)?r\b", r"\1y"),
    (r"\b(gold|silver) (?:gc|si|xa[ug](?:usd)?)\b", r"\1"),
    (r"\b(oil|gas|s&p 500|nasdaq 100) (?:cl|ng|spy|ndx|qqq)\b", r"\1"),
    # The rate at the end of a year is the one its last meeting set.
    (r"\bat (?:the )?end of (?:q4 )?(?=20\d\d\b)", "in december "),
    (
        r"\b(?:\d(?:st|nd|rd|th)|second|third|divisional|wild card) round\b",
        "round",
    ),
    (rf"(\$ ?)?\b(\d{{1,3}}(?:,\d{{3}})+|\d+)(\.\d+)?(?: ?({_SCALES})\b)?", _amount),
    (r"(?<=\d)(?=(?:bps?|pct)\b)", " "),
    (r"[-–—]", " "),
    (r"\bbefore (20\d\d)\b", lambda m: f"before december {int(m[1]) - 1}"),
    # A month is known by its name alone: "Mars" and "Maye" are none.
    (rf"{_BY}\b({_A_MONTH})", _month),
    (r"\bsuper bowl (?:[clvix]+|\d+)\b", "super bowl"),
    # Winning the conference is how a team gets to the last series of its league.
    (r"\bclinch an? (?:playoff )?(?:spot|berth)(?: in)?\b", "reach playoff"),
    (r"\b(?:make|play in|advance to|qualify for)\b", "reach"),
    (rf"\breach (?:the )?(?:20\d\d )?{_LAST}\b", "win the conference lastseries"),
    # Who leaves a post or the cabinet is out. "Fires a cabinet member" is not that.
    (
        r"\b(?:out|departures?|resigns?|fired|removed|ousted|steps? down|leaves?)"
        + _POST,
        "leave",
    ),
    (_LEAVE + _CABINET, "leave"),
    # Only one can be named for a post, be the next of a line, or the largest.
    (r"\bnominates? (.+?) (?:as|for|to be) ", r"\1 win "),
    (rf"\b(?:be|become|have|named)(?: the)? {_BEST}", "win "),
    # Nobody else's president, senate or election is meant.
    (r"\b(?:us|united states) (?=presiden|senate|house\b|congress|election)", ""),
    (rf"\b(?:control|hold|keep|retain|flip|take)(?: of)?(?: the)? {_CHAMBER}", "win "),
    (
        rf"\b(?:{'|'.join(sorted(_SAME_PHRASE, key=len, reverse=True))})\b",
        lambda m: _SAME_PHRASE[m[0]],
    ),
)
_REWRITES: Final = tuple(
    (re.compile(written), compared) for written, compared in _RULES
)
_WORD: Final = re.compile(r"[@<]\w+|#\w+(?:\.\d+)?|\d+(?:\.\d+)?(?!\w)|[^\W_]+")


def _root(word: str) -> str:
    """One form for "fire", "fires", "fired" and "firing"."""
    if len(word) > 3 and word[-1] == "s" and word[-2] not in "sui":
        word = word[:-1]
    for ending in ("ing", "ed"):
        if word.endswith(ending) and len(word) > len(ending) + 2:
            word = word[: -len(ending)]
            if word[-1] == word[-2] and word[-1] not in "ls":
                word = word[:-1]
            break
    return word[:-1] if len(word) > 3 and word[-1] == "e" else word


#: Words that say one thing about a market, by their root. The first stands for all.
_SAME_WORD: Final = {_root(word): _root(group.split()[0]) for group in """
    title championship champion pennant; cut lower decrease reduce reduction slash
    leave out resign resignation fire oust depart departure exit quit sack remove removal
    leave retire retirement; raise hike increase; strike attack bomb; release launch
    buy bought acquire acquisition purchase; sell sold sale; ceasefire truce; hold held
    marry married wed wedding marriage; playoff postseason; president presidency presidential
    mayor mayoral; governor gubernatorial; nominee nomination primary; election elect
    east eastern; west western; qualify qualifier qualified; invade invasion; sue sued
    withdraw withdrawal; speak talk; recognize recognition; normalize normalization; cpi inflation
    convict conviction; impeach impeachment; indict indictment; relegate relegation
    approve approval; confirm confirmation; merge merger; annex annexation
    largest biggest; lead leader; eliminate abolish; die died dead death; pregnant pregnancy; hold maintain; yoy annual; mom monthly
    """.replace("\n", ";").split(";") if group.strip() for word in group.split()}


def _roots(text: str) -> frozenset[str]:
    return frozenset(_SAME_WORD.get(r, r) for r in map(_root, text.split()))


#: The other words that only say when.
_DAYS: Final = _roots(
    "monday tuesday wednesday thursday friday saturday sunday today tonight tomorrow"
    " spring summer autumn winter"
)
_UP_WORDS: Final = _roots("above over more least exceed higher greater")
_DOWN_WORDS: Final = _roots("below under less fewer most")
_NEGATIONS: Final = _roots(
    "not no never without cannot wont doesnt dont isnt didnt fail miss lose"
)
#: Words that change how a claim is said and not what it says.
_FILLER: Final = _roots(
    "a after again against an and another any ap are as at award be become before best by do does"
    " during ever fifa first for from has have head his her holder how if in into is it its many"
    " market much new next number of on or party regular s single so st t team than"
    " that the their there this through to uefa until up v vs x what when where which who"
    " will with year month week day season game pro professional basketball football"
    " baseball hockey soccer tennis league mens percent pct point basis bp bps dollar"
    " interest rate price time reach decision meeting lastseries"
)
#: Said of a level only: "trade above 100", "hit 120" and "fall to 90" are its number.
_LEVEL_WORDS: Final = _roots(
    "hit touch close trade settle finish end stay go goes get rise climb surge jump fall"
    " drop dip crash sink range top total cross high low max maximum min minimum"
)
_WIN_WORDS: Final = _roots("win winner won victory clinch")
_BE_WORDS: Final = _roots("be become")
_TITLE, _NOMINEE = _roots("title"), _roots("nominee")
_ELECTION, _PRESIDENT = _roots("election midterm"), _roots("president")
#: A title with these words and one without them say one thing. So they are left out, as
#: long as another word is left. The last group goes first.
_LIGHT_WORDS: Final = (
    _roots("division"),
    _TITLE,
    _ELECTION,
    _roots("seat"),
    _roots(
        "agree agreement announce announcement appear call complete confirm deal declare"
        " end enter entire entirely finalize formal formally fully happen hold"
        " mandatory occur official officially partially publicly race release sign trophy"
    ),
)
#: Things that more than one can win, so two winners are two claims.
_MANY_WIN: Final = _roots(
    "match opener series division conference medal gold silver bronze seat set vote"
    " state prize contract"
)
_ADVANCE: Final = _roots("advance qualify")
_REACH_WORDS: Final = _ADVANCE | _roots("reach miss")
_STAGES = _roots(
    "final semifinal quarterfinal semis quarter round knockout runoff stage"
)
_TOURNAMENTS: Final = _roots("title cup tournament ucl euro playoff")
_LEAGUES = _roots("nba nfl mlb nhl wnba epl laliga bundesliga seriea ligueun college")
_SIDES: Final = _roots("east west afc nfc al nl")
_CONFERENCE, _PLAYOFF = _roots("conference"), _roots("playoff")
_FINAL, _WIN_TOTAL = _roots("final"), _roots("wintotal")
#: What a step of a knockout adds to the name of the knockout.
_STEPS: Final = _STAGES | _TITLE | _PLAYOFF | _CONFERENCE | _roots("tournament")
#: Reaching the last series is a step to the title. Winning the East is told beside it.
_LAST_SERIES: Final = _roots("lastseries")
_COUNT, _SHARES = _roots("howmany"), _roots("voteshare seatshare")
_MARGIN: Final = _roots("racemargin")
#: Figures that come out every month or quarter, so each month has one of its own.
_FIGURES = _roots("cpi pce ppi gdp job jobless payroll unemployment retail earning")
#: A central bank decides once at each meeting, and only one of these things.
_BANKS: Final = _roots("bank federal ecb boj boe rba")
_RATE_STEPS: Final = _roots("cut raise hold")
_MEETINGS: Final = _RATE_STEPS | _roots("decision meeting fund rate")
_TWIN_KEY: Final = "twin_equivalence_id"
_Date = tuple[int | None, int | None, int | str | None]
#: A title as roots, with each name in it as a tuple of its own.
_Parts = tuple[str | tuple[str, ...], ...]


def _small_letters(text: str) -> str:
    """Small letters without accents and without the "'s" of an owner."""
    plain = unicodedata.normalize("NFKD", text[:_COMPARED_LENGTH].casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"['’](?:s\b)?", "", plain)


@lru_cache(maxsize=_REMEMBERED)
def _tokens(text: str) -> tuple[str, ...]:
    plain = _small_letters(text)
    for pattern, compared in _REWRITES:
        plain = pattern.sub(compared, plain)
    return tuple(
        _SAME_WORD.get(root, root) for root in map(_root, _WORD.findall(plain))
    )


@dataclass(frozen=True, slots=True)
class _Saying:
    """What one answer claims, read from its words and never from its links.

    Links come and go from market to market, so two markets with one title would
    otherwise be two claims.
    """

    #: Equal for twins, rungs, deadlines and mirror claims: all its words, names too,
    #: whether it reaches a stage or wins, and the meeting or figure of one month.
    text: Hashable
    #: The same without the month and the competition. A title without them, alone in
    #: ``asks``, may be any title that has them.
    gives: tuple[Hashable, ...]
    asks: tuple[Hashable, ...]
    #: True when it says the opposite: "does not win", "below 100".
    negated: bool
    #: What only one can win. Empty when that is not known.
    race: frozenset[str]
    amounts: tuple[str, ...]
    date: _Date


def _when(words: Sequence[str]) -> tuple[_Date, str, tuple[str, ...]]:
    """The date in a title, the month or quarter it happens in, and the numbers that are
    no part of a date. A year alone means its end."""
    year: int | None = None
    month: int | None = None
    day: int | str | None = None
    period = ""
    amounts = []
    for i, word in enumerate(words):
        if word[0] in "@<":
            month = int(word[1:]) if word[1:].isdigit() else None
            period = word[1:] if word[0] == "@" else ""
        elif word in _DAYS:
            day = word
        elif word[0] == "#":
            amounts.append(word[1:])
        elif word.replace(".", "").isdigit():
            around = words[max(0, i - 1) : i + 2]
            if len(word) == 4 and word[:2] in ("19", "20"):
                year = int(word)
            elif len(word) < 3 and any(w[0] in "@<" for w in around):
                day = int(word)
            else:
                amounts.append(word)
    if month is None and year is not None:
        month = 12
    return (year, month, day), period, tuple(sorted(amounts))


def _said(words: Sequence[str], reaching: bool, level: bool) -> frozenset[str]:
    """The words that carry the claim."""
    said = {
        w
        for w in words
        if not w.isdigit()
        and w[0] not in "@<#"
        and w not in _SAID_ELSEWHERE
        and not (level and w in _LEVEL_WORDS)
    }
    # A count is never the thing that is counted, and a league stays beside its prize.
    beside = said & (_LEAGUES | _COUNT)
    said -= beside
    if reaching:
        # Each step of one knockout is a rung: the last four, the final.
        said -= _STAGES | _TITLE | _REACH_WORDS | _SIDES
        return frozenset(said | beside)
    if said & _FINAL or (beside & _LEAGUES and not said and not level):
        said = said - _FINAL | _TITLE
    if level and not said and not _WIN_WORDS.isdisjoint(words):
        said |= _WIN_TOTAL
    if len(said & _SIDES) == 1 and (said - _TITLE).issubset(_SIDES):
        # "Win the AFC", "win the East". The AFC West is a division.
        said |= _CONFERENCE
    if said & _NOMINEE:
        said -= _PRESIDENT
    strong = said.difference(*_LIGHT_WORDS)
    groups = (strong, *(said & light for light in _LIGHT_WORDS))
    return frozenset(beside.union(next(filter(None, groups), ())))


_SAID_ELSEWHERE: Final = (
    _DAYS | _UP_WORDS | _DOWN_WORDS | _NEGATIONS | _FILLER | _WIN_WORDS
)


def _names_in(parts: Iterable[str | tuple[str, ...]]) -> frozenset[tuple[str, ...]]:
    return frozenset(name for name in parts if isinstance(name, tuple))


def _race(title: _Parts, answer: _Parts, league: frozenset[str]) -> frozenset[str]:
    """What is won, when only one of those named can win it.

    The answer of a field is the one who wins. In a sentence it is whoever comes before
    the verb. The names that come later stay: "win the Arizona seat". So does a number
    in the name of a prize: "win the Daytona 500". Many can "win 2 titles".
    """
    after = title
    if not answer or _SHARES.intersection(title):
        verbs = [i for i, w in enumerate(title) if w in _WIN_WORDS | _BE_WORDS]
        after = title[verbs[0] + 1 :] if verbs else ()
    words = [w for w in after if isinstance(w, str)]
    won = _said(words, False, False)
    names = frozenset().union(*_names_in(p for p in after if p not in answer))
    if not won and not names:
        won = _said([w for w in title if isinstance(w, str)], False, False)
    prize = won - _LEAGUES
    if _when(words[:1])[2] or (prize and prize.issubset(_MANY_WIN)):
        return frozenset()
    if won:
        won |= league.union(() if won & _SHARES else _when(words)[2])
    return won | names


def _saying(
    title: _Parts,
    answer: _Parts,
    field: bool,
    league: frozenset[str],
    contests: frozenset[str],
) -> _Saying:
    """``field`` says that one answer of the market wins. ``league`` is what its words
    and links say."""
    # One more "by" keeps "in January? 25 bps" from being the 25th of January.
    parts = (*title, "by", *answer)
    words = [w for w in parts if isinstance(w, str)]
    present = frozenset(words)
    names = frozenset().union(*_names_in(parts))
    date, period, amounts = _when(words)
    # "Below 100" is the mirror of "above 100", so it is compared as its opposite.
    down = bool(amounts) and bool(present & _DOWN_WORDS)
    up = bool(amounts) and bool(present & _UP_WORDS)
    reaching = bool(
        present & _ADVANCE
        or (present & _REACH_WORDS and present & (_STAGES | _TOURNAMENTS))
    )
    said = _said(words, reaching, bool(amounts))
    wins = (
        field
        or present & (_WIN_WORDS | _TITLE)
        or (present & _BE_WORDS and present & _NOMINEE)
    )
    kind = "reach" if reaching else "win" if wins else "other"
    if said & _CONFERENCE:
        # A team plays in one conference, so its side adds nothing to its name.
        said -= _SIDES | _PLAYOFF
    everything = said | names
    counted = bool(said & _COUNT)
    decided = everything & _BANKS and (present | names) & _MEETINGS
    if not (decided or present & _FIGURES or (period[:1] == "q" and amounts)):
        period = ""
    loose, nameless = (everything - contests, reaching), (names, kind)
    gives: list[Hashable] = [loose, nameless]
    asks: list[Hashable] = []
    race: frozenset[str] = frozenset()
    if decided and period:
        # A decision, the rate after it and the rate in its month are one meeting.
        meeting = everything - _MEETINGS | {period}
        race = meeting | {str(date[0])}
        gives.append(meeting)
        if date[0] is None:
            asks.append(meeting)
    elif _MARGIN.intersection(title):
        # One number of one race, whichever rival or party an answer names.
        of = [w for w in title if isinstance(w, str)]
        race = _said(of, False, False).union(*_names_in(title))
    elif kind == "win" and (present & _SHARES or not (up or down)):
        race = _race(title, answer, league)
    vague = everything.isdisjoint(contests)
    if counted:
        # "How many launches: 160" is a rung of "launches above 200".
        asks.append(("level", everything - _COUNT, period))
    elif amounts and not decided:
        gives.append(("level", everything, period))
    if not period and vague:
        asks.append(loose)
        if said.issubset(_ELECTION) and not amounts and kind != "other":
            # "Will Brazil win?" and "win the election" do not say what.
            asks.append(nameless)
    # Each step of one knockout is one claim with the next, and with the title. Two that
    # are won, the East and the title, are told side by side.
    knockout = everything - _STEPS
    bare = knockout - contests
    if kind != "other":
        gives += ("title", knockout), ("title", "any", bare)
    if reaching or present & _LAST_SERIES:
        asks += ("title", knockout), ("title", bare)
        asks += [("title", "any", bare)] * vague
    return _Saying(
        text=(everything, reaching, period),
        gives=tuple(gives),
        asks=tuple(asks),
        negated=(sum(w in _NEGATIONS for w in words) + down) % 2 == 1,
        race=race,
        amounts=(*amounts, "+") if up or down else amounts,
        date=date,
    )


class _Names:
    """Finds the names of the registry in a title, in full or by their last word."""

    def __init__(self, entities: Mapping[int, Any]) -> None:
        self._full: set[tuple[str, ...]] = set()
        #: By the last word. Empty for a word that ends two names.
        self._last: dict[str, tuple[str, ...]] = {}
        contests: set[str] = set()
        for eid in entities:
            row = _entity(eid, entities)
            name = _tokens(row["canonical_name"]) if row else ()
            if not row or not name:
                continue
            if _is_contest(row):
                contests.update(name)
            elif not (len(name) == 1 and name[0] in _ORDINARY):
                self._full.add(name)
                word = name[-1]
                if row["kind"] in ("team", "person") and not (
                    word.isdigit() or word in _ORDINARY
                ):
                    same = self._last.setdefault(word, name) == name
                    self._last[word] = name if same else ()
        #: Words of a league or an award show. Many titles leave them out.
        self.contests = _LEAGUES | contests.difference(_ORDINARY, *self._full)
        self._longest = max(map(len, self._full), default=0)

    def parts(self, text: str, linked: Iterable[tuple[str, ...]] = ()) -> _Parts:
        """The text with each name in full. A linked name is known by any word of it,
        and by a short form if it is the only one and not in the text."""
        words, linked = _tokens(text), list(linked)
        known = {
            word: name
            for name in linked
            for word in name
            if not word.isdigit() and word not in _ORDINARY
        }
        # What a rule left out of the words is still in the title.
        written = map(_root, _WORD.findall(_small_letters(text)))
        if len(linked) == 1 and known.keys().isdisjoint({*words, *written}):
            known = {word: linked[0] for word in words if _short_for(word, linked[0])}
        found: list[str | tuple[str, ...]] = []
        place = 0
        while place < len(words):
            for length in range(self._longest, 0, -1):
                name = words[place : place + length]
                if name in self._full:
                    found.append(name)
                    place += len(name)
                    break
            else:
                word = words[place]
                short = known.get(word) or self._last.get(word)
                if short and found and _short_for(found[-1], short):
                    found.pop()
                found.append(short or word)
                place += 1
        # "President Poole" is Poole.
        pairs = zip(found, [*found[1:], ""])
        return tuple(w for w, n in pairs if w not in _PRESIDENT or isinstance(n, str))


def _short_for(word: str | tuple[str, ...], name: tuple[str, ...]) -> bool:
    """Whether a word has the letters of a name in their order: "PSG", "Cavs", or the
    "Man" in "Man City"."""
    letters = iter("".join(name))
    return (
        isinstance(word, str)
        and len(word) > 2
        and word not in _ORDINARY
        and word[0] in {part[0] for part in name}
        and all(letter in letters for letter in word)
    )


#: Words of the tables above. Alone, they never stand for a name.
_ORDINARY: Final = _SAID_ELSEWHERE.union(_SAME_WORD.values(), *_LIGHT_WORDS).union(
    *(_LEVEL_WORDS, _REACH_WORDS, _STAGES, _TOURNAMENTS, _MANY_WIN),
    *(_PLAYOFF, _CONFERENCE, _SIDES, _LEAGUES, _FIGURES, _MEETINGS),
)


class _Groups:
    """Joins things that share a key. The groups do not depend on the order."""

    def __init__(self) -> None:
        self._above: dict[Hashable, Hashable] = {}

    def top(self, item: Hashable) -> Hashable:
        above = self._above.setdefault(item, item)
        while above != self._above[above]:
            self._above[item] = self._above[above]
            item, above = above, self._above[above]
        return above

    def join(self, one: Hashable, two: Hashable) -> None:
        self._above[self.top(one)] = self.top(two)


@dataclass(frozen=True, slots=True)
class _Claim:
    #: The lowest answer id among all markets with this claim. The same whatever the
    #: prices are and whichever of those markets can be read today.
    key: int
    saying: _Saying
    #: Answers that storage says are one claim. They must agree.
    twin: Hashable


class _Claims:
    """Stage 0: every answer's claim, settled once over all rows, moved or not.

    So two markets that are one claim through a third stay one when the third is still.
    """

    def __init__(
        self, markets: Iterable[Any], repeated: _Repeated, entities: Mapping[int, Any]
    ) -> None:
        self._entities = entities
        self._names = _Names(entities)
        self._groups = _Groups()
        self._found: dict[int, _Claim] = {}
        for market in markets:
            # A row that cannot be read has no claim. It is counted when it is measured.
            with suppress(*_BROKEN_ROW):
                self._add(market, repeated)
        self._keys: dict[Hashable, int] = {}
        for oid in self._found:
            top = self._groups.top(oid)
            self._keys[top] = min(oid, self._keys.get(top, oid))

    def __getitem__(self, outcome_id: int) -> _Claim:
        key = self._keys[self._groups.top(outcome_id)]
        return replace(self._found[outcome_id], key=key)

    def _add(self, market: Mapping[str, Any], repeated: _Repeated) -> None:
        if market["id"] in repeated.markets:
            return
        subject = _subject(market, self._entities)
        linked = [_tokens(row["canonical_name"]) for row in subject.named]
        title = self._names.parts(market["name"], linked)
        league = _leagues_of((*subject.named, *subject.competitions)).union(
            _LEAGUES.intersection(title)
        )
        joins, twin_id = _stored_joins(market), _explicit_id(market, _TWIN_KEY)
        for answer in market["outcomes"]:
            if (
                not isinstance(answer, Mapping)
                or not _is_id(answer.get("id"))
                or answer["id"] in repeated.answers
                or not _clean(answer.get("name"), _ANSWER_LENGTH)
            ):
                continue
            option = _proved_option(answer, subject, self._entities)
            known = [_tokens(option["canonical_name"])] if option else linked
            name = self._names.parts(answer["name"], known)
            if name == ("yes",):
                name = ()
            field = bool(name) and market.get("mutually_exclusive") is True
            saying = _saying(title, name, field, league, self._names.contests)
            oid, alone = answer["id"], len(market["outcomes"]) == 1
            for join in (("text", saying.text), *joins):
                self._groups.join(oid, join)
            if saying.race:
                self._groups.join(oid, ("race", saying.race))
            self._found[oid] = _Claim(
                key=oid,
                saying=saying,
                twin=None if twin_id is None else (twin_id, () if alone else name),
            )


def _stored_joins(market: Mapping[str, Any]) -> list[Hashable]:
    """The ids that storage gives to markets that belong together."""
    joins: list[Hashable] = []
    if market.get("mutually_exclusive") is not False:
        joins.append(("market", market["id"]))
    for name in (_TWIN_KEY, "entailment_group_id"):
        value = _explicit_id(market, name)
        if value is not None:
            joins.append((name, value))
    group = market.get("group_id")
    if isinstance(group, str) and group.strip():
        joins.append(("group", market["source"], group))
    return joins


def _leagues_of(rows: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    """Two leagues each have a title and an East. The links say which."""
    said = " ".join(f"{row['canonical_name']} {row.get('sport_key')}" for row in rows)
    return _LEAGUES.intersection(_tokens(said.replace("_", " ")))


# ── one answer, measured ───────────────────────────────────────────────────


class _Level(NamedTuple):
    """What an answer is compared by with another that says the same."""

    text: Hashable
    date: _Date
    #: The plain readings of the claim's "yes".
    then: int
    now: int
    #: When the newest of them was last polled, and the day the market ends.
    polled: datetime
    ends: datetime
    #: When it was half way. ``None`` when it did not move.
    half_move: datetime | None


@dataclass(frozen=True, slots=True)
class _Leg:
    """An answer with a believable number at both ends, whether or not it moved."""

    market_id: int
    outcome_id: int
    source: str
    anchors: tuple[RippleAnchor, ...]
    about: frozenset[tuple[str, int]]
    claim: _Claim
    level: _Level
    #: Most traded first, then the tightest book, then the lowest ids.
    order: tuple[float, float, int, int]
    #: ``None`` when it moved less than the floor.
    mover: RippleMover | None


_PLAIN_WORD: Final = re.compile(r"\w+")


def _label(market: Mapping[str, Any], answer: Mapping[str, Any]) -> str:
    title = _clean(market["name"], _TITLE_LENGTH)
    name = _clean(answer["name"], _ANSWER_LENGTH)
    # A title that ends with its only answer has said it already.
    said, only = (_PLAIN_WORD.findall(text.casefold()) for text in (title, name))
    repeated = len(market["outcomes"]) == 1 and only and said[-len(only) :] == only
    if name.casefold() == "yes" or repeated:
        return title
    return f"{title} {name}" if title[-1] in "?!." else f"{title}: {name}"


def _order(market: Mapping[str, Any], answer: Mapping[str, Any]) -> tuple:
    volume = _number(market.get("volume_24h")) or 0.0
    spread = float(answer["current_yes_ask"]) - float(answer["current_yes_bid"])
    return (-max(0.0, volume), round(spread, 6), market["id"], answer["id"])


def _checked_answer(
    answer: Any, market: Mapping[str, Any], repeated: set[int], run: _Run
) -> Mapping[str, Any]:
    """An answer whose own row is open, priced and the "yes" of its claim."""
    if not (
        isinstance(answer, Mapping)
        and _is_id(answer.get("id"))
        and answer.get("market_id") == market["id"]
        and _clean(answer.get("name"), _ANSWER_LENGTH)
    ):
        raise _Refused(Refusal.MALFORMED)
    if answer["id"] in repeated:
        raise _Refused(Refusal.DUPLICATE_ID)
    if _is_graded(answer):
        raise _Refused(Refusal.GRADED)
    if answer["name"].strip().casefold() == "no":
        # The title states the "yes". A bare "no" is its mirror and would read wrong.
        raise _Refused(Refusal.NO_SIDE)
    fault = _price_fault(_price(answer, "current_"), run.policy)
    if fault is not None:
        raise _Refused(fault)
    return answer


def _mover(
    market: Mapping[str, Any],
    answer: Mapping[str, Any],
    rows: _Rows,
    first: _Reading,
    newest: _Reading,
    run: _Run,
) -> RippleMover | None:
    """The move, once both levels are confirmed. ``None`` when it is too small."""
    floor = run.policy.min_move_points
    if abs(newest.percent - first.percent) < floor:
        return None
    if not _is_held(rows, newest, first.percent, run):
        raise _Refused(Refusal.UNCONFIRMED_NOW)
    if not _is_held(rows, first, newest.percent, run):
        raise _Refused(Refusal.UNCONFIRMED_CUTOFF)
    by_number = newest.probability - first.probability
    if abs(by_number - (newest.middle - first.middle)) > _SAME_BASIS + _FLOAT_NOISE:
        raise _Refused(Refusal.BASIS_CHANGED)
    cutoff_pct, now_pct = _printed_numbers(market, answer, first, run)
    if abs(now_pct - cutoff_pct) < floor:
        return None
    return RippleMover(
        market_id=market["id"],
        outcome_id=answer["id"],
        label=_label(market, answer),
        cutoff_pct=cutoff_pct,
        now_pct=now_pct,
        cutoff_reading_at=_last_read_by(first, run.cutoff),
        now_reading_at=_last_read_by(newest, run.now),
        half_move_at=_half_move_at(rows, first, newest, run),
    )


def _measure(
    market: Mapping[str, Any],
    answer: Mapping[str, Any],
    subject: _Subject,
    claims: _Claims,
    run: _Run,
) -> _Leg:
    stored = _stored(answer["id"], market["source"], run)
    if stored.undated:
        run.refusals[Refusal.UNDATED_READING.value] += stored.undated
    first, newest = _ends(stored, run)
    shown = rendered_percent(answer["current_probability"]) or 0
    if abs(newest.percent - shown) > 100 * run.policy.same_level:
        raise _RaceRefused(Refusal.NOT_THE_SHOWN_NUMBER)
    if newest.percent != shown:
        raise _Refused(Refusal.NOT_THE_SHOWN_NUMBER)
    ends = (_utc(market.get(k)) for k in ("resolution_date", "expiration_time"))
    claim = claims[answer["id"]]
    mover = _mover(market, answer, stored.rows, first, newest, run)
    level = _Level(
        claim.saying.text,
        claim.saying.date,
        *(
            100 - reading.percent if claim.saying.negated else reading.percent
            for reading in (first, newest)
        ),
        polled=newest.seen_until,
        ends=min(end for end in ends if end is not None),
        half_move=mover.half_move_at if mover else None,
    )
    option = _proved_option(answer, subject, run.entities) if subject.options else None
    proved = (option,) if option else ()
    return _Leg(
        market_id=market["id"],
        outcome_id=answer["id"],
        source=market["source"],
        anchors=(*map(_entity_anchor, proved), *subject.anchors),
        about=subject.about,
        claim=claim,
        level=level,
        order=_order(market, answer),
        mover=mover,
    )


def _measure_market(
    market: Mapping[str, Any], repeated: set[int], claims: _Claims, run: _Run
) -> list[_Leg]:
    """All measured answers of one market."""
    subject = _subject(market, run.entities)
    if not subject.anchors:
        # It is still measured: it can be the twin that contradicts a mover.
        run.refusals[Refusal.NO_ANCHOR.value] += 1
    legs, others, race_refused = [], [], False
    for raw in market["outcomes"]:
        try:
            answer = _checked_answer(raw, market, repeated, run)
            legs.append(_measure(market, answer, subject, claims, run))
        except _Refused as refused:
            run.refusals[refused.reason.value] += 1
            race_refused = race_refused or isinstance(refused, _RaceRefused)
            others.append(raw)
    if market.get("mutually_exclusive") is True and (
        race_refused or any(_moved_more(raw, legs, market, run) for raw in others)
    ):
        # The answers share 100, so a rival of the one that moved would be shown here as
        # if the news were its own.
        for i, leg in enumerate(legs):
            if leg.mover is not None:
                run.refusals[Refusal.NOT_THE_SHOWN_NUMBER.value] += 1
                legs[i] = replace(leg, mover=None)
    return legs


def _moved_more(
    answer: Any, legs: Sequence[_Leg], market: Mapping[str, Any], run: _Run
) -> bool:
    """Whether an answer that was refused moved more than each one that was not."""
    if not isinstance(answer, Mapping):
        return False
    then = _number(_opening_row(answer, market, run, held=False).get("probability"))
    now = _number(answer.get("current_probability"))
    if then is None or now is None:
        return False
    moves = (abs(leg.level.now - leg.level.then) for leg in legs if leg.mover)
    largest = max(moves, default=100)
    return 100 * (abs(now - then) - run.policy.same_level) > largest


def _measured_legs(markets: Sequence[Any], runs: Sequence[_Run]) -> list[list[_Leg]]:
    """The measured answers for every window, one market at a time.

    A market's readings are put in order once for all windows and then let go. Holding on
    to a whole catalog of them costs more time than it saves.
    """
    repeated = _repeated_ids(markets)
    # Every window has the same registry, so the claims are settled once for all.
    claims = _Claims(markets, repeated, runs[0].entities)
    found: list[list[_Leg]] = [[] for _ in runs]
    for market in markets:
        for run, legs in zip(runs, found):
            try:
                legs.extend(_checked_market(market, repeated, claims, run))
            except _Refused as refused:
                run.refusals[refused.reason.value] += 1
            except _BROKEN_ROW:
                # A row of an unforeseen shape must not cost the others their turn.
                run.refusals[Refusal.MALFORMED.value] += 1
        for run in runs:
            run.stored.clear()
    # From here on nothing can depend on the order the markets came in.
    return [sorted(legs, key=attrgetter("order")) for legs in found]


def _checked_market(
    market: Any, repeated: _Repeated, claims: _Claims, run: _Run
) -> list[_Leg]:
    """All measured answers of one market, or none of them."""
    fault = _market_fault(market, run.now)
    if fault is None and market["id"] in repeated.markets:
        fault = Refusal.DUPLICATE_ID
    if fault is not None:
        raise _Refused(fault)
    return _measure_market(market, repeated.answers, claims, run)


# ── in one window: which claims agree, and which venue tells them ──────────

#: Twins of which one names no date end this close together.
_SAME_END: Final = timedelta(days=7)


def _disputed(legs: Iterable[_Leg], policy: RipplePolicy) -> set[Hashable]:
    """What movers say that a twin of theirs contradicts.

    Two markets on one venue with the same words are two deadlines or two listings. Only
    another venue, the mirror claim or a stored twin id makes them the same claim, and
    then only with the same numbers and the same date. Levels that are alike are compared
    once, also in a crowd of thousands.
    """
    groups: dict[tuple, dict[Hashable, set[_Level]]] = defaultdict(
        partial(defaultdict, set)
    )
    for leg in legs:
        said, twin_id = leg.claim.saying, leg.claim.twin
        groups[said.text, said.amounts][leg.source, said.negated].add(leg.level)
        if twin_id is not None:
            groups["twin", twin_id][leg.market_id].add(leg.level)
    return {
        text
        for sides in groups.values()
        for one, other in permutations(sides.values(), 2)
        for mover, twin in product(one, other)
        if mover.half_move and _same_date(twin, mover)
        if _contradicts(twin, mover, mover.half_move, policy.twin_gap_points)
        for text in (mover.text, twin.text)
    }


def _contradicts(twin: _Level, mover: _Level, half_move: datetime, gap: int) -> bool:
    """Whether the twin moved the other way, or stands too far off at either end.

    A twin that was last polled before the mover was half way has not seen the news yet,
    so its newest number says nothing about the mover's.
    """
    other_way = (twin.now - twin.then) * (mover.now - mover.then) < 0
    return abs(twin.then - mover.then) > gap or (
        twin.polled > half_move and (other_way or abs(twin.now - mover.now) > gap)
    )


def _same_date(one: _Level, two: _Level) -> bool:
    """Whether two titles mean one date. What a title leaves out, its market's end
    must say."""
    if any(a and b and a != b for a, b in zip(one.date, two.date)):
        return False
    both_say = one.date == two.date and one.date[1] is not None
    return both_say or abs(one.ends - two.ends) <= _SAME_END


class _Told(NamedTuple):
    """What one venue tells, no two of them one claim, largest move first."""

    source: str
    shown: list[_Leg]
    #: The claims that these stand for, each by its most exact title.
    counted: frozenset[int]
    #: Every claim seen, shown or taken as a part of one that is.
    seen: frozenset[int]

    @property
    def movers(self) -> list[RippleMover]:
        return [leg.mover for leg in self.shown if leg.mover]


def _told_by(source: str, legs: Iterable[_Leg]) -> _Told:
    """What one venue tells. The same claim on the other one only adds its market."""
    own: dict[int, list[_Leg]] = defaultdict(list)
    markets: dict[int, set[int]] = defaultdict(set)
    for leg in legs:
        markets[leg.claim.key].add(leg.market_id)
        if leg.source == source:
            own[leg.claim.key].append(leg)
    asked = {
        key: min((leg.claim.saying.asks for leg in found), key=len)
        for key, found in own.items()
    }
    #: The claim that each one is a part of, and the markets that list it, each by the
    #: answer that moved most.
    whole: dict[int, int] = {}
    listed: dict[int, dict[int, _Leg]] = defaultdict(dict)
    given: dict[Hashable, int] = {}
    # A title that leaves something out comes after those that may say it.
    for key in sorted(asked, key=lambda k: (len(asked[k]), k)):
        into = next((given[words] for words in asked[key] if words in given), key)
        whole[key] = into
        for leg in own[key]:
            other = listed[into].get(leg.market_id, leg)
            listed[into][leg.market_id] = min(leg, other, key=_by_move)
            for words in leg.claim.saying.gives:
                given.setdefault(words, into)
    holder = _one_market_each(listed)
    absorbed: dict[int, set[int]] = defaultdict(set)
    for key, into in whole.items():
        place = [m for m in listed[into] if holder.get(m) == into] or [*listed[into]]
        absorbed[place[0]] |= markets[key]
    shown = [
        replace(leg, mover=replace(leg.mover, absorbed_market_ids=tuple(sorted(more))))
        for market_id, claim in holder.items()
        for leg, more in [(listed[claim][market_id], absorbed[market_id] - {*holder})]
    ]
    shown.sort(key=_by_move)
    return _Told(source, shown, frozenset(holder.values()), frozenset(own))


def _one_market_each(listed: Mapping[int, Mapping[int, _Leg]]) -> dict[int, int]:
    """The claim that each market stands for, so that the most claims have a market.

    The largest move chooses first. A claim whose markets are all taken moves another to
    the next of its own. If none can move, it is told by the one that is there.
    """
    holder: dict[int, int] = {}

    def place(claim: int, tried: set[int]) -> bool:
        for market_id in listed[claim]:
            # No real list is this long, and each step is a call inside a call.
            if market_id in tried or len(tried) > 200:
                continue
            tried.add(market_id)
            if market_id not in holder or place(holder[market_id], tried):
                holder[market_id] = claim
                return True
        return False

    for claim in sorted(listed, key=lambda c: min(map(_by_move, listed[c].values()))):
        place(claim, set())
    return holder


def _by_move(leg: _Leg) -> tuple:
    return (-abs(leg.mover.delta_pts) if leg.mover else 0, leg.order)


# ── one ripple ─────────────────────────────────────────────────────────────

_COUNTS: Final = (
    *("Zero", "One", "Two", "Three", "Four", "Five", "Six"),
    *("Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"),
)
_QUOTED: Final = re.compile(r'"([^"]*)"')


def _count_word(count: int) -> str:
    return _COUNTS[count] if count < len(_COUNTS) else str(count)


def _sentence(
    anchor: RippleAnchor, movers: Sequence[RippleMover], more: int, hours: int
) -> str:
    span = "hour" if hours == 1 else f"{hours} hours"
    total = _count_word(len(movers) + more)
    parts = [f"{total} {anchor.phrase} moved in the last {span}."]
    parts += [f'"{m.label}" went from {m.cutoff_pct}% to {m.now_pct}%.' for m in movers]
    if more:
        parts.append(f"{_count_word(more)} more moved too.")
    return " ".join(parts)


def verify_summary(ripple: MarketRipple) -> bool:
    """Read the sentence back and check every number in it against the fields.

    The pattern covers the whole sentence, so a number in any other place also fails.
    Titles are quoted as they are and are only compared with the labels.
    """
    movers = ripple.movers
    match = re.fullmatch(
        rf"(?P<total>\w+) {re.escape(ripple.anchor_entity.phrase)} moved in the last"
        r" (?:hour|(?P<hours>\d+) hours)\."
        r'(?P<moves>(?: "" went from \d+% to \d+%\.)+)'
        r"(?: (?P<more>\w+) more moved too\.)?",
        _QUOTED.sub('""', ripple.summary),
    )
    if match is None:
        return False
    printed = [int(n) for n in re.findall(r"(\d+)%", match["moves"])]
    return (
        match["total"] == _count_word(len(movers) + ripple.more_markets)
        and f"{match['hours'] or 1}h" == ripple.window
        and match["more"]
        == (_count_word(ripple.more_markets) if ripple.more_markets else None)
        and printed == [n for m in movers for n in (m.cutoff_pct, m.now_pct)]
        and _QUOTED.findall(ripple.summary) == [m.label for m in movers]
    )


def _coherence(movers: Sequence[RippleMover], total: int, hours: int) -> CoherenceParts:
    times = [m.half_move_at for m in movers]
    sizes = [abs(m.delta_pts) for m in movers]
    apart = (max(times) - min(times)) / timedelta(hours=hours)
    return CoherenceParts(
        synchrony=round(1 - apart, 4),
        evenness=round(sum(sizes) / len(sizes) / max(sizes), 4),
        breadth=round(min(total, _MOST_MOVERS) / _MOST_MOVERS, 4),
    )


def _directions(movers: Sequence[RippleMover]) -> str:
    signs = {m.delta_pts > 0 for m in movers}
    if len(signs) > 1:
        return "mixed"
    return "up" if signs == {True} else "down"


def _ripple(
    anchor: RippleAnchor,
    movers: Sequence[RippleMover],
    claims: Iterable[int],
    run: _Run,
) -> MarketRipple:
    hours = run.limits.hours
    shown = movers[: run.policy.max_movers]
    more = len(movers) - len(shown)
    parts = _coherence(shown, len(movers), hours)
    identity = f"{anchor.kind}|{anchor.id}|{','.join(map(str, sorted(claims)))}"
    return MarketRipple(
        ripple_id=hashlib.sha256(identity.encode()).hexdigest()[:16],
        anchor_entity=anchor,
        window=f"{hours}h",
        cutoff_at=run.cutoff,
        as_of=run.now,
        lead_mover=shown[0],
        companion_movers=tuple(shown[1:]),
        more_markets=more,
        directions=_directions(shown),
        coherence_score=parts.score(),
        coherence_parts=parts,
        summary=_sentence(anchor, shown, more, hours),
    )


@dataclass(frozen=True, slots=True)
class _Found:
    """A ripple with the claims behind it, all of them and not only the six shown."""

    ripple: MarketRipple
    told: _Told


def _anchor_ripple(
    anchor: RippleAnchor, movers: Sequence[_Leg], disputed: set[Hashable], run: _Run
) -> _Found:
    """The ripple of one subject, or a refusal that says why it has none."""
    if len(movers) < run.policy.min_movers:
        raise _Refused(Refusal.ONE_MOVER)
    agreed = [leg for leg in movers if leg.claim.saying.text not in disputed]
    dropped = disputed.intersection(leg.claim.saying.text for leg in movers)
    if dropped:
        run.refusals[Refusal.TWINS_DISAGREE.value] += len(dropped)
    told = [_told_by(source, agreed) for source in _SOURCES]
    # The most movers, then the largest move, then the venue that comes first.
    best = max(
        told, key=lambda t: (len(t.movers), [abs(m.delta_pts) for m in t.movers[:1]])
    )
    if len(best.movers) < run.policy.min_movers:
        spread = frozenset().union(*(one.counted for one in told))
        apart = len(spread) >= run.policy.min_movers
        raise _Refused(Refusal.ONE_PER_VENUE if apart else Refusal.ONE_CLAIM)
    common = frozenset.intersection(*(leg.about for leg in best.shown))
    if sum(kind == anchor.kind for kind, _ in common) > 1:
        # Nothing says which of two shared subjects the news is about.
        raise _Refused(Refusal.NO_ANCHOR)
    ripple = _ripple(anchor, best.movers, best.counted, run)
    if not verify_summary(ripple):
        raise _Refused(Refusal.UNVERIFIED_SENTENCE)
    return _Found(ripple, best)


def _told_once(found: Iterable[_Found]) -> list[_Found]:
    """One set of claims is told once: under its most specific subject, then in the
    shortest window, then where the largest move is.

    Two venues may word one claim in two ways. So the same number of movers under the
    same subject on another venue is taken as the same set.
    """

    def best_first(one: _Found) -> tuple:
        ripple = one.ripple
        return (
            _KINDS.index(ripple.anchor_entity.kind),
            ripple.as_of - ripple.cutoff_at,
            -abs(ripple.lead_mover.delta_pts),
        )

    kept: dict[int, list[_Found]] = defaultdict(list)
    for one in sorted(found, key=best_first):
        same_size = kept[len(one.told.counted)]
        if not any(
            one.told.counted.issubset(other.told.seen)
            or other.told.counted.issubset(one.told.seen)
            or one.told.source != other.told.source
            and one.ripple.anchor_entity == other.ripple.anchor_entity
            for other in same_size
        ):
            same_size.append(one)
    return [one for group in kept.values() for one in group]


def _reading_order(found: _Found) -> tuple:
    """Shortest window, most coherent, largest move, most specific subject."""
    ripple = found.ripple
    return (
        ripple.as_of - ripple.cutoff_at,
        -ripple.coherence_score,
        -abs(ripple.lead_mover.delta_pts),
        _KINDS.index(ripple.anchor_entity.kind),
        ripple.anchor_entity.id,
    )


# ── the two entry points ───────────────────────────────────────────────────


def detect_ripples(
    markets: Iterable[Any],
    readings: Mapping[int, Any],
    *,
    now: datetime,
    window_hours: int,
    entities: Mapping[int, Any] | None = None,
    policy: RipplePolicy = RipplePolicy(),
) -> RippleResult:
    """Every ripple in one window, most coherent first, and why the rest is not one."""
    (run,) = _runs(readings, now, (policy.limits(window_hours),), entities, policy)
    return RippleResult(_detect(markets, [run]), dict(sorted(run.refusals.items())))


def detect_ripples_all_windows(
    markets: Iterable[Any],
    readings: Mapping[int, Any],
    *,
    now: datetime,
    entities: Mapping[int, Any] | None = None,
    policy: RipplePolicy = RipplePolicy(),
) -> RippleResult:
    """Every window together, the shortest first. One set of claims is reported once:
    under its most specific subject, in the shortest window that shows it. Refusals are
    counted per window, as ``6h:wide_book``."""
    windows = sorted(policy.windows, key=attrgetter("hours"))
    runs = _runs(readings, now, windows, entities, policy)
    ripples = _detect(markets, runs)
    refusals = {
        f"{run.limits.hours}h:{reason}": count
        for run in runs
        for reason, count in run.refusals.items()
    }
    return RippleResult(ripples, dict(sorted(refusals.items())))


def _runs(
    readings: Mapping[int, Any],
    now: datetime,
    windows: Sequence[WindowLimits],
    entities: Mapping[int, Any] | None,
    policy: RipplePolicy,
) -> list[_Run]:
    """One run for each window. A wrong argument is the caller's mistake: it raises."""
    moment = _utc(now)
    if moment is None:
        raise ValueError("now must be a datetime with a zone")
    if not isinstance(readings, Mapping):
        raise TypeError("readings must map an outcome id to its stored readings")
    if entities is not None and not isinstance(entities, Mapping):
        raise TypeError("entities must map an entity id to its registry row")
    shared: dict[int, _Stored] = {}
    return [
        _Run(
            readings=readings,
            entities=entities or {},
            now=moment,
            cutoff=moment - timedelta(hours=limits.hours),
            limits=limits,
            policy=policy,
            refusals=Counter(),
            stored=shared,
        )
        for limits in windows
    ]


def _detect(markets: Iterable[Any], runs: Sequence[_Run]) -> tuple[MarketRipple, ...]:
    measured = _measured_legs(list(markets), runs)
    found = [one for legs, run in zip(measured, runs) for one in _window(legs, run)]
    return tuple(one.ripple for one in sorted(_told_once(found), key=_reading_order))


def _window(legs: Sequence[_Leg], run: _Run) -> list[_Found]:
    """Every subject's ripple in one window."""
    disputed = _disputed(legs, run.policy)
    by_anchor: dict[RippleAnchor, list[_Leg]] = defaultdict(list)
    for leg in legs:
        if leg.mover is not None:
            for anchor in leg.anchors:
                by_anchor[anchor].append(leg)
    found = []
    for anchor, movers in by_anchor.items():
        try:
            found.append(_anchor_ripple(anchor, movers, disputed, run))
        except _Refused as refused:
            run.refusals[refused.reason.value] += 1
        except _BROKEN_ROW:
            # One subject that cannot be told must not cost the others their turn.
            run.refusals[Refusal.BROKEN_SUBJECT.value] += 1
    return found
