"""Recorded prices in one private file, and the state of every market at any instant in it.

The stager for Discover's movement cards and the replay of the movement game cards both ask
what was known at a past instant. This is the one place that answers. Offline: it reads a file
and builds an in-memory database. It opens no network connection and no server.

Nothing in this repository writes such a file from real prices: that takes a read of the app's
own snapshots, or of the venues' public price histories, and is done outside of it. ``--synthetic``
gives both tools an invented one. The file is one JSON document, ``movement-history/v1``:

  origin       ``app_snapshots``, ``venue_public_history`` or ``synthetic``
  exported_at  when the recording stopped
  markets      one object per market, with its outcomes. Everything that changes is a list of
               dated readings: ``readings`` per source as ``[second, probability, bid, ask,
               last trade]``, ``volume_24h`` and ``volume`` as ``[second, amount]``
  events       the games a market is linked to

``as_of(history, at)`` is the state at ``at`` and nothing later: no later price, listing, result
or volume. A market that settled later is open, and nobody in it has won.

The ids of the outcomes are in the order in which the app stored them, those of one poll next to
each other and later ones more than 1,000 away. The cards tell by them who was added later. The app
keeps no date of a listing, so ``listed_at`` is the venue's own, or null.

``metadata`` has no readings. It is one copy, from the end of the recording, so a key that names a
later time at any depth is left out. A planned date goes the same way, because it looks like a
stamp. A word without a time stays: a result belongs in ``settled_at`` and ``won``, not there.

The names, ``topic``, ``league``, ``sport``, ``resolution_date`` and the start of a game are one
copy too. A market that ended early may carry its real end, and is then left out on its last day as
one that closes too soon, although nobody knew it that morning.
"""

from __future__ import annotations

import json
import os
import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from typing import Annotated, Any, Literal
from unittest import mock

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from sqlalchemy import create_engine, insert, null
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
)
from app.services.database import Base
from app.utils.biggest_movers import is_settled_elsewhere
from app.utils.container_member_rendered_percent import (
    _PROBABILITY_AGREEMENT_TOLERANCE,
    _normalize_member_external_id,
    member_yes_rendered_percent,
)
from app.utils.discover_llm_view import (
    CU_V2_SCHEMA_VERSION,
    DISCOVER_LLM_METADATA_KEY,
)
from app.utils.folded_futures_snapshots import FoldedSnapshotPoint
from app.utils.futures_liveness import SETTLEMENT_SOURCE
from app.utils.guess_movement_card_kinds import MarketHistory
from app.utils.movement_readings import ONE_SOURCE, same_words
from app.utils.odds_math import devig_consensus
from app.utils.withheld_trades_cache import WITHHELD_TRADES_CACHE_ENV

SCHEMA = "movement-history/v1"
#: The longest window of any card, with the widest tolerance around its start.
LOOKBACK = timedelta(days=34)


class BadHistory(ValueError):
    """The file is not one clear recording, so nothing may be said from it."""


class InsideARepository(ValueError):
    """A private file may not be written where it could be committed."""


# --- the file ----------------------------------------------------------------------------

Chance = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Second = Annotated[int, Field(gt=0)]
Reading = tuple[Second, Chance | None, Chance | None, Chance | None, Chance | None]
Amount = tuple[Second, Annotated[float, Field(ge=0, allow_inf_nan=False)]]


def _in_order(rows: Sequence[tuple], what: str) -> None:
    if any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
        raise ValueError(f"{what} are not in the order of time")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class OutcomeRecord(_Strict):
    id: int
    external_id: str
    name: str
    listed_at: AwareDatetime | None
    decided_at: AwareDatetime | None
    won: bool | None
    readings: dict[str, list[Reading]]
    volume_24h: list[Amount]
    team_id: int | None = None

    @model_validator(mode="after")
    def _clear(self) -> OutcomeRecord:
        if (self.won is None) != (self.decided_at is None):
            raise ValueError("a result needs its time, and a time its result")
        for source, rows in self.readings.items():
            _in_order(rows, f"readings of {source}")
        _in_order(self.volume_24h, "volumes")
        return self


class MarketRecord(_Strict):
    id: int
    source: str
    external_id: str
    name: str
    category: str
    #: Of its Content Understanding profile. Without one the category says what it is about.
    topic: str | None
    league: str | None
    group_id: str | None
    group_type: str | None
    event_id: int | None
    mutually_exclusive: bool
    created_at: AwareDatetime
    settled_at: AwareDatetime | None
    resolution_date: AwareDatetime | None
    volume: list[Amount]
    outcomes: list[OutcomeRecord]
    canonical_market_key: str | None = None
    market_type: str | None = None
    sport: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _clear(self) -> MarketRecord:
        _in_order(self.volume, "volumes")
        return self


class EventRecord(_Strict):
    id: int
    name: str
    commence_time: AwareDatetime
    completed_at: AwareDatetime | None
    home_team: str
    away_team: str
    home_score: int | None
    away_score: int | None
    home_team_id: int | None = None
    away_team_id: int | None = None


class History(_Strict):
    schema_name: Literal["movement-history/v1"] = Field(alias="schema")
    origin: Literal["app_snapshots", "venue_public_history", "synthetic"]
    exported_at: AwareDatetime
    markets: list[MarketRecord]
    events: list[EventRecord]

    @model_validator(mode="after")
    def _one_recording(self) -> History:
        outcomes = [o for m in self.markets for o in m.outcomes]
        for what, rows in (
            ("market", self.markets),
            ("outcome", outcomes),
            ("event", self.events),
        ):
            ids = [row.id for row in rows]
            if len(ids) != len(set(ids)):
                raise ValueError(f"one {what} is given twice")
        if {m.event_id for m in self.markets} - {None} - {e.id for e in self.events}:
            raise ValueError("a market is linked to a game that the file does not hold")
        stop = self.exported_at.timestamp()
        if any(
            rows and rows[-1][0] > stop
            for o in outcomes
            for rows in o.readings.values()
        ):
            raise ValueError("a price is later than the end of the recording")
        return self

    def first_reading(self) -> float:
        """When the oldest price was stored, in Unix seconds. Of no price at all: never."""
        return min(
            (
                next((r[0] for r in rows if r[1] is not None), float("inf"))
                for m in self.markets
                for o in m.outcomes
                for rows in o.readings.values()
            ),
            default=float("inf"),
        )


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise BadHistory("a key is given twice")
    return found


def _no_constant(text: str) -> None:
    raise BadHistory(f"{text} is not a number")


def parse(text: str) -> History:
    """The recording in ``text``, or ``BadHistory``. A later key never silently wins."""
    try:
        json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
        return History.model_validate_json(text)
    except BadHistory:
        raise
    except (ValidationError, ValueError, RecursionError) as error:
        raise BadHistory(f"not a {SCHEMA} file") from error


def read(path: str | Path) -> str:
    """The file as it is written, byte for byte. A pipe can be read only once."""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BadHistory("the file cannot be read") from error


def load(path: str | Path) -> History:
    return parse(read(path))


# --- the state at an instant -------------------------------------------------------------------


def _at(second: int) -> datetime:
    return datetime.fromtimestamp(second, tz=timezone.utc)


def _until(rows: Sequence[tuple], at: datetime) -> Sequence[tuple]:
    return rows[: bisect_right(rows, at.timestamp(), key=lambda r: r[0])]


def _by(moment: datetime | None, at: datetime) -> bool:
    return moment is not None and moment <= at


#: A day or a time, as the app and the venues write it inside any text.
_WRITTEN_TIME = re.compile(
    r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d(?::?\d\d)?)?)?"
)


def _names_later(value: Any, at: datetime) -> bool:
    """Whether a time after ``at`` is written in ``value``, at any depth.

    The app writes UTC without saying so. A bare day lasts until its end. A time that no clock
    shows is not known to be earlier.
    """
    for text in _WRITTEN_TIME.findall(json.dumps(value)):
        try:
            moment = datetime.fromisoformat(text if ":" in text else f"{text}T23:59:59")
        except ValueError:
            return True
        if (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)) > at:
            return True
    return False


def _stands_since(readings: Iterable[tuple]) -> datetime | None:
    """When the last price was first read, in the unbroken run that ends with it.

    No price counts as one, so this is also when a price went away. The column keeps six decimals.
    """
    runs = groupby(readings, key=lambda r: None if r[1] is None else round(r[1], 6))
    first = [next(run)[0] for _, run in runs]
    return _at(first[-1]) if first else None


def _averages(record: MarketRecord, at: datetime) -> dict[int, list[tuple]] | None:
    """What each poll of the sportsbooks wrote on the outcomes' own rows, or ``None`` for a venue.

    The price rows have each book's own price. The outcome has the mean of them without their
    margins (``app.tasks.futures._aggregate_futures_outcomes``). One that all books dropped keeps
    its last mean here, which the app takes away after a day.
    """
    if record.source in ONE_SOURCE:
        return None
    polls: dict[int, dict[str, dict[Any, float]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for one in record.outcomes:
        for book, rows in one.readings.items():
            for second, price, *_ in _until(rows, at):
                if price is not None:
                    polls[second][book][one.id] = price
    written: dict[int, list[tuple]] = defaultdict(list)
    for second in sorted(polls):
        for outcome_id, price in devig_consensus(polls[second]).items():
            written[outcome_id].append((second, price, None, None, None))
    return written


def _outcome(
    record: OutcomeRecord, at: datetime, averages: dict[int, list[tuple]] | None
) -> tuple[FuturesOutcome, list[FoldedSnapshotPoint]] | None:
    """One outcome and its price rows, or ``None`` before it was listed."""
    past = {source: _until(rows, at) for source, rows in record.readings.items()}
    merged = (
        sorted((r for rows in past.values() for r in rows), key=lambda r: r[0])
        if averages is None
        else averages.get(record.id, [])
    )
    if record.listed_at > at if record.listed_at is not None else not merged:
        return None
    last = merged[-1] if merged else None
    before = merged[-2] if len(merged) > 1 else None
    traded = _until(record.volume_24h, at)
    decided = _by(record.decided_at, at)
    outcome = FuturesOutcome(
        id=record.id,
        external_id=record.external_id,
        name=record.name,
        team_id=record.team_id,
        current_probability=last[1] if last else None,
        current_yes_bid=last[2] if last else None,
        current_yes_ask=last[3] if last else None,
        # The app's polls date an answer's first price, not the answer.
        opening_captured_at=next((_at(r[0]) for r in merged if r[1] is not None), None),
        last_updated=_at(last[0]) if last else record.listed_at,
        price_changed_at=_stands_since(merged),
        # The poll stores the change since its previous write in this column, and none beside no price.
        probability_change_24h=(
            round(last[1] - before[1], 6)
            if before and None not in (last[1], before[1])
            else None
        ),
        is_winner=record.won if decided else None,
        resolution_source=SETTLEMENT_SOURCE if decided else None,
        volume_24h=traded[-1][1] if traded else None,
        volume_24h_at=_at(traded[-1][0]) if traded else None,
    )
    floor = (at - LOOKBACK).timestamp()
    priced = {
        source: [r for r in readings if r[1] is not None]
        for source, readings in past.items()
    }
    rows = [
        FoldedSnapshotPoint(
            id=0,
            outcome_id=record.id,
            bookmaker=source,
            probability=probability,
            captured_at=_at(second),
            yes_bid=bid,
            yes_ask=ask,
            last_price=trade,
        )
        for source, readings in priced.items()
        # Those of the last weeks, and the one before them.
        for second, probability, bid, ask, trade in readings[
            max(sum(r[0] < floor for r in readings) - 1, 0) :
        ]
    ]
    return outcome, rows


def _event(record: EventRecord, at: datetime) -> dict[str, Any]:
    over = _by(record.completed_at, at)
    return {
        "id": record.id,
        "name": record.name,
        "status": (
            "completed"
            if over
            else "live" if record.commence_time <= at else "scheduled"
        ),
        "commence_time": record.commence_time,
        "completed_at": record.completed_at if over else None,
        "home_team_name": record.home_team,
        "away_team_name": record.away_team,
        "home_team_id": record.home_team_id,
        "away_team_id": record.away_team_id,
        "home_score": record.home_score if over else None,
        "away_score": record.away_score if over else None,
    }


def _own_pages(markets: Sequence[FuturesMarket]) -> dict[int, frozenset[int]]:
    """By list, the answers that have a yes-or-no page to themselves, whose percent the list prints.

    The rule of ``load_board_member_rendered_percents``, which reads it from a database.
    """
    pages: dict[tuple[str, str], float] = {}
    for market in markets:
        page = _normalize_member_external_id(market.external_id)
        if (
            market.market_type == "container_member"
            and market.status == "open"
            and market.group_id
            and page
        ):
            sides = {
                o.name.strip().lower(): o.current_probability for o in market.outcomes
            }
            if (
                member_yes_rendered_percent(sides.get("yes"), sides.get("no"))
                is not None
            ):
                pages[market.group_id, page] = sides["yes"]
    found = {}
    for market in markets:
        if market.market_type == "field" and not market.mutually_exclusive:
            found[market.id] = frozenset(
                o.id
                for o in market.outcomes
                if (
                    yes := pages.get(
                        (market.group_id, _normalize_member_external_id(o.external_id))
                    )
                )
                is not None
                and o.current_probability is not None
                and abs(o.current_probability - yes) < _PROBABILITY_AGREEMENT_TOLERANCE
            )
    return found


def _settled_elsewhere(
    markets: Sequence[FuturesMarket], at: datetime
) -> dict[int, frozenset[int]]:
    """By market, the answers that another venue had decided. ``copies_elsewhere`` asks a database."""
    titles: dict[str, list[FuturesMarket]] = defaultdict(list)
    for market in markets:
        titles[same_words(market.name)].append(market)
    found = {}
    for twins in titles.values():
        if len({market.source for market in twins}) < 2:
            continue
        copies = [
            {
                "source": market.source,
                "name": market.name,
                "status": market.status,
                "settled_at": market.settled_at,
                "resolution_date": market.resolution_date,
                "event_id": market.event_id,
                "mutually_exclusive": market.mutually_exclusive,
                "market_metadata": market.market_metadata,
                "outcomes": [
                    {
                        "name": o.name,
                        "is_winner": o.is_winner,
                        "resolution_source": o.resolution_source,
                    }
                    for o in market.outcomes
                ],
            }
            for market in twins
        ]
        for market in twins:
            found[market.id] = frozenset(
                o.id
                for o in market.outcomes
                if is_settled_elsewhere(market, market.event_id, o.name, copies, at)
            )
    return found


def _profile(topic: str | None) -> dict[str, Any]:
    """What Content Understanding stored with a market, as far as a recording tells it."""
    if topic is None:
        return {}
    return {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": CU_V2_SCHEMA_VERSION,
            "topic": topic,
        }
    }


def as_of(history: History, at: datetime) -> list[MarketHistory]:
    """Every market that was listed at ``at``, as it stood then, with the rows behind it."""
    events = {e.id: _event(e, at) for e in history.events}
    states = []
    row_id = 0
    for record in history.markets:
        if record.created_at > at:
            continue
        outcomes, rows = [], []
        averages = _averages(record, at)
        for one in record.outcomes:
            if (known := _outcome(one, at, averages)) is not None:
                outcomes.append(known[0])
                rows += known[1]
        for row in rows:
            row_id += 1
            row.id = row_id
        settled = _by(record.settled_at, at)
        total = _until(record.volume, at)
        changes = [
            abs(o.probability_change_24h)
            for o in outcomes
            if o.probability_change_24h is not None
        ]
        days = [o.volume_24h for o in outcomes if o.volume_24h is not None]
        market = FuturesMarket(
            id=record.id,
            source=record.source,
            external_id=record.external_id,
            name=record.name,
            category=record.category,
            llm_sport_category=record.sport,
            llm_league=record.league,
            market_type=record.market_type,
            canonical_market_key=record.canonical_market_key,
            market_metadata={
                **_profile(record.topic),
                **{
                    k: v
                    for k, v in record.metadata.items()
                    if not _names_later([k, v], at)
                },
            },
            mutually_exclusive=record.mutually_exclusive,
            status="resolved" if settled else "open",
            settled_at=record.settled_at if settled else None,
            resolution_date=record.resolution_date,
            created_at=record.created_at,
            updated_at=max(
                (o.last_updated for o in outcomes if o.last_updated),
                default=record.created_at,
            ),
            group_id=record.group_id,
            group_type=record.group_type,
            event_id=record.event_id,
            volume=int(total[-1][1]) if total else None,
            volume_24h=int(sum(days)) if days else None,
            max_movement_24h=max(changes, default=None),
            outcomes=outcomes,
        )
        states.append(
            MarketHistory(
                market=market,
                rows=tuple(rows),
                linked_event=(
                    events.get(record.event_id) if record.event_id is not None else None
                ),
            )
        )
    markets = [state.market for state in states]
    own, elsewhere = _own_pages(markets), _settled_elsewhere(markets, at)
    return [
        replace(
            state,
            own_pages=own.get(state.market.id, frozenset()),
            settled_elsewhere=elsewhere.get(state.market.id, frozenset()),
        )
        for state in states
    ]


# --- the same state as a database, for the app's own queries ------------------------------------


@compiles(JSONB, "sqlite")
def _jsonb(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


class OfflineSession(AsyncSession):
    """The app's async queries over one in-memory database. No driver and no server.

    ``execute`` is all that the movement cards' own reads need.
    """

    def __init__(self, sync: Session) -> None:
        self._offline = sync

    async def execute(self, statement: Any, params: Any = None) -> Any:
        return self._offline.execute(statement, params)


class _AnyDatetime(type(datetime)):
    """The page also asks ``isinstance(value, datetime)``, and a stored time is no ``Clock``.

    ``scripts/timebomb_confirm.py`` puts a ``datetime`` of its own in place, which has a metaclass.
    """

    def __instancecheck__(self, value: Any) -> bool:
        return isinstance(value, datetime)


@contextmanager
def page_clock(at: datetime) -> Iterator[None]:
    """The market page reads the clock to drop the dated options that have passed. Set it."""
    from app.routes import futures

    class Clock(datetime, metaclass=_AnyDatetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return at.astimezone(tz)

    with mock.patch.object(futures, "datetime", Clock):
        yield


@asynccontextmanager
async def offline_database(
    rows: Iterable[Any], readings: Sequence[dict[str, Any]] = ()
) -> AsyncIterator[OfflineSession]:
    """An in-memory database that holds these rows and price readings, and nothing else."""
    rows = list(rows)
    # Left empty, the column's default would call an answer that nobody has graded a loser.
    ungraded = [
        o
        for row in rows
        if isinstance(row, FuturesMarket)
        for o in row.outcomes
        if o.is_winner is None
    ]
    for outcome in ungraded:
        outcome.is_winner = null()
    engine = create_engine("sqlite:///:memory:")
    tables = [
        m.__table__
        for m in (Sport, Event, FuturesMarket, FuturesOutcome, FuturesOddsSnapshot)
    ]
    Base.metadata.create_all(engine, tables=tables)
    # The price screen keeps trades in Redis when it can, and the page of a division board asks it
    # for today's playoff grid. Nothing here may leave the process.
    no_cache = {WITHHELD_TRADES_CACHE_ENV: "0"}
    no_grid = mock.AsyncMock(return_value=None)
    with Session(engine, expire_on_commit=False) as sync, mock.patch.dict(
        os.environ, no_cache
    ), mock.patch("app.utils.grid_out_division_legs.read_cached_grid", no_grid):
        sync.add_all(rows)
        if readings:
            sync.execute(insert(FuturesOddsSnapshot), list(readings))
        sync.commit()
        sync.expunge_all()
        for outcome in ungraded:
            outcome.is_winner = None
        yield OfflineSession(sync)
    engine.dispose()


@asynccontextmanager
async def database(
    states: Iterable[MarketHistory], history: History, at: datetime
) -> AsyncIterator[OfflineSession]:
    """The same for the markets and games of a history, as they stood at ``at``."""
    rows: list[Any] = (
        [Sport(id=1, key="offline", name="Offline")] if history.events else []
    )
    for record in history.events:
        rows.append(
            Event(
                sport_id=1,
                **{k: v for k, v in _event(record, at).items() if k != "name"},
            )
        )
    readings: list[dict[str, Any]] = []
    for state in states:
        rows.append(state.market)
        readings += [
            {
                "id": r.id,
                "outcome_id": r.outcome_id,
                "bookmaker": r.bookmaker,
                "probability": r.probability,
                "captured_at": r.captured_at,
                "yes_bid": r.yes_bid,
                "yes_ask": r.yes_ask,
                "last_price": r.last_price,
                "reading_count": 1,
            }
            for r in state.rows
        ]
    async with offline_database(rows, readings) as db:
        yield db


# --- private files --------------------------------------------------------------------------------


def private_place(path: str | Path) -> Path:
    """Where ``write_private`` will put a new file, or the error that it will end in."""
    try:
        target = Path(path).expanduser()
    except RuntimeError as error:  # the home of somebody who is not here
        raise FileNotFoundError(path) from error
    folder = target.parent.resolve(strict=True)
    if any(os.path.lexists(place / ".git") for place in (folder, *folder.parents)):
        raise InsideARepository("choose a folder outside every git checkout")
    target = folder / target.name
    if os.path.lexists(target):
        raise FileExistsError(target)
    return target


def write_private(path: str | Path, payload: bytes) -> Path:
    """A new file that only its owner can read, never inside a git checkout or worktree.

    One that cannot be written to its end is not left behind.
    """
    target = private_place(path)
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(handle, "wb") as out:
            os.fchmod(handle, 0o600)
            if os.fstat(handle).st_mode & 0o077:
                raise PermissionError("this drive lets others read it")
            out.write(payload)
    except BaseException:
        target.unlink()
        raise
    return target


# --- a practice history: invented names, past dates ------------------------------------------------

PRACTICE_END = datetime(2025, 10, 1, 7, 0, tzinfo=timezone.utc)

#: Percent a month ago, a week ago, a day ago and at the end.
_PRACTICE: tuple[
    tuple[str, str, str, dict[str, tuple[float, float, float, float]]], ...
] = (
    (
        "2026 Pell Cup Winner",
        "sports",
        "Pell Cup",
        {
            "Harbor Seals": (12, 20, 38, 44),
            "Bayview Owls": (25, 21, 12, 9),
            "Cedar Bay Comets": (33, 30, 28, 27),
            "Port City Herons": (20, 19, 14, 13),
            "Willow Foxes": (10, 10, 8, 7),
        },
    ),
    (
        "2026 Larkspur Prize Winner",
        "entertainment",
        "Larkspur",
        {
            "The Quiet Orchard": (10, 22, 33, 41),
            "Paper Lanterns": (30, 20, 12, 8),
            "Salt and Cedar": (40, 38, 36, 33),
            "Night Ferry": (20, 20, 19, 18),
        },
    ),
    (
        "2026 Rowan Shield Winner",
        "sports",
        "Rowan Shield",
        {
            "Quarry Larks": (41, 33, 31, 22),
            "Ferry Wolves": (18, 24, 27, 39),
            "Marsh Kites": (21, 23, 22, 20),
            "Ridge Otters": (20, 20, 20, 19),
        },
    ),
    (
        "2026 Alder Trophy Winner",
        "sports",
        "Alder Trophy",
        {
            "Lowland Terns": (52, 46, 44, 30),
            "Upland Hares": (30, 34, 36, 49),
            "Delta Cranes": (18, 20, 20, 21),
        },
    ),
    (
        "2026 Juniper Medal Winner",
        "tech",
        "Juniper",
        {
            "Mara Quill": (20, 28, 31, 45),
            "Tomas Ilves": (44, 40, 38, 27),
            "Iris Calloway": (36, 32, 31, 28),
        },
    ),
    (
        "2026 Tamarack Open Winner",
        "sports",
        "Tamarack",
        {
            "Dana Whitlock": (4, 5, 7, 19),
            "Noor Haddad": (48, 47, 46, 38),
            "Kit Lindqvist": (48, 48, 47, 43),
        },
    ),
    (
        "2026 Hazel Bowl Winner",
        "sports",
        "Hazel Bowl",
        {
            "Calder City Foxes": (5, 6, 8, 21),
            "Ridgeport Bears": (50, 52, 51, 44),
            "Vale Herons": (45, 42, 41, 35),
        },
    ),
    (
        "2026 Birch Prize Winner",
        "entertainment",
        "Birch",
        {
            "Kestrel Choir": (6, 7, 9, 20),
            "The Long Jetty": (54, 53, 52, 46),
            "Copper Hill": (40, 40, 39, 34),
        },
    ),
    (
        "2026 Sorrel Cup Winner",
        "sports",
        "Sorrel Cup",
        {
            "Stone Harbor Gulls": (3, 4, 6, 17),
            "Fern Valley Elks": (57, 56, 55, 49),
            "Lantern Bay Crabs": (40, 40, 39, 34),
        },
    ),
)


def _practice_percent(path: tuple[float, float, float, float], hours_ago: int) -> float:
    """Flat for a good while around each of the four dates, and a straight line in between."""
    marks = [
        (40 * 24, 24 * 24, path[0]),
        (9 * 24, 6 * 24, path[1]),
        (34, 20, path[2]),
        (9, 0, path[3]),
    ]
    for (_, flat_to, value), (flat_from, _, following) in zip(marks, marks[1:]):
        if hours_ago >= flat_to:
            return value
        if hours_ago > flat_from:
            return following + (value - following) * (hours_ago - flat_from) / (
                flat_to - flat_from
            )
    return path[3]


def practice() -> dict[str, Any]:
    """An invented recording for ``--synthetic``: the same one every time."""
    markets = []
    for number, (title, topic, league, field) in enumerate(_PRACTICE, start=1):
        outcomes = []
        for place, (name, path) in enumerate(field.items(), start=1):
            readings = []
            for hours in range(36 * 24 + 1, 0, -2):
                p = round(_practice_percent(path, hours) / 100, 4)
                second = int((PRACTICE_END - timedelta(hours=hours)).timestamp())
                readings.append(
                    [second, p, round(p - 0.01, 4), round(p + 0.01, 4), round(p, 2)]
                )
            outcomes.append(
                {
                    "id": number * 100 + place,
                    "external_id": f"PRACTICE-{number}-{place}",
                    "name": name,
                    "listed_at": (PRACTICE_END - timedelta(days=80)).isoformat(),
                    "decided_at": None,
                    "won": None,
                    "readings": {"kalshi": readings},
                    "volume_24h": [
                        [int((PRACTICE_END - timedelta(hours=1)).timestamp()), 2500.0]
                    ],
                }
            )
        markets.append(
            {
                "id": number,
                "source": "kalshi",
                "external_id": f"PRACTICE-{number}",
                "name": title,
                "category": topic,
                "topic": topic,
                "league": league,
                "group_id": f"kalshi:PRACTICE-{number}",
                "group_type": "kalshi_event",
                "event_id": None,
                "mutually_exclusive": True,
                "created_at": (PRACTICE_END - timedelta(days=80)).isoformat(),
                "settled_at": None,
                "resolution_date": (PRACTICE_END + timedelta(days=60)).isoformat(),
                "volume": [
                    [int((PRACTICE_END - timedelta(days=36)).timestamp()), 50000.0]
                ],
                "outcomes": outcomes,
            }
        )
    return {
        "schema": SCHEMA,
        "origin": "synthetic",
        "exported_at": PRACTICE_END.isoformat(),
        "markets": markets,
        "events": [],
    }
