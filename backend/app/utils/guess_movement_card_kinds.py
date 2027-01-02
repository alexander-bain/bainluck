"""Two movement cards for the guessing games: Diverging Twins and Biggest Riser.

An offline prototype. 828: C parked movement cards in the games, so no route, task, bank or
Daily code imports this module, and a test keeps it that way.

* **Diverging Twins** (two options). A week ago both stood within two points of each other.
  One has since climbed 8 points or more and the other has dropped 7 or more. Which surged?
* **Biggest Riser** (three or four options). Contenders who started in the same region. One
  climbed at least 5 points, and at least 5 more than any other, over 7 or 30 days.

A card is a claim about two instants, so most of this file is about when a stored price may
speak for an instant:

* A reading stands for itself. Only a folded run that was read often stands for the time it
  covers. The closing stamp that the fold writes on a single reading proves nothing.
* Each end needs a reading at most six hours old, steady around it, from the same source and
  the same kind of price, with no long silence between the two ends.
* A percent is the market page's own: a share of the whole field, allotted with its siblings.
  The source's own price has to have made the move as well, so a share that grew because a
  rival left the field is no climb.

``movement_cards`` proposes and ``card_faults`` disposes. The first follows the market page's
own chart, and keeps an option only when the chart draws what the page printed at both ends.
The second trusts nothing on the card. It goes back to the raw rows, works each number out
through the grouped cards' page rule, writes the card again and compares every field. A card
that it cannot prove is never returned.
"""

from __future__ import annotations

import hashlib
import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from itertools import combinations, pairwise
from typing import Any

from app.utils.derived_cu_field import (
    _MONTH,
    has_status_note,
    is_plain_text,
    listing_key,
    option_field_fault,
    plain_name,
    read_contest,
)
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.event_taxonomy import NON_SPORT_CATEGORIES
from app.utils.folded_futures_snapshots import is_folded_confirmed_row
from app.utils.futures_price_screen import free_per_leg_withheld_outcome_ids
from app.utils.futures_unsupported_price import (
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
)
from app.utils.guess_daily import PT_TZ, format_as_of_pt
from app.utils.guess_rodeo_history import (
    _build_market_outcome_series,
    _clean_market_outcomes,
    _make_market_view,
    _MarketView,
)
from app.utils.guess_rodeo_rules import (
    _COPY_BAN_PATTERNS,
    has_banned_market_language,
    is_disallowed_rodeo_subject,
)
from app.utils.movement_readings import (
    NOT_FOR_READERS,
    ONE_SOURCE,
    RIVAL_AGE,
    Reading,
    chance,
    holds_back,
    last_by,
    lines_at,
    lists_it_may_have_had,
    may_have_aged_out,
    newest_row,
    page_answer,
    percent_on_its_own_page,
    plain_dashes,
    prints_other_numbers,
    readings_of,
    still_there,
    utc,
    whole_polls,
)
from app.utils.plain_rate_outcome import plain_rate_outcome_label
from app.utils.probability_radar import market_topic_key, refused_words
from app.utils.roundup_page_percent import price_on_its_page
from app.utils.series_card_labels import reader_outcome_name

TWINS = "diverging_twins"
RISER = "biggest_riser"
#: The windows each kind is asked over, in days.
WINDOWS: dict[str, tuple[int, ...]] = {TWINS: (7,), RISER: (7, 30)}

# Every threshold below is in percentage points and holds twice: on the whole percents the
# card prints and on the numbers behind them.
TWIN_THEN_GAP = 2
TWIN_RISE = 8
TWIN_FALL = 7
TWIN_NOW_GAP = 15
RISER_CLIMB = 5
RISER_MARGIN = 5
RISER_MIN_OPTIONS = 3
RISER_MAX_OPTIONS = 4
#: Contenders are comparable when they started at most this far apart.
RISER_THEN_SPREAD = 40
#: The games deal an option between these percents, so that none is nearly decided.
DEALT_NOW = (5, 95)

#: How old the reading that speaks for either end may be.
END_AGE = timedelta(hours=6)
#: The hours around each end. About the price of the end has to stand for half of them, which a
#: one-hour spike cannot do, however often it was read.
STEADY_SPAN = timedelta(hours=8)
STEADY_READINGS = 3
STEADY_POINTS = 3.0
#: The longest silence allowed between two readings inside the window.
LONGEST_SILENCE = {7: timedelta(hours=24), 30: timedelta(hours=48)}
#: The chart needs each contender's reading from before the window.
LOOKBACK = timedelta(days=2)
#: A share has to be backed by at least this part of the move in the source's own price.
SOURCE_PART = 0.5
#: After this "a week ago" on a Rodeo card is no longer a week ago.
RODEO_LIFE = timedelta(hours=24)

LABEL_LENGTH = 48
LINE_LENGTH = 80

_EPS = 1e-6
_NO_TIME = timedelta(0)
_STARTED = frozenset(
    {
        "live",
        "in_progress",
        "halftime",
        "completed",
        "final",
        "finished",
        "closed",
        "resolved",
    }
)
_GENERIC_LABELS = frozenset({"yes", "no", "over", "under"})
_A_COUNT = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d[\d.,]*)"
#: A bar to clear, a margin, a place or a deadline. Nobody is called so, and the row is left out.
_A_BAR = re.compile(
    r".*\d\+.*|#\d.*|.* by \d.*|.*\d\.5\b.*|.* [-+]\d.*|.* \d\d?-\d\d?"
    r"|.*\b(?:in|sweep|wins?) \d(?:-\d)?(?: games)?"
    r"|.*\b(?:over|under|above|below|at (?:least|most)|(?:more|less|fewer) than|spread|rank|top|race to)"
    r" (?-i:[A-Z]{2,3} ?)?[-+#$\u20ac\u00a3>]?\d.*"
    r"|.*\d.* or (?:above|better|below|earlier|fewer|higher|later|less|lower|more|over|under|worse)\b.*"
    rf"|.*\b(?:before|by|until) (?:the end of )?(?:{_MONTH}\b|q[1-4]\b|20\d\d).*",
    re.IGNORECASE,
)
#: A span of time, a count, a score, a step of a rate or a stage. One row can be a film of that
#: name. A field with as many of them as names has no contenders.
_A_MEASURE = re.compile(
    rf"(?:under|over|within|less than|more than) (?:an?|{_A_COUNT})\b.*"
    rf"|{_A_COUNT}(?: (?:to|or) {_A_COUNT})? (?:days?|weeks?|months?|games?|goals?|seats?|points?)"
    rf"|.* by {_A_COUNT}\b.*"
    r"|.*\d[kmbt]? ?(?:-|to) ?[$\u20ac\u00a3]?\d.*"
    r"|.*\d ?(?:%|bps?\b).*|maintain .*\brate|.*: ?>?\d+|[a-z]\d \u00b7 .*"
    r"|.*\b(?:stage|round|season|championship)|round of \d+|(?:day|game|round|set|week) \d+"
    r"|(?:(?:quarter|semi)-?)?finals?|runner-?up|extra time"
    r"|.*\b(?:1st|2nd|first|second) half\b.*|.*\b[12]h\b.*|.*\bin (?:a|any)(?: single)? game",
    re.IGNORECASE,
)
#: A row that pays when none of the others does, or when nobody goes anywhere.
_NOBODY = re.compile(
    r"(?:.*/ ?)?(?:(?-i:No [a-z]+)\b.*"
    r"|no (?:announcement|change|deal|goal ?scorer|goals?|mvp|new|qualifying|scorer|team|trade|winner)\b.*)"
    r"|(?:tie|draw) ?/.*|any other\b.*|does not\b.*"
    r"|(?:remains|stays)(?: (?:at|in|put|unsigned|with)\b.*)?|retire[sd](?: ?/.*)?|retirement"
    r"|all|each|either|free agent|hung parliament|own goal|(?:title is )?vacant|unsigned",
    re.IGNORECASE,
)
#: Words that belong to the trade and not to the game, over and above the games' own bans.
_TRADE_WORDS = re.compile(
    r"\b(?:questions?|markets?|futures|venues?|kalshi|polymarket|trad(?:e|es|er|ers|ing)|whales?"
    r"|gambl\w*|casinos?|jackpots?|long ?shots?|underdogs?|favou?rites?|spreads?|lock of the)\b",
    re.IGNORECASE,
)
#: "Which teams will make the playoffs?" has the words that say what each of its answers is up for.
_WHO_GETS_IN = re.compile(
    r"(?:Which|What|Who)\b(?: [\w'.-]+){0,3}? will ((?:make|reach|host|qualify for|advance to"
    r"|be relegated from|be promoted to) [^?]+)\?"
)
#: "Pell City Mayor winner?" has none of these, and names its contest like a title without the mark.
_ASKS = re.compile(
    r"\b(?:who(?:se|m)?|what|which|how|when|where|why|if|or|by|will|would|can|could|shall|should"
    r"|am|are|is|was|were|do|does|did|has|have|had)\b|\.\.",
    re.IGNORECASE,
)


# --- what goes in --------------------------------------------------------------------


@dataclass(frozen=True)
class Clock:
    """The instant a card is true at, and how long it may be shown."""

    surface: str
    as_of: datetime
    good_until: datetime

    def baseline(self, days: int) -> datetime:
        """The same time on the clock ``days`` days earlier in Pacific time, also across a
        change to or from summer time."""
        return (self.as_of.astimezone(PT_TZ) - timedelta(days=days)).astimezone(
            timezone.utc
        )

    @property
    def stamp(self) -> str:
        return f"As of {format_as_of_pt(self.as_of)}"


def daily_clock(day: date, now: datetime | None = None) -> Clock:
    """A Daily edition is true at its own midnight, whenever its first player opens it.

    The prices of a midnight are known only after it. The job that writes tomorrow's Daily runs
    in the evening before, so these cards need a run of their own.
    """
    midnight = datetime(day.year, day.month, day.day, tzinfo=PT_TZ)
    if midnight > (utc(now) or datetime.now(timezone.utc)):
        raise ValueError("a Daily card can only be made after its midnight")
    return Clock(
        "daily",
        midnight.astimezone(timezone.utc),
        (midnight + timedelta(days=1)).astimezone(timezone.utc),
    )


def rodeo_clock(refreshed_at: datetime) -> Clock:
    """A Rodeo card is true at its refresh. It is read again or retired within a day."""
    at = utc(refreshed_at)
    return Clock("rodeo", at, at + RODEO_LIFE)


@dataclass(frozen=True)
class MarketHistory:
    """One market with its outcomes, and the price rows recorded for them.

    The page's own rules for holding a price back, the pages of a list's answers, what another
    venue has decided and the game that a market belongs to are not in its rows. Whoever serves
    these cards has to fill them in.
    """

    market: Any
    #: Every row since ``LOOKBACK`` before the window, and each outcome's last row before those. The
    #: ones from after the instant of a card tell which prices were still there at it.
    rows: tuple[Any, ...]
    #: Outcomes whose price the market page holds back.
    withheld_ids: frozenset[int] = frozenset()
    #: Outcomes of a list whose percent is the one on their own yes-or-no pages
    #: (``load_board_member_rendered_percents``).
    own_pages: frozenset[int] = frozenset()
    #: Outcomes that another venue has decided (``biggest_movers.is_settled_elsewhere``).
    settled_elsewhere: frozenset[int] = frozenset()
    #: The start and the status of its game. Without it a market with an ``event_id`` is refused.
    linked_event: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Trajectory:
    """One contender at both ends of a window, as its market page prints it."""

    market_id: int
    outcome_id: int
    label: str
    line: str
    #: ``world_of`` its market.
    world: str | None
    field_size: int
    window_days: int
    then_at: datetime
    now_at: datetime
    then_probability: float
    now_probability: float
    then_percent: int
    now_percent: int
    source_then: float
    source_now: float
    path: tuple[tuple[datetime, int], ...]
    source: str = ""
    #: Every contender in its field, by listing key.
    rivals: frozenset[tuple[str, ...]] = frozenset()

    @cached_property
    def key(self) -> tuple[str, ...]:
        return listing_key(self.label)

    @property
    def move(self) -> int:
        return self.now_percent - self.then_percent

    @property
    def exact_move(self) -> float:
        return (self.now_probability - self.then_probability) * 100

    @property
    def climb(self) -> float:
        """What it climbed on the card and behind it as well."""
        return min(self.move, self.exact_move)

    @property
    def fall(self) -> float:
        return -max(self.move, self.exact_move)

    @property
    def source_move(self) -> float:
        return (self.source_now - self.source_then) * 100


@dataclass(frozen=True)
class Run:
    cards: tuple[dict[str, Any], ...]
    refusals: Counter[str]


# --- the state of a market and of an option --------------------------------------------


def _copy_fault(text: str) -> str | None:
    """Why a player may not read this line, or ``None``."""
    if (
        has_banned_market_language(text)
        or refused_words(text)
        or NOT_FOR_READERS.search(text)
    ):
        return "banned_word"
    for rule, pattern in _COPY_BAN_PATTERNS:
        if pattern.search(text):
            return str(rule)
    if _TRADE_WORDS.search(text):
        return "trade_word"
    return None


def _line_for(title: str) -> str | None:
    """What a contender is up for. The title's own contest, or the title as it is written."""
    contest, text = read_contest(title), plain_name(title)
    if contest is not None:
        text = f"to win {contest.phrase}"
    elif (asked := _WHO_GETS_IN.fullmatch(text)) and " will " not in asked[1]:
        text = f"to {asked[1]}"
    elif not _ASKS.search(text):
        text = text.removesuffix("?")
    text = plain_dashes(text, " - ")
    if contest is None and (
        "?" in text
        or "__" in text
        or re.match(r"(?:will|who|what|which|how|when|where|why)\b", text, re.I)
    ):
        return None
    if len(text) > LINE_LENGTH or not is_plain_text(text) or _copy_fault(text):
        return None
    return text


def world_of(market: Any) -> str | None:
    """The world a market belongs to, such as "sports", as the app reads it elsewhere: the topic
    that Content Understanding stored with it, or else its category. None when neither says one.
    """
    profile = get_discover_llm_view(market.market_metadata) or {}
    filed = market.llm_sport_category
    key = market_topic_key(
        profile.get("topic"),
        market.category if filed in (None, "other") else filed,
        non_sport_categories=NON_SPORT_CATEGORIES,
    )
    return None if key == "odd" else key


def _market_fault(history: MarketHistory, clock: Clock, window: int) -> str | None:
    """Why no card may use this market at this instant, or ``None``."""
    market = history.market
    if market.status != "open" or market.settled_at is not None:
        return "market_not_open"
    if any(o.is_winner is True for o in market.outcomes):
        return "winner_decided"
    closes = utc(market.resolution_date)
    if closes is not None and closes <= clock.good_until:
        return "closes_too_soon"
    if history.linked_event:
        starts = utc(history.linked_event.get("commence_time"))
        status = str(history.linked_event.get("status") or "").strip().lower()
        if status in _STARTED or (starts is not None and starts <= clock.good_until):
            return "game_started"
    elif market.event_id is not None:
        return "event_missing"
    listed = utc(market.created_at)
    if listed is None or listed > clock.baseline(window):
        return "listed_inside_window"
    title = str(market.name or "")
    if is_disallowed_rodeo_subject(title, category=market.category):
        return "subject_not_allowed"
    if not _line_for(title):
        return "title_not_usable"
    # Such a page prints one number from several sources, and no stored row says what it was.
    if market.source not in ONE_SOURCE or prints_other_numbers(market):
        return "page_blends_venues"
    return None


class _AsOf:
    """An outcome last written after the instant, as the last poll before it wrote it.

    No row is stored for an outcome without a price, and then its bid is the one that it has now.
    """

    def __init__(self, outcome: Any, row: Any | None, observed_at: datetime) -> None:
        self._outcome = outcome
        self.last_updated = observed_at
        self.current_probability = getattr(row, "probability", None)
        self.current_yes_bid = outcome.current_yes_bid if row is None else row.yes_bid
        self.current_yes_ask = getattr(row, "yes_ask", None)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._outcome, name)


@dataclass(frozen=True)
class _Board:
    """A market as its page stood at the instant, and the readings behind it."""

    as_of: datetime
    view: _MarketView
    #: The chart's: those of the window and of the days before it.
    rows: dict[int, list[Any]]
    withheld: frozenset[int]
    #: Last written so long before the rest of the field that the page may have dropped its price.
    late: frozenset[int]
    own_pages: frozenset[int]
    settled_elsewhere: frozenset[int]
    category: str | None
    names: dict[int, str]
    #: Each contender as its row says by now, and every reading of it, those after the instant too.
    answers: list[dict[str, Any]]
    readings: dict[int, list[Reading]]
    #: The page's list at each instant that was asked for.
    lists: dict[datetime, list[dict[str, Any]]] = field(default_factory=dict)

    @cached_property
    def polls(self) -> tuple[set[datetime], list[datetime]]:
        """When the whole list was read, and when it may have been."""
        return whole_polls(self.readings.values())


def _last_read(row: Any, limit: datetime) -> datetime:
    """When the price in this row was last read. A single reading's closing stamp is no reading."""
    return (
        min(limit, utc(row.valid_until))
        if is_folded_confirmed_row(row)
        else row.captured_at
    )


def _was_written_later(outcome: Any, instant: datetime) -> bool:
    """Whether its row has a price from after the instant, or lost one since. When a verdict came
    is for ``lines_at`` to say."""
    changed_at, written_at = utc(outcome.price_changed_at), utc(outcome.last_updated)
    return (
        written_at is not None
        and written_at > instant
        and not row_carries_a_verdict(outcome.resolution_source)
        and (
            outcome.current_probability is not None
            or changed_at is None
            or changed_at > instant
        )
    )


def _board(history: MarketHistory, clock: Clock, window: int) -> _Board:
    earliest = clock.baseline(window) - LOOKBACK
    stored: dict[int, list[Any]] = defaultdict(list)
    for row in history.rows:
        stored[int(row.outcome_id)].append(row)
    for own in stored.values():
        own.sort(key=lambda r: (r.captured_at, r.id))
    rows = {
        oid: [
            r
            for r in own
            if r.captured_at <= clock.as_of and _last_read(r, clock.as_of) >= earliest
        ]
        for oid, own in stored.items()
    }
    book = ONE_SOURCE[history.market.source]
    readings = {
        oid: [r for r in readings_of(own) if r.book == book]
        for oid, own in stored.items()
    }
    newest = newest_row(
        (
            (utc(o.last_updated), last_by(readings.get(int(o.id), ()), clock.as_of))
            for o in history.market.outcomes
        ),
        clock.as_of,
    )
    outcomes = []
    for outcome in history.market.outcomes:
        oid = int(outcome.id)
        if _was_written_later(outcome, clock.as_of):
            last = next(reversed(rows.get(oid) or []), None)
            outcome = _AsOf(outcome, last, newest)
        outcomes.append(outcome)
    cleaned = _clean_market_outcomes(history.market, outcomes)
    view = _make_market_view(history.market, cleaned)
    withheld = free_per_leg_withheld_outcome_ids(view) | set(history.withheld_ids)
    late = {
        int(o.id) for o in cleaned if may_have_aged_out(utc(o.last_updated), newest)
    }
    # The venue cuts "Port Ellery Rams" off after the R, and the page prints the whole name.
    names = {
        int(o.id): plain_name(
            reader_outcome_name(o.external_id, o.name) or str(o.name or "")
        )
        for o in cleaned
    }
    return _Board(
        as_of=clock.as_of,
        view=view,
        rows=rows,
        withheld=frozenset(withheld),
        late=frozenset(late),
        own_pages=history.own_pages,
        settled_elsewhere=history.settled_elsewhere,
        category=history.market.category,
        names=names,
        answers=[
            page_answer(
                history.market,
                o,
                {"name": names[int(o.id)], "probability": o.current_probability},
            )
            for o in history.market.outcomes
            if int(o.id) in names
        ],
        readings={i: readings.get(i, []) for i in names},
    )


def _steps_a_rate(outcome: Any) -> bool:
    """Nobody is called "25 bps increase", nor "Quarter-point increase", as the page prints it."""
    return plain_rate_outcome_label(outcome.name) is not None


def _names_fault(board: _Board) -> str | None:
    """Why this board is not a field of named contenders. A lone "Other" is left out instead.

    A film can be called "18 Nights", so one such name among others refuses nothing.
    """
    names = list(board.names.values())
    measures = sum(
        _steps_a_rate(o)
        or bool(
            _A_BAR.fullmatch(n := board.names[int(o.id)]) or _A_MEASURE.fullmatch(n)
        )
        for o in board.view.outcomes
    )
    if any(n.casefold() in _GENERIC_LABELS for n in names) or 2 * measures >= len(
        names
    ):
        return "options_not_contenders"
    named = [n for n in names if option_field_fault([n]) != "catchall_option"]
    return "options_not_contenders" if option_field_fault(named) else None


def _field_fault(
    history: MarketHistory, board: _Board, clock: Clock, window: int
) -> str | None:
    """Why no card may use this list of answers, or ``None``."""
    if fault := _names_fault(board):
        return fault
    # A name on two rows, or listed again after its first row was settled. Nobody can tell which one
    # a card would mean.
    rows = Counter(
        listing_key(board.names.get(int(o.id)) or str(o.name or ""))
        for o in history.market.outcomes
    )
    if any(rows[listing_key(n)] > 1 for n in board.names.values()):
        return "same_contender"
    for outcome in board.view.outcomes:
        first = next(iter(board.readings[int(outcome.id)]), None)
        # Whom nobody ever bid on gets a price of 0 from the verdict, and was there all the time.
        if (
            first.at > clock.baseline(window)
            if first is not None and first.at <= clock.as_of
            else outcome.current_probability is not None
            and not row_carries_a_verdict(outcome.resolution_source)
        ):
            return "option_added_inside_window"
    return None


def _state_fault(outcome: Any, board: _Board) -> str | None:
    """Why this contender is out of every card, before any of its history is read."""
    label = board.names[int(outcome.id)]
    if (
        option_field_fault([label]) is not None
        or _NOBODY.fullmatch(label)
        or _A_BAR.fullmatch(label)
        or _steps_a_rate(outcome)
        or has_status_note(label)
        or not is_plain_text(label)
        or not 0 < len(label) <= LABEL_LENGTH
        or _copy_fault(label)
        or re.search("[?\u2013\u2014]", label)
        or is_disallowed_rodeo_subject(label, category=board.category)
    ):
        return "options_not_contenders"
    if row_carries_a_verdict(outcome.resolution_source):
        return "option_decided"
    if int(outcome.id) in board.settled_elsewhere:
        return "settled_elsewhere"
    return "price_withheld" if int(outcome.id) in board.withheld else None


def _evidence_fault(
    board: _Board, outcome_id: int, clock: Clock, window: int
) -> str | None:
    """Whether the contender's own readings reach both ends, from one source and as one kind
    of price."""
    readings, kinds = board.readings[outcome_id], set()
    # A source that stopped before the window counts too: the chart still averages its last price in.
    if len({r.bookmaker for r in board.rows.get(outcome_id, ())}) > 1:
        return "source_changed"
    for at, missing in (
        (clock.baseline(window), "no_reading_then"),
        (clock.as_of, "no_recent_reading"),
    ):
        last = last_by(readings, at)
        if last is None or at - last.seen > END_AGE:
            return missing
        kinds.add(last.kind)
    return "loose_prices" if "loose" in kinds or len(kinds) > 1 else None


def _source_price(rows: Sequence[Any], at: datetime) -> float:
    place = bisect_right(rows, at, key=lambda r: r.captured_at)
    return float(rows[place - 1].probability)


def _stood(
    prices: Sequence[tuple[datetime, float]],
    price: float,
    start: datetime,
    end: datetime,
) -> bool:
    """Whether about this price stood for half of the time between two moments.

    Each price stands until the next one. The fast poll stores ten in an hour that jumps and the
    slow one four in a calm night, so their number says nothing.
    """
    place = bisect_right(prices, start, key=lambda p: p[0])
    steps = [(max(at, start), p) for at, p in prices[max(place - 1, 0) :] if at <= end]
    stood = sum(
        (
            until - at
            for (at, p), (until, _) in pairwise([*steps, (end, price)])
            if abs(p - price) * 100 <= STEADY_POINTS + _EPS
        ),
        _NO_TIME,
    )
    return 2 * stood >= end - start


def _ends_fault(then: int, now: int, source_move: float) -> str | None:
    """Why no card has a contender that printed these two numbers.

    A share that moved five points or more needs the source's own price to have moved.
    """
    if then < 1 or not DEALT_NOW[0] <= now <= DEALT_NOW[1]:
        return "outside_the_dealt_range"
    move = now - then
    if abs(move) >= RISER_CLIMB and (
        source_move * move <= 0 or abs(source_move) < SOURCE_PART * abs(move) - _EPS
    ):
        return "not_in_the_source"
    return None


# --- what the market page printed on a day ------------------------------------------------


def _listed(board: _Board, at: datetime) -> list[dict[str, Any]]:
    """Everybody on the page at an instant, by the rule of Discover's cards and with its marks for
    what nobody can say (``lines_at``). Nothing when too little is known of somebody.

    The page's chart has one list for all its days: who is held back now is missing from every
    day. The page itself printed the list of the day.
    """
    if (listed := board.lists.get(at)) is not None:
        return listed
    market, view = board.view, {int(o.id): o for o in board.view.outcomes}
    listed = board.lists[at] = lines_at(
        at,
        board.answers,
        board.readings,
        board.polls,
        one_winner=market_is_proved_exclusive_field(
            market.market_type, market.market_metadata
        ),
    )
    for line in listed if at == board.as_of else ():
        # Who was not written since the instant of the card stands there as then, unless it is so
        # late that the page may have dropped it. Only a last bid can go away without a stamp.
        outcome = view[line["id"]]
        price, bid = chance(outcome.current_probability), outcome.current_yes_bid
        if not (
            isinstance(outcome, _AsOf)
            or line["id"] in board.late
            or row_carries_a_verdict(outcome.resolution_source)
            or (price is not None and bid == 0)
        ):
            held_back = line["id"] in board.withheld
            line.pop("unsure", None)
            line.update(probability=None if held_back else price, current_yes_bid=bid)
    return listed


Share = tuple[float, int]


def _shares(board: _Board, outcome_id: int, at: datetime) -> list[Share]:
    """Each share of 100 that the page may have printed for a contender at an instant.

    A rival that no poll has read since may have lost its price, so the list is tried with and
    without it. Nothing is returned when the page held the contender's own price back, or had none
    any more.
    """
    listed = _listed(board, at)
    own = next(a for a in listed if a["id"] == outcome_id)
    answer = next(a for a in board.answers if a["id"] == outcome_id)
    if own["probability"] is None or (
        "unsure" in own
        and not still_there(
            answer, board.readings[outcome_id], at, board.polls[1], RIVAL_AGE
        )
    ):
        return []
    # The page settles a rounding tie by name and id, so both are the page's own here.
    page = {
        field: getattr(board.view, field)
        for field in ("name", "source", "status", "mutually_exclusive")
    }
    shares = []
    for answers in lists_it_may_have_had(page, listed):
        printed = price_on_its_page(
            own["probability"],
            ({**page, "outcomes": answers},),
            lambda name: name == own["name"],
        )
        if printed is None or holds_back(page, answers, own["name"]):
            return []
        share, percent = printed
        shares.append(
            (
                share,
                (
                    percent_on_its_own_page(share)
                    if outcome_id in board.own_pages
                    else percent
                ),
            )
        )
    return shares


def _on_its_page(board: _Board, outcome_id: int, at: datetime) -> Share | str:
    """What the page printed for a contender at an instant, or why nobody can say."""
    if not _listed(board, at):
        return "share_not_certain"
    shares = _shares(board, outcome_id, at)
    if not shares:
        return "price_withheld"
    return (
        shares[0]
        if len({percent for _, percent in shares}) == 1
        else "share_not_certain"
    )


def _at_both_ends(
    board: _Board, outcome_id: int, clock: Clock, window: int
) -> tuple[Share, Share] | str:
    then = _on_its_page(board, outcome_id, clock.baseline(window))
    now = _on_its_page(board, outcome_id, clock.as_of)
    return (
        then if isinstance(then, str) else now if isinstance(now, str) else (then, now)
    )


# --- the generator's reading: the market page's own chart --------------------------------


@dataclass
class _Field:
    """The contenders of one market that can be dealt, and why each of the others cannot."""

    market_id: int
    world: str | None = None
    lines: list[Trajectory] = field(default_factory=list)
    refused: dict[int, str] = field(default_factory=dict)
    fault: str | None = None

    def why_not(self, outcome_id: int) -> str:
        return self.fault or self.refused.get(outcome_id) or "option_missing"


Point = tuple[datetime, float, int]


def _last_point(points: Sequence[Point], at: datetime) -> Point | None:
    place = bisect_right(points, at, key=lambda p: p[0])
    return points[place - 1] if place else None


def _steady(
    points: Sequence[Point], chosen: Point, start: datetime, end: datetime
) -> bool:
    return sum(start <= p[0] <= end for p in points) >= STEADY_READINGS and _stood(
        [(at, share) for at, share, _ in points], chosen[1], start, end
    )


def _daily_path(
    outcome_id: int,
    points: Sequence[Point],
    ends: tuple[Point, Point],
    board: _Board,
    clock: Clock,
    window: int,
) -> tuple[tuple[datetime, int], ...]:
    """One reading a day between the two ends, each at the moment it was read.

    A day is left out when the chart does not draw what the page printed on it, or nobody can say.
    """
    then, now = ends
    days = {_last_point(points, clock.baseline(d)) for d in range(1, window)}
    told = [
        (at, percent)
        for at, _, percent in sorted(days)
        if _on_its_page(board, outcome_id, at)[1:] == (percent,)
    ]
    return ((then[0], then[2]), *told, (now[0], now[2]))


def _read_option(
    outcome: Any,
    points: Sequence[Point],
    printed: tuple[Share, Share],
    board: _Board,
    clock: Clock,
    window: int,
) -> tuple[Point, Point] | str:
    """The two ends of one contender's line, or the reason there is no line."""
    baseline = clock.baseline(window)
    then, now = _last_point(points, baseline), _last_point(points, clock.as_of)
    if then is None or now is None:
        return "share_not_certain"
    own = board.rows[int(outcome.id)]
    prices = [(r.captured_at, float(r.probability)) for r in own]
    for end, start, until, fault in (
        (then, baseline - STEADY_SPAN, baseline + STEADY_SPAN, "unsteady_then"),
        (now, clock.as_of - STEADY_SPAN, clock.as_of, "unsteady_now"),
    ):
        # The share that is printed has to stand, and so has the price behind it.
        price = _source_price(own, end[0])
        if not _steady(points, end, start, until) or not _stood(
            prices, price, start, until
        ):
            return fault
    inside = [p[0] for p in points if then[0] <= p[0] <= now[0]]
    if any(b - a > LONGEST_SILENCE[window] for a, b in zip(inside, inside[1:])):
        return "gap_in_history"
    if [then[2], now[2]] != [percent for _, percent in printed]:
        return "share_not_certain"
    moved = (_source_price(own, now[0]) - _source_price(own, then[0])) * 100
    return _ends_fault(then[2], now[2], moved) or (then, now)


def _read(history: MarketHistory, clock: Clock, window: int) -> _Field:
    """Every contender of one market that can be dealt at this instant over this window."""
    found = _Field(int(history.market.id), world_of(history.market))
    found.fault = _market_fault(history, clock, window)
    if found.fault:
        return found
    board = _board(history, clock, window)
    found.fault = _field_fault(history, board, clock, window)
    if found.fault:
        return found

    printed: dict[int, tuple[Share, Share]] = {}
    for outcome in board.view.outcomes:
        oid = int(outcome.id)
        ends = (
            _state_fault(outcome, board)
            or _evidence_fault(board, oid, clock, window)
            or _at_both_ends(board, oid, clock, window)
        )
        if isinstance(ends, str):
            found.refused[oid] = ends
        else:
            printed[oid] = ends
    if not printed:
        return found  # nobody is left to draw a chart for

    series = _build_market_outcome_series(
        board.view,
        [row for own in board.rows.values() for row in own],
        list(board.names),
        market_withheld_ids=board.withheld,
        now=clock.as_of,
        window_start=clock.baseline(window) - LOOKBACK,
        bucket_seconds=3600,
    )
    line = _line_for(str(history.market.name or ""))
    rivals = frozenset(listing_key(n) for n in board.names.values())
    for outcome in board.view.outcomes:
        oid = int(outcome.id)
        points = series.get(oid) or []
        if oid in board.own_pages:
            points = [
                (at, share, percent_on_its_own_page(share)) for at, share, _ in points
            ]
        ends = found.refused.get(oid) or _read_option(
            outcome, points, printed[oid], board, clock, window
        )
        if isinstance(ends, str):
            found.refused[oid] = ends
            continue
        (then, now), (share_then, share_now) = ends, printed[oid]
        own = board.rows[oid]
        found.lines.append(
            Trajectory(
                market_id=found.market_id,
                outcome_id=oid,
                label=board.names[oid],
                line=str(line),
                world=world_of(history.market),
                field_size=len(board.names),
                window_days=window,
                then_at=then[0],
                now_at=now[0],
                then_probability=share_then[0],
                now_probability=share_now[0],
                then_percent=share_then[1],
                now_percent=share_now[1],
                source_then=_source_price(own, then[0]),
                source_now=_source_price(own, now[0]),
                path=_daily_path(oid, points, ends, board, clock, window),
                source=str(history.market.source or ""),
                rivals=rivals,
            )
        )
    return found


def _read_safely(history: MarketHistory, clock: Clock, window: int) -> _Field:
    """One market that cannot be read costs its own cards and nobody else's."""
    try:
        return _read(history, clock, window)
    except Exception:  # noqa: BLE001 - counted, and the other markets go on
        return _Field(int(history.market.id), fault="market_not_readable")


# --- the two rules -------------------------------------------------------------------------


def _one_inside_other(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    return bool(a and b) and (set(a) <= set(b) or set(b) <= set(a))


def _one_story(a: Trajectory, b: Trajectory) -> str | None:
    """Two options that are one contender, or one contest listed twice under two names."""
    if a.market_id == b.market_id:
        return None
    if _one_inside_other(a.key, b.key):
        return "same_contender"  # "Lake City" at one venue is "Lake City Comets" at another
    small, large = sorted((a.rivals, b.rivals), key=len)
    shared = sum(any(_one_inside_other(key, other) for other in large) for key in small)
    if a.line == b.line or (small and 2 * shared >= len(small)):
        return "same_contest_twice"
    return None


def twin_fault(up: Trajectory, down: Trajectory) -> str | None:
    """Why these two are not twins that went opposite ways, ``up`` being the one that surged."""
    # Most pairs fall here, before their fields are compared name by name.
    then_gap = (up.then_probability - down.then_probability) * 100
    if (
        max(abs(up.then_percent - down.then_percent), abs(then_gap))
        > TWIN_THEN_GAP + _EPS
    ):
        return "baselines_apart"
    if story := _one_story(up, down):
        return story
    if up.market_id == down.market_id:
        if up.field_size < 3:
            return "mirror_field"  # one side's climb is the other side's drop
    elif not (up.world and down.world):
        return "world_unknown"
    if up.climb < TWIN_RISE - _EPS:
        return "rise_too_small"
    if down.fall < TWIN_FALL - _EPS:
        return "fall_too_small"
    now_gap = (up.now_probability - down.now_probability) * 100
    if min(up.now_percent - down.now_percent, now_gap) < TWIN_NOW_GAP - _EPS:
        return "gap_too_small"
    return None


def _by_climb(lines: Iterable[Trajectory]) -> list[Trajectory]:
    return sorted(lines, key=lambda t: (-t.move, -t.exact_move, t.label, t.outcome_id))


def riser_fault(lines: Sequence[Trajectory]) -> str | None:
    """Why no one of these clearly climbed the most, or ``None``."""
    if len(lines) < RISER_MIN_OPTIONS:
        return "too_few_options"
    if len(lines) > RISER_MAX_OPTIONS:
        return "too_many_options"
    for a, b in combinations(lines, 2):
        if story := _one_story(a, b):
            return story
    worlds = {t.world for t in lines}
    if len({t.market_id for t in lines}) > 1 and (len(worlds) > 1 or not all(worlds)):
        return "world_unknown"
    starts = [t.then_percent for t in lines]
    if max(starts) - min(starts) > RISER_THEN_SPREAD:
        return "not_comparable"
    top, *rest = _by_climb(lines)
    if top.climb < RISER_CLIMB - _EPS:
        return "climb_too_small"
    margins = (
        top.move - max(t.move for t in rest),
        top.exact_move - max(t.exact_move for t in rest),
    )
    if min(margins) < RISER_MARGIN - _EPS:
        return "margin_too_small"
    if top.source_move < max(t.source_move for t in rest):
        return "not_in_the_source"
    return None


# --- the words ------------------------------------------------------------------------------


def _around(a: int, b: int) -> int:
    """A round number near both, or the middle of the two when none is within two points."""
    for five in range(0, 101, 5):
        if max(abs(five - a), abs(five - b)) <= TWIN_THEN_GAP:
            return five
    return math.floor((a + b) / 2 + 0.5)


def _digest(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def _row(key: str, t: Trajectory) -> dict[str, Any]:
    return {
        "key": key,
        "label": t.label,
        "then_percent": t.then_percent,
        "now_percent": t.now_percent,
        "move": t.move,
        "text": f"{t.then_percent}% \u2192 {t.now_percent}%",
        "path": [[at.isoformat(), percent] for at, percent in t.path],
    }


def _compose(
    kind: str,
    lines: Sequence[Trajectory],
    clock: Clock,
    window: int,
    dealt_at: datetime | None = None,
) -> dict[str, Any]:
    """The card these lines make. ``lines`` start with the answer and end with the last mover.

    The same options can be dealt again later, with another answer. So the id has the moment at
    which the card was first dealt, and a refresh hands it on.
    """
    dealt_at = dealt_at or clock.as_of
    answer = lines[0]
    markets = {t.market_id for t in lines}
    worlds = {t.world for t in lines}
    pairing = (
        "same_field"
        if len(markets) == 1
        else "same_world" if len(worlds) == 1 else "cross_world"
    )
    ids = sorted(t.outcome_id for t in lines)
    digest = _digest(kind, window, clock.surface, dealt_at.isoformat(), *ids)
    card_id = f"{kind}-{window}d-{digest[:16]}"
    # The place of an option comes from ids alone, so it says nothing about the answer.
    dealt = sorted(lines, key=lambda t: _digest(card_id, t.outcome_id))
    keys = {t.outcome_id: "abcd"[place] for place, t in enumerate(dealt)}
    headed = kind == RISER and pairing == "same_field"

    if kind == TWINS:
        down = lines[1]
        around = _around(answer.then_percent, down.then_percent)
        prompt, context = (
            "Which one surged?",
            f"A week ago, both were around {around}%.",
        )
        headline = f"{answer.label} surged."
        detail = (
            f"{answer.label} went from {answer.then_percent}% to {answer.now_percent}% in {window} days. "
            f"{down.label} went from {down.then_percent}% to {down.now_percent}%."
        )
    else:
        around = None
        prompt = f"Whose chance climbed the most over the last {window} days?"
        named = answer.line.startswith("to ")
        context = (
            (f"Each is a contender {answer.line}." if named else answer.line)
            if headed
            else None
        )
        headline = f"{answer.label} climbed the most, up {answer.move} points."
        detail = f"{answer.label} went from {answer.then_percent}% to {answer.now_percent}% in {window} days."

    return {
        "kind": kind,
        "card_id": card_id,
        "surface": clock.surface,
        "window_days": window,
        "pairing": pairing,
        "dealt_at": dealt_at.isoformat(),
        "as_of": clock.as_of.isoformat(),
        "baseline_at": clock.baseline(window).isoformat(),
        "good_until": clock.good_until.isoformat(),
        "front": {
            "prompt": prompt,
            "context": context,
            "stamp": clock.stamp,
            # One contest over all the options is said once, above them.
            "options": [
                {
                    "key": keys[t.outcome_id],
                    "label": t.label,
                    "line": None if headed else t.line,
                }
                for t in dealt
            ],
        },
        "reveal": {
            "answer": keys[answer.outcome_id],
            "headline": headline,
            "detail": detail,
            "rows": [_row(keys[t.outcome_id], t) for t in lines],
        },
        "evidence": {
            "baseline_percent": around,
            "options": [
                {
                    "key": keys[t.outcome_id],
                    "market_id": t.market_id,
                    "outcome_id": t.outcome_id,
                    "source": t.source,
                    "then_at": t.then_at.isoformat(),
                    "now_at": t.now_at.isoformat(),
                    "then_probability": round(t.then_probability, 6),
                    "now_probability": round(t.now_probability, 6),
                    "source_then": round(t.source_then, 6),
                    "source_now": round(t.source_now, 6),
                }
                for t in dealt
            ],
        },
    }


# --- the validator's reading: the raw rows --------------------------------------------------


def _when(value: Any) -> datetime | None:
    try:
        return utc(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None


def _prove(
    history: MarketHistory,
    board: _Board,
    claim: Mapping[str, Any],
    path: Any,
    clock: Clock,
    window: int,
) -> Trajectory | str:
    """One option read again from the raw rows, at the moments the card says it was read."""
    oid = claim.get("outcome_id")
    outcome = next((o for o in board.view.outcomes if int(o.id) == oid), None)
    if outcome is None:
        return "option_missing"
    if fault := _state_fault(outcome, board):
        return fault
    own, baseline = board.rows.get(oid, []), clock.baseline(window)
    if fault := _evidence_fault(board, oid, clock, window):
        return fault
    ends = []
    for instant, said in (
        (baseline, _when(claim.get("then_at"))),
        (clock.as_of, _when(claim.get("now_at"))),
    ):
        # The page can redraw this contender when a sibling moves, so the card may name a later
        # moment than the contender's own last reading. It may never name an earlier price.
        if said is None or not instant - END_AGE <= said <= instant:
            return "instant_not_near_the_end"
        if _source_price(own, said) != _source_price(own, instant):
            return "an_older_price_than_the_last"
        ends.append(said)
    # When a price was really seen: from when until when.
    readings = [(r.at, min(r.seen, clock.as_of)) for r in readings_of(own)]
    prices = [(r.captured_at, float(r.probability)) for r in own]
    for instant, start, end, fault in (
        (baseline, baseline - STEADY_SPAN, baseline + STEADY_SPAN, "unsteady_then"),
        (clock.as_of, clock.as_of - STEADY_SPAN, clock.as_of, "unsteady_now"),
    ):
        near = [
            last - first for first, last in readings if first <= end and last >= start
        ]
        if len(near) < STEADY_READINGS and max(near, default=_NO_TIME) < STEADY_SPAN:
            return fault
        if not _stood(prices, _source_price(own, instant), start, end):
            return fault
    reached = ends[0]
    for first, last in readings:
        if first <= reached:
            reached = max(reached, last)
        elif first <= ends[1]:
            if first - reached > LONGEST_SILENCE[window]:
                return "gap_in_history"
            reached = last
    printed = _at_both_ends(board, int(outcome.id), clock, window)
    if isinstance(printed, str):
        return printed
    then, now = printed
    source_then, source_now = _source_price(own, ends[0]), _source_price(own, ends[1])
    if fault := _ends_fault(then[1], now[1], (source_now - source_then) * 100):
        return fault

    days: list[tuple[datetime, int]] = []
    for point in path[1:-1] if isinstance(path, list) else ():
        at = _when(point[0]) if isinstance(point, list) and point else None
        if at is None or not (days[-1][0] if days else ends[0]) < at < ends[1]:
            return "path_outside_the_window"
        share = _on_its_page(board, int(outcome.id), at)
        if isinstance(share, str):
            return share
        days.append((at, share[1]))
    return Trajectory(
        market_id=int(history.market.id),
        outcome_id=int(outcome.id),
        label=board.names[int(outcome.id)],
        line=str(_line_for(str(history.market.name or ""))),
        world=world_of(history.market),
        field_size=len(board.names),
        window_days=window,
        then_at=ends[0],
        now_at=ends[1],
        then_probability=then[0],
        now_probability=now[0],
        then_percent=then[1],
        now_percent=now[1],
        source_then=source_then,
        source_now=source_now,
        path=((ends[0], then[1]), *days, (ends[1], now[1])),
        source=str(history.market.source or ""),
        rivals=frozenset(listing_key(n) for n in board.names.values()),
    )


def _left_out(
    board: _Board, answer: Trajectory, dealt: set[int], clock: Clock, window: int
) -> bool:
    """Whether a contender of the same field that is not on the card climbed as much."""
    for outcome in board.view.outcomes:
        oid = int(outcome.id)
        if oid in dealt:
            continue
        now = [percent for _, percent in _shares(board, oid, clock.as_of)]
        then = [percent for _, percent in _shares(board, oid, clock.baseline(window))]
        if now and answer.move - (max(now) - min(then, default=0)) < RISER_MARGIN:
            return True
    return False


def _differences(said: Any, true: Any, at: str = "") -> list[str]:
    """Each place where a card does not say what the recorded prices make it say."""
    if isinstance(true, dict) and isinstance(said, dict):
        keys = list(dict.fromkeys((*true, *said)))
        return [
            d
            for k in keys
            for d in _differences(
                said.get(k, _MISSING), true.get(k, _MISSING), f"{at}.{k}"
            )
        ]
    if isinstance(true, list) and isinstance(said, list) and len(true) == len(said):
        return [
            d
            for i, pair in enumerate(zip(said, true))
            for d in _differences(*pair, f"{at}.{i}")
        ]
    if isinstance(true, float) and isinstance(said, float):
        return [] if math.isclose(said, true, abs_tol=1e-4) else [f"differs{at}"]
    return [] if type(said) is type(true) and said == true else [f"differs{at}"]


_MISSING = object()


def _printed(card: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Every line a player can read, with its place on the card."""
    front, reveal = card["front"], card["reveal"]
    lines = [
        ("prompt", front["prompt"]),
        ("context", front["context"]),
        ("stamp", front["stamp"]),
    ]
    for option in front["options"]:
        lines += [("label", option["label"]), ("line", option["line"])]
    lines += [("headline", reveal["headline"]), ("detail", reveal["detail"])]
    lines += [("text", row["text"]) for row in reveal["rows"]]
    return [(place, text) for place, text in lines if text is not None]


def _words_fault(card: Mapping[str, Any]) -> str | None:
    for place, text in _printed(card):
        if fault := _copy_fault(text):
            return f"copy_{fault}"
        if ("?" in text) != (place == "prompt"):
            return "copy_question_mark"
        if re.search("[\u2013\u2014]", text):
            return "copy_dash"
    return None


def card_faults(
    card: Mapping[str, Any], histories: Iterable[MarketHistory], clock: Clock
) -> list[str]:
    """Every way a card is not what the recorded prices say. An empty list is a true card.

    Nothing on the card is trusted. The evidence names the outcomes and the moments, and each
    number, name and sentence is worked out again from the rows.
    """
    by_id = {int(h.market.id): h for h in histories}
    try:
        kind, window = card["kind"], card["window_days"]
        known = window in WINDOWS.get(kind, ())
        dealt_at = utc(datetime.fromisoformat(card["dealt_at"]))
        # A Daily card is dealt at its midnight, and a Rodeo card at some refresh until now.
        in_time = (
            dealt_at == clock.as_of
            if clock.surface == "daily"
            else dealt_at <= clock.as_of
        )
        paths = {row["key"]: row["path"] for row in card["reveal"]["rows"]}
        claims = [
            (dict(o), by_id.get(o["market_id"]), paths.get(o["key"]))
            for o in card["evidence"]["options"]
        ]
    except (KeyError, TypeError, ValueError):
        return ["malformed_card"]
    if not known:
        return ["kind_or_window_unknown"]
    if not in_time:
        return ["dealt_at_another_time"]
    boards: dict[int, _Board] = {}
    proved: list[Trajectory] = []
    unproved: dict[str, None] = {}
    for claim, history, path in claims:
        if history is None:
            return ["market_missing"]
        market_id = int(history.market.id)
        if market_id not in boards:
            fault = _market_fault(history, clock, window)
            if fault is None:
                boards[market_id] = _board(history, clock, window)
                fault = _field_fault(history, boards[market_id], clock, window)
            if fault:
                return [fault]
        line = _prove(history, boards[market_id], claim, path, clock, window)
        if isinstance(line, str):
            unproved[line] = None
        else:
            proved.append(line)
    if unproved:
        return list(unproved)

    proved = _by_climb(proved)
    fault = (
        riser_fault(proved)
        if kind == RISER
        else "two_options_needed" if len(proved) != 2 else twin_fault(*proved)
    )
    if fault:
        return [fault]
    if kind == RISER and len(boards) == 1:
        board = boards[proved[0].market_id]
        if _left_out(board, proved[0], {t.outcome_id for t in proved}, clock, window):
            return ["bigger_climb_left_out"]
    true = _compose(kind, proved, clock, window, dealt_at)
    words = _words_fault(true)
    return _differences(card, true) + ([words] if words else [])


# --- the generator -----------------------------------------------------------------------------


def _on_it(card: Iterable[Trajectory], lines: Iterable[Trajectory]) -> set[int]:
    """Who of these is on a card, also under the short or the whole name of another venue."""
    return {
        t.outcome_id
        for t in lines
        if any(t is other or _one_inside_other(t.key, other.key) for other in card)
    }


def _twin_pairs(lines: Sequence[Trajectory]) -> list[list[Trajectory]]:
    """Each contender once, the widest partings first."""
    ups = [t for t in lines if t.climb >= TWIN_RISE - _EPS]
    downs = [t for t in lines if t.fall >= TWIN_FALL - _EPS]
    pairs = [(up, down) for up in ups for down in downs if twin_fault(up, down) is None]
    pairs.sort(
        key=lambda p: (
            p[1].now_percent - p[0].now_percent,
            abs(p[0].then_percent - p[1].then_percent),
            p[0].outcome_id,
            p[1].outcome_id,
        )
    )
    used: set[int] = set()
    chosen = []
    for pair in pairs:
        if used.isdisjoint(t.outcome_id for t in pair):
            used |= _on_it(pair, lines)
            chosen.append([*pair])
    return chosen


def _nearest(answer: Trajectory, others: Iterable[Trajectory]) -> list[Trajectory]:
    """The contenders who started closest to the answer. Where each went plays no part."""
    return sorted(
        others, key=lambda t: (abs(t.then_percent - answer.then_percent), t.outcome_id)
    )


def _field_riser(lines: Sequence[Trajectory]) -> list[Trajectory] | str:
    """The one card a field can make: its clear biggest climber among its nearest peers."""
    if len(lines) < RISER_MIN_OPTIONS:
        return "too_few_options"
    answer, *rest = _by_climb(lines)
    chosen = [answer, *_nearest(answer, rest)[: RISER_MAX_OPTIONS - 1]]
    while len(chosen) > RISER_MIN_OPTIONS and riser_fault(chosen) == "not_comparable":
        chosen.pop()
    return riser_fault(chosen) or _by_climb(chosen)


def _gathered_risers(lines: Sequence[Trajectory]) -> list[list[Trajectory]]:
    """Cards across the contests of one world: one contender from each, no contest twice."""
    left = _by_climb(lines)
    chosen = []
    while left and left[0].climb >= RISER_CLIMB - _EPS:
        answer = left.pop(0)
        picked = [answer]
        for peer in _nearest(answer, left):
            clear = (
                min(answer.move - peer.move, answer.exact_move - peer.exact_move)
                >= RISER_MARGIN - _EPS
            )
            if (
                clear
                and peer.market_id not in {t.market_id for t in picked}
                and abs(peer.then_percent - answer.then_percent)
                <= RISER_THEN_SPREAD // 2
                and not any(_one_story(peer, t) for t in picked)
            ):
                picked.append(peer)
                if len(picked) == RISER_MAX_OPTIONS:
                    break
        if riser_fault(picked) is None:
            chosen.append(_by_climb(picked))
            used = _on_it(picked, left)
            left = [t for t in left if t.outcome_id not in used]
    return chosen


def _risers(fields: Sequence[_Field], refusals: Counter[str]) -> list[list[Trajectory]]:
    chosen: list[list[Trajectory]] = []
    used: set[int] = set()
    singles = []
    for found in fields:
        card = _field_riser(found.lines)
        if isinstance(card, str):
            refusals[card] += 1
        else:
            singles.append(card)
    lines = [t for found in fields for t in found.lines]
    for card in sorted(singles, key=lambda c: (-c[0].move, c[0].outcome_id)):
        if used.isdisjoint(t.outcome_id for t in card):
            used |= _on_it(card, lines)
            chosen.append(card)
    for world in sorted({found.world for found in fields if found.world}):
        left = [t for t in lines if t.world == world and t.outcome_id not in used]
        chosen += _gathered_risers(left)
    return chosen


def movement_cards(
    histories: Iterable[MarketHistory],
    clock: Clock,
    *,
    kinds: Sequence[str] = (TWINS, RISER),
    windows: Sequence[int] = (7, 30),
) -> Run:
    """Every card these histories make at this instant, and why the rest made none."""
    histories = list(histories)
    refusals: Counter[str] = Counter()
    cards: list[dict[str, Any]] = []
    for window in windows:
        fields = []
        for history in histories:
            found = _read_safely(history, clock, window)
            refusals.update([found.fault] if found.fault else found.refused.values())
            if not found.fault:
                fields.append(found)
                if found.world is None:
                    refusals["world_unknown"] += 1
        proposed: list[tuple[str, list[Trajectory]]] = []
        if TWINS in kinds and window in WINDOWS[TWINS]:
            proposed += [
                (TWINS, pair)
                for pair in _twin_pairs([t for f in fields for t in f.lines])
            ]
        if RISER in kinds and window in WINDOWS[RISER]:
            proposed += [(RISER, card) for card in _risers(fields, refusals)]
        for kind, lines in proposed:
            card = _compose(kind, lines, clock, window)
            wanted = {t.market_id for t in lines}
            faults = card_faults(
                card, [h for h in histories if int(h.market.id) in wanted], clock
            )
            if faults:
                refusals[f"not_proved:{faults[0]}"] += 1
            else:
                cards.append(card)
    return Run(tuple(cards), refusals)


def refresh_card(
    card: Mapping[str, Any], histories: Iterable[MarketHistory], clock: Clock
) -> tuple[dict[str, Any] | None, str | None]:
    """A Rodeo card read again at a later refresh: the card, or why it has to be retired.

    Both ends move with the clock, so "a week ago" stays a week ago. The id stays with the
    card. One whose answer changed is retired, as a player may have seen the old one.
    """
    if card["surface"] != "rodeo" or clock.surface != "rodeo":
        raise ValueError("a Daily card is frozen with its day")
    kind, window = card["kind"], card["window_days"]
    by_id = {int(h.market.id): h for h in histories}
    options = card["evidence"]["options"]
    wanted = {option["market_id"] for option in options}
    if not wanted <= by_id.keys():
        return None, "market_missing"
    fields = {i: _read_safely(by_id[i], clock, window) for i in wanted}
    lines: dict[str, Trajectory] = {}
    for option in options:
        found, oid = fields[option["market_id"]], option["outcome_id"]
        line = next((t for t in found.lines if t.outcome_id == oid), None)
        if line is None:
            return None, found.why_not(oid)
        lines[option["key"]] = line
    was = lines[card["reveal"]["answer"]]
    ordered = _by_climb(lines.values())
    if kind == TWINS:
        other = next(t for t in lines.values() if t is not was)
        fault = twin_fault(was, other)
        if fault and twin_fault(other, was) is None:
            fault = "answer_changed"
        ordered = [was, other]
    else:
        fault = riser_fault(ordered) or (
            "answer_changed" if ordered[0] is not was else None
        )
    if fault:
        return None, fault
    fresh = _compose(kind, ordered, clock, window, _when(card["dealt_at"]))
    faults = card_faults(fresh, by_id.values(), clock)
    return (None, faults[0]) if faults else (fresh, None)
