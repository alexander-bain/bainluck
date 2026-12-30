"""Find the moments a market's probability really moved, and group related moves.

Pure and deterministic. No database, no network and no clock of its own: the
caller passes dated readings and the time to judge them at.

Three ideas carry the module.

1. A move is one source measured against itself. A source's reading from six
   hours ago is compared with that source's reading now, never with a combined
   number.
2. A move has to be real before it is big. A new level nobody has confirmed, a
   wide book, an untraded market, a read that is old, and a drift between two
   near-certain numbers are each refused, with a named reason.
3. Size is how far belief moved, not how many points. The shift is measured in
   log-odds and weighted by how open the outcome was, so 35% to 55% outranks
   92% to 99%.

Related moves are then grouped into one storyline, so a single piece of news is
one item with the moves that came with it, not several items. Grouping says the
moves happened together. It never says why.

The thresholds are starting values. None has been fitted to reader behaviour.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any, Final

#: The spans a move is measured over, shortest first.
WINDOW_HOURS: Final[tuple[int, ...]] = (1, 6, 24)

#: Whole points as printed. Five is the product's existing "major move" line.
MIN_POINTS: Final = 5
MIN_SCORE: Final = 0.15
#: Readings this close to the newest one count as the same level.
RUN_BAND: Final = 0.02
#: How long a new level must have been seen before it counts.
MIN_HOLD: Final = timedelta(minutes=10)
#: How recently the newest level must have been read.
MAX_READ_AGE: Final = timedelta(minutes=45)
MAX_BOOK_WIDTH: Final = 0.10
#: Both ends inside one tail is a drift toward a result, not a move.
TAIL: Final = 0.10
#: How far the source's newest reading may sit from the number the product shows.
SHOWN_TOLERANCE: Final = 0.02
#: A market must be this much older than the span, so its opening is not a move.
MARKET_AGE_BEYOND_WINDOW: Final = timedelta(days=3)
#: A slow fall on a yes-or-no market this close to its date is the date running out.
DEADLINE_DAYS: Final = 30
SHARP_FALL_POINTS: Final = 15
SHARP_FALL_HOURS: Final = 6
#: The move is dated to the shortest span holding this share of the largest one.
DATING_SHARE: Final = 0.8
REVERSAL_POINTS: Final = 5
#: Two moves in one league count as together when they began this close.
LEAGUE_LINK_WINDOW: Final = timedelta(minutes=30)
PEER_SHARE: Final = 0.4
MAX_COUNTED_PEERS: Final = 2
PEER_BONUS: Final = 0.25

_LOG_ODDS_FLOOR: Final = 0.02
_VOLUME_FOR_FULL_WEIGHT: Final = 5.0  # log10(1 + volume)
_UNKNOWN_VOLUME_WEIGHT: Final = 0.75


class Refusal(StrEnum):
    """Why a series is not a move."""

    NO_READINGS = "no_readings"
    OLD_READING = "old_reading"
    UNCONFIRMED = "unconfirmed"
    WIDE_BOOK = "wide_book"
    UNTRADED = "untraded"
    NO_DATED_START = "no_dated_start"
    SILENT_GAP = "silent_gap"
    NEAR_CERTAIN_DRIFT = "near_certain_drift"
    TOO_SMALL = "too_small"
    DEADLINE_RUNNING_OUT = "deadline_running_out"
    MARKET_TOO_NEW = "market_too_new"
    NOT_THE_SHOWN_NUMBER = "not_the_shown_number"


class Tag(StrEnum):
    SURGING = "Surging"
    PLUNGING = "Plunging"
    REVERSING = "Reversing"


class Link(StrEnum):
    """What the moves in one storyline share, strongest first."""

    EVENT = "event"
    TEAM = "team"
    SUBJECT = "subject"
    LEAGUE = "league"


@dataclass(frozen=True, slots=True)
class Reading:
    """One dated reading from one source.

    ``last_seen`` is the last time the source was read at this same value. Leave
    it out when that is not known; the value is then taken to hold until the
    next reading.
    """

    at: datetime
    probability: float
    last_seen: datetime | None = None
    bid: float | None = None
    ask: float | None = None


@dataclass(frozen=True, slots=True)
class MarketSeries:
    """One outcome's readings from its own source, oldest first, plus context."""

    outcome_id: int
    market_id: int
    market_title: str
    outcome_name: str
    source: str
    readings: Sequence[Reading]
    #: The number the product shows for this outcome now.
    shown_probability: float | None
    volume_24h: float | None = None
    #: False for sources that never report a volume.
    reports_volume: bool = True
    created_at: datetime | None = None
    resolves_at: datetime | None = None
    #: A yes-or-no market, as opposed to a field of named outcomes.
    is_binary: bool = False
    #: The same claim read from other sources, each oldest first.
    peers: Sequence[Sequence[Reading]] = ()
    league: str | None = None
    event_id: int | None = None
    team_id: int | None = None
    group_id: str | None = None
    #: The person or team the outcome names, when it names one.
    subject: str | None = None


@dataclass(frozen=True, slots=True)
class WindowShift:
    hours: int
    before: float
    now: float
    score: float

    @property
    def before_percent(self) -> int:
        return whole_percent(self.before)

    @property
    def now_percent(self) -> int:
        return whole_percent(self.now)

    @property
    def points(self) -> int:
        """Signed whole points, so it always agrees with the two printed numbers."""
        return self.now_percent - self.before_percent


@dataclass(frozen=True, slots=True)
class Shock:
    series: MarketSeries
    #: The span the move is dated to.
    window: WindowShift
    #: Every span with a dated start, shortest first.
    windows: tuple[WindowShift, ...]
    tag: Tag
    #: When the new level began.
    onset: datetime
    confirmations: int
    score: float
    #: For a reversal, the longer span whose start the move is turning back
    #: toward. ``None`` for a plain rise or fall.
    earlier: WindowShift | None = None


@dataclass(frozen=True, slots=True)
class ShockVerdict:
    shock: Shock | None
    refusals: frozenset[Refusal]


@dataclass(frozen=True, slots=True)
class Storyline:
    key: str
    lead: Shock
    ripples: tuple[Shock, ...]
    link: Link | None


def whole_percent(probability: float) -> int:
    """The whole percent the product prints: half rounds up, as on web and iPhone."""
    scaled = Decimal(str(probability)) * 100
    return int(scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def binary_entropy(probability: float) -> float:
    """How open a yes-or-no outcome is, in bits: 1 at 50%, 0 at 0% and 100%."""
    p = min(1.0, max(0.0, probability))
    if p in (0.0, 1.0):
        return 0.0
    return -(p * math.log2(p) + (1.0 - p) * math.log2(1.0 - p))


def log_odds(probability: float) -> float:
    """Log-odds, held inside 2% to 98% so the last point cannot dominate."""
    p = min(1.0 - _LOG_ODDS_FLOOR, max(_LOG_ODDS_FLOOR, probability))
    return math.log(p / (1.0 - p))


def belief_shift(before: float, now: float) -> float:
    """How far belief moved: the log-odds shift, weighted by how open both ends were."""
    openness = math.sqrt(binary_entropy(before) * binary_entropy(now))
    return abs(log_odds(now) - log_odds(before)) * openness


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _is_probability(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0.0 <= value <= 1.0
    )


def _wide(reading: Reading) -> bool:
    if reading.bid is None or reading.ask is None:
        return False
    if not (math.isfinite(reading.bid) and math.isfinite(reading.ask)):
        return True
    return (reading.ask - reading.bid) > MAX_BOOK_WIDTH + 1e-12


def _ordered(readings: Iterable[Reading], now: datetime) -> list[Reading]:
    """Valid readings up to ``now``, oldest first, with aware times."""
    kept = [
        Reading(
            at=_aware(r.at),
            probability=float(r.probability),
            last_seen=None if r.last_seen is None else _aware(r.last_seen),
            bid=r.bid,
            ask=r.ask,
        )
        for r in readings
        if _is_probability(r.probability) and _aware(r.at) <= now
    ]
    kept.sort(key=lambda r: r.at)
    return kept


def _seen_until(readings: Sequence[Reading], index: int, now: datetime) -> datetime:
    """The last moment the reading at ``index`` is known to have held."""
    reading = readings[index]
    moments = [reading.at]
    if reading.last_seen is not None:
        moments.append(min(reading.last_seen, now))
    elif index + 1 < len(readings):
        moments.append(readings[index + 1].at)
    return max(moments)


def _run_start(readings: Sequence[Reading]) -> int:
    """Index where the newest level began."""
    newest = readings[-1].probability
    index = len(readings) - 1
    while index > 0 and abs(readings[index - 1].probability - newest) <= RUN_BAND:
        index -= 1
    return index


def _start_index(readings: Sequence[Reading], moment: datetime) -> int | None:
    """Index of the reading in force at ``moment``."""
    found: int | None = None
    for index, reading in enumerate(readings):
        if reading.at <= moment:
            found = index
        else:
            break
    return found


def _same_tail(before: float, now: float) -> bool:
    return min(before, now) >= 1.0 - TAIL or max(before, now) <= TAIL


def _window_shifts(
    readings: Sequence[Reading], run_start: int, now: datetime
) -> tuple[list[WindowShift], set[Refusal]]:
    """A shift for every span whose start is dated, plus why any span is not."""
    shifts: list[WindowShift] = []
    refused: set[Refusal] = set()
    newest = readings[-1].probability
    for hours in WINDOW_HOURS:
        span = timedelta(hours=hours)
        start = _start_index(readings, now - span)
        if start is None:
            refused.add(Refusal.NO_DATED_START)
            continue
        base = readings[start]
        if (
            start < run_start
            and base.last_seen is not None
            and base.last_seen < now - span - span / 8
        ):
            # The source went quiet before the span began, so its start is a guess.
            refused.add(Refusal.NO_DATED_START)
            continue
        if start < run_start and run_start > 0:
            previous = readings[run_start - 1]
            if (
                previous.last_seen is not None
                and readings[run_start].at - previous.last_seen > span / 3
            ):
                # The source was silent right before the new level appeared.
                refused.add(Refusal.SILENT_GAP)
                continue
        shifts.append(
            WindowShift(
                hours=hours,
                before=base.probability,
                now=newest,
                score=belief_shift(base.probability, newest),
            )
        )
    return shifts, refused


def _qualifies(shift: WindowShift) -> bool:
    return (
        abs(shift.points) >= MIN_POINTS
        and shift.score >= MIN_SCORE
        and not _same_tail(shift.before, shift.now)
    )


def _dated_window(qualifying: Sequence[WindowShift]) -> WindowShift:
    """The shortest span that holds most of the largest move."""
    largest = max(abs(shift.points) for shift in qualifying)
    for shift in qualifying:
        if abs(shift.points) >= DATING_SHARE * largest:
            return shift
    return qualifying[-1]


def _tag(
    window: WindowShift, shifts: Sequence[WindowShift]
) -> tuple[Tag, WindowShift | None]:
    """The tag, and for a reversal the nearest longer span that shows the turn."""
    direction = 1 if window.points > 0 else -1
    for longer in shifts:
        if longer.hours <= window.hours:
            continue
        earlier_leg = window.before_percent - longer.before_percent
        if earlier_leg * direction <= -REVERSAL_POINTS:
            return Tag.REVERSING, longer
    return (Tag.SURGING if direction > 0 else Tag.PLUNGING), None


def _peer_agrees(peer: Sequence[Reading], window: WindowShift, now: datetime) -> bool:
    readings = [r for r in _ordered(peer, now) if not _wide(r)]
    if not readings:
        return False
    if now - _seen_until(readings, len(readings) - 1, now) > MAX_READ_AGE:
        return False
    start = _start_index(readings, now - timedelta(hours=window.hours))
    if start is None:
        return False
    moved = whole_percent(readings[-1].probability) - whole_percent(
        readings[start].probability
    )
    needed = max(MIN_POINTS / 2, PEER_SHARE * abs(window.points))
    return moved * window.points > 0 and abs(moved) >= needed


def _liquidity_weight(series: MarketSeries) -> float:
    if not series.reports_volume or series.volume_24h is None:
        return _UNKNOWN_VOLUME_WEIGHT
    depth = math.log10(1.0 + max(0.0, series.volume_24h)) / _VOLUME_FOR_FULL_WEIGHT
    return 0.5 + 0.5 * min(1.0, depth)


def _refuse(*reasons: Refusal) -> ShockVerdict:
    return ShockVerdict(shock=None, refusals=frozenset(reasons))


def detect_shock(series: MarketSeries, now: datetime) -> ShockVerdict:
    """Decide whether one outcome's readings hold a real, dated, confirmed move."""
    now = _aware(now)
    every = _ordered(series.readings, now)
    if not every:
        return _refuse(Refusal.NO_READINGS)
    if _wide(every[-1]):
        return _refuse(Refusal.WIDE_BOOK)
    readings = [r for r in every if not _wide(r)]

    if series.reports_volume:
        volume = series.volume_24h
        if volume is None or isinstance(volume, bool) or not math.isfinite(volume):
            return _refuse(Refusal.UNTRADED)
        if volume <= 0:
            return _refuse(Refusal.UNTRADED)

    run_start = _run_start(readings)
    onset = readings[run_start].at
    seen_until = _seen_until(readings, len(readings) - 1, now)
    if now - seen_until > MAX_READ_AGE:
        return _refuse(Refusal.OLD_READING)

    newest = readings[-1].probability
    shown = series.shown_probability
    if shown is None or not _is_probability(shown):
        return _refuse(Refusal.NOT_THE_SHOWN_NUMBER)
    if abs(shown - newest) > SHOWN_TOLERANCE + 1e-12:
        return _refuse(Refusal.NOT_THE_SHOWN_NUMBER)

    shifts, window_refusals = _window_shifts(readings, run_start, now)
    if not shifts:
        return _refuse(*(window_refusals or {Refusal.NO_DATED_START}))

    qualifying = [shift for shift in shifts if _qualifies(shift)]
    if not qualifying:
        moved = [s for s in shifts if abs(s.points) >= MIN_POINTS]
        if moved and all(_same_tail(s.before, s.now) for s in moved):
            return _refuse(Refusal.NEAR_CERTAIN_DRIFT, *window_refusals)
        return _refuse(Refusal.TOO_SMALL, *window_refusals)

    # Only now does "unconfirmed" matter: a new level seen too briefly to trust.
    if run_start > 0 and seen_until - onset < MIN_HOLD:
        return _refuse(Refusal.UNCONFIRMED)

    window = _dated_window(qualifying)
    span = timedelta(hours=window.hours)

    if series.created_at is not None and _aware(series.created_at) > (
        now - span - MARKET_AGE_BEYOND_WINDOW
    ):
        return _refuse(Refusal.MARKET_TOO_NEW)

    if (
        series.is_binary
        and window.points < 0
        and series.resolves_at is not None
        and _aware(series.resolves_at) - now <= timedelta(days=DEADLINE_DAYS)
    ):
        sharp = (
            window.hours <= SHARP_FALL_HOURS and abs(window.points) >= SHARP_FALL_POINTS
        )
        if not sharp:
            return _refuse(Refusal.DEADLINE_RUNNING_OUT)

    confirmations = sum(1 for peer in series.peers if _peer_agrees(peer, window, now))
    score = (
        window.score
        * _liquidity_weight(series)
        * (1.0 + PEER_BONUS * min(MAX_COUNTED_PEERS, confirmations))
    )
    tag, earlier = _tag(window, shifts)
    shock = Shock(
        series=series,
        window=window,
        windows=tuple(shifts),
        tag=tag,
        onset=onset,
        confirmations=confirmations,
        score=round(score, 6),
        earlier=earlier,
    )
    return ShockVerdict(shock=shock, refusals=frozenset())


def _rank(shock: Shock) -> tuple[float, int, int]:
    return (-shock.score, -abs(shock.window.points), shock.series.outcome_id)


def _claim_key(shock: Shock) -> str:
    """One claim per storyline: a market, or a ladder of markets, counts once."""
    group = (shock.series.group_id or "").strip()
    return f"group:{group}" if group else f"market:{shock.series.market_id}"


def _subject_key(shock: Shock) -> str | None:
    subject = " ".join((shock.series.subject or "").split()).casefold()
    return subject or None


def _link_keys(shock: Shock) -> list[tuple[Link, str]]:
    keys: list[tuple[Link, str]] = []
    if shock.series.event_id is not None:
        keys.append((Link.EVENT, str(shock.series.event_id)))
    if shock.series.team_id is not None:
        keys.append((Link.TEAM, str(shock.series.team_id)))
    subject = _subject_key(shock)
    if subject is not None:
        keys.append((Link.SUBJECT, subject))
    return keys


def _shared_link(members: Sequence[Shock]) -> Link | None:
    """The strongest thing two members share. With nothing shared by name, the
    group can only have formed by league and time."""
    if len(members) < 2:
        return None
    counts: dict[tuple[Link, str], int] = {}
    for member in members:
        for key in set(_link_keys(member)):
            counts[key] = counts.get(key, 0) + 1
    for link in (Link.EVENT, Link.TEAM, Link.SUBJECT):
        if any(count >= 2 and key[0] is link for key, count in counts.items()):
            return link
    return Link.LEAGUE


def _league_key(shock: Shock) -> str | None:
    league = " ".join((shock.series.league or "").split()).casefold()
    return league or None


def group_storylines(
    shocks: Iterable[Shock], *, limit: int = 6, max_ripples: int = 4
) -> list[Storyline]:
    """Group moves that share an event, a team or a subject, or that began
    together in one league, into storylines. The order of ``shocks`` never
    changes the answer.
    """
    best_per_claim: dict[str, Shock] = {}
    for shock in sorted(shocks, key=_rank):
        best_per_claim.setdefault(_claim_key(shock), shock)
    kept = sorted(best_per_claim.values(), key=_rank)

    parent = list(range(len(kept)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[max(root_left, root_right)] = min(root_left, root_right)

    first_with_key: dict[tuple[Link, str], int] = {}
    for index, shock in enumerate(kept):
        for key in _link_keys(shock):
            if key in first_with_key:
                union(first_with_key[key], index)
            else:
                first_with_key[key] = index

    for left in range(len(kept)):
        league = _league_key(kept[left])
        if league is None:
            continue
        for right in range(left + 1, len(kept)):
            if _league_key(kept[right]) != league:
                continue
            if abs(kept[left].onset - kept[right].onset) <= LEAGUE_LINK_WINDOW:
                union(left, right)

    members: dict[int, list[Shock]] = {}
    for index, shock in enumerate(kept):
        members.setdefault(find(index), []).append(shock)

    storylines: list[Storyline] = []
    for group in members.values():
        ordered = sorted(group, key=_rank)
        lead, ripples = ordered[0], tuple(ordered[1 : 1 + max(0, max_ripples)])
        digest = hashlib.sha256(
            ",".join(
                str(i) for i in sorted(s.series.outcome_id for s in ordered)
            ).encode()
        ).hexdigest()
        storylines.append(
            Storyline(
                key=digest[:12],
                lead=lead,
                ripples=ripples,
                link=_shared_link(ordered),
            )
        )
    # ``kept`` is ranked and each group is keyed by its best member, so the
    # storylines are already in order of their leads, strongest first.
    return storylines[: max(0, limit)]


def move_payload(shock: Shock) -> dict[str, Any]:
    """One move as the reader sees it: two printed numbers and the span between.

    A reversal also carries where the number stood before the rise or fall it
    is now giving back, so the card can show the turn instead of asserting it.
    """
    earlier = shock.earlier
    return {
        "market_id": shock.series.market_id,
        "outcome_id": shock.series.outcome_id,
        "title": shock.series.market_title,
        "outcome": shock.series.outcome_name,
        "before_percent": shock.window.before_percent,
        "now_percent": shock.window.now_percent,
        "points": shock.window.points,
        "window_hours": shock.window.hours,
        "tag": shock.tag.value,
        "earlier_percent": None if earlier is None else earlier.before_percent,
        "earlier_hours": None if earlier is None else earlier.hours,
    }


def _label(storyline: Storyline) -> str | None:
    """A name for what the moves share, when the data holds one."""
    lead = storyline.lead.series
    if storyline.link in (Link.TEAM, Link.SUBJECT):
        return lead.subject or None
    if storyline.link is Link.LEAGUE:
        return lead.league or None
    return None


def storyline_payload(storyline: Storyline) -> dict[str, Any]:
    return {
        "key": storyline.key,
        "tag": storyline.lead.tag.value,
        "link": None if storyline.link is None else storyline.link.value,
        "label": _label(storyline),
        "lead": move_payload(storyline.lead),
        "ripples": [move_payload(ripple) for ripple in storyline.ripples],
    }
