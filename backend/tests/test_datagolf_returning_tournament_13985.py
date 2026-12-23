"""#13985: a golf tournament that comes back next year gets its own markets.

DataGolf keeps one number for a PGA tournament for good, and our market id was built
from that number alone. So the second year found its id held by the finished first
year, both writers rightly refused to write on it, and the new year got nothing.

The fix gives a returning year a dated id (`datagolf:pga:14-2021:win`). That is only
safe if everything else can tell the two years apart, which is what this file holds:

* one parser reads both ids, and no other code may read the event part by hand;
* a schedule row finds the rows of its own year and never last year's;
* passes that match by a tournament's NAME take the year from the market's own dates;
* both writers mint the new year beside the old one and leave the old one alone;
* the finished page and the grid show the right year.

Every tournament, player and date here is made up, in 2020 and 2021 (2019 is only ever
"the year before"). Code that asks what time it is gets a frozen clock.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import select, text
from sqlalchemy.orm.attributes import set_committed_value

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import golf as golf_route
from app.routes import playoffs
from app.services import datagolf_api
from app.tasks import datagolf, redis_state
from app.tasks import kalshi as kalshi_task
from app.utils.datagolf_ids import datagolf_id, parse_datagolf_id, pick_edition
from app.utils.golf_event_format import datagolf_market_type
from app.utils.tournament_stages import get_datagolf_prefix
from tests.test_golf_finished_winner_from_readings import _AsyncShim, _sqlite_session

# `from app.tasks import backfill_winners` is the Celery task of that name.
winners = importlib.import_module("app.tasks.backfill_winners")

BACKEND = Path(__file__).resolve().parents[1]

PLAIN = "datagolf:pga:14:win"
DATED = "datagolf:pga:14-2021:win"

#: The made-up tournament, two years running. DataGolf calls it 14 both times.
NAME = "Harbor Point Invitational"
SLUG = "harbor-point-invitational"
TYPES = [market_type for market_type, _ in datagolf.MARKET_TYPES]


def _day(year: int, month: int, day: int, hour: int = 0) -> datetime:
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


FIRST_DAY = {2020: _day(2020, 4, 9), 2021: _day(2021, 4, 8)}


def _event(first_day: datetime | None, *, event_id="14", status="upcoming"):
    """A DataGolf schedule row."""
    last_day = first_day + timedelta(days=3) if first_day else None
    return datagolf_api.DataGolfTournament(
        event_id=event_id,
        event_name=NAME,
        course="Harbor Point",
        start_date=first_day and first_day.strftime("%Y-%m-%d"),
        end_date=last_day and last_day.strftime("%Y-%m-%d"),
        status=status,
        tour="pga",
    )


def _seed(
    session,
    external_id: str,
    first_day: datetime | None,
    field=(),
    *,
    source="datagolf",
    name=f"{NAME} - Winner",
    status="resolved",
    closes: datetime | None = None,
    created_at: datetime | None = None,
) -> FuturesMarket:
    """One stored market. ``field``: (player, probability, is_winner)."""
    market = FuturesMarket(
        source=source,
        external_id=external_id,
        name=name,
        category="championship",
        llm_sport_category="golf",
        status=status,
        mutually_exclusive=True,
        commence_time=first_day,
        resolution_date=closes or (first_day and first_day + timedelta(days=3)),
        market_metadata={"datagolf_event_id": "14"} if source == "datagolf" else {},
        created_at=created_at or first_day,
    )
    session.add(market)
    session.flush()
    for number, (player, probability, is_winner) in enumerate(field, 1):
        session.add(
            FuturesOutcome(
                market_id=market.id,
                external_id=f"dg_{number}",
                name=player,
                current_probability=probability,
                opening_probability=0.1,
                is_winner=is_winner,
                resolution_source="leaderboard" if is_winner is not None else None,
            )
        )
    session.commit()
    return market


class _Db(_AsyncShim):
    """The SQLite session, with the rest of what a task calls on one."""

    def add(self, row):
        self._s.add(row)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()

    async def __aenter__(self):
        self._s.expunge_all()  # a new session has nothing loaded
        return self

    async def __aexit__(self, *_exc):
        self._s.commit()
        return False


def _use(monkeypatch, module, db):
    monkeypatch.setattr(module, "get_task_session", lambda **_budget: db)


class _AnyDatetime(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


def _clock(monkeypatch, module, now: datetime) -> None:
    """``module`` believes it is ``now``."""

    class _Clock(datetime, metaclass=_AnyDatetime):
        def __new__(cls, *args, **kwargs):
            return datetime(*args, **kwargs)  # noqa: DTZ001

        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(module, "datetime", _Clock)


def _both_years(session, *, field_2021=(), status_2021="open") -> None:
    """2020 finished and graded under the plain ids; 2021 stored under the dated ones."""
    for market_type in TYPES:
        win = market_type == "win"
        _seed(
            session,
            datagolf_id("pga", "14", market_type),
            FIRST_DAY[2020],
            [("Ann Archer", 1.0, True), ("Ben Birdie", 0.0, False)] if win else (),
            name=f"{NAME} - {datagolf._market_label(market_type)}",
        )
        _seed(
            session,
            datagolf_id("pga", "14", market_type, 2021),
            FIRST_DAY[2021],
            field_2021 if win else (),
            name=f"{NAME} - {datagolf._market_label(market_type)}",
            status=status_2021,
        )


# ---------------------------------------------------------------------------
# One parser, both ids
# ---------------------------------------------------------------------------


class TestOneParserReadsBothIds:
    @pytest.mark.parametrize(
        "external_id, tour, event_id, year, market_type",
        [
            (PLAIN, "pga", "14", None, "win"),
            (DATED, "pga", "14", 2021, "win"),
            ("datagolf:opp:7-2021:make_cut", "opp", "7", 2021, "make_cut"),
            # The DP World Tour's own ids start with a year. That is not our dated form.
            ("datagolf:euro:2020140:top_5", "euro", "2020140", None, "top_5"),
            ("datagolf:euro:2020140-2021:top_5", "euro", "2020140", 2021, "top_5"),
        ],
    )
    def test_it_takes_an_id_apart_and_puts_it_back(
        self, external_id, tour, event_id, year, market_type
    ):
        assert parse_datagolf_id(external_id) == (tour, event_id, year, market_type)
        assert datagolf_id(tour, event_id, market_type, year) == external_id

    @pytest.mark.parametrize(
        "not_ours",
        [
            None,
            "",
            "datagolf",
            "datagolf:pga:14",
            "datagolf::14:win",
            "datagolf:pga::win",
            "datagolf:pga:14:",
            "datagolf:pga:14:win:extra",
            "kalshi:pga:14:win",
        ],
    )
    def test_anything_else_is_nothing(self, not_ours):
        assert parse_datagolf_id(not_ours) is None
        assert datagolf._event_id_of(not_ours) is None

    @pytest.mark.parametrize("event", ["14-21", "14-20210", "14-1999", "-2021"])
    def test_only_an_event_dash_four_digit_year_is_a_dated_id(self, event):
        assert parse_datagolf_id(f"datagolf:pga:{event}:win").year is None

    def test_every_reader_of_the_id_gets_the_same_answer_from_both(self):
        for external_id in (PLAIN, DATED):
            assert datagolf._event_id_of(external_id) == "14"
            assert datagolf_market_type(external_id) == "win"
        # An edition's prefix finds its own markets and cannot reach the other year.
        plain, dated = (parse_datagolf_id(x).prefix for x in (PLAIN, DATED))
        assert (plain, dated) == ("datagolf:pga:14:", "datagolf:pga:14-2021:")
        assert not DATED.startswith(plain) and not PLAIN.startswith(dated)
        assert get_datagolf_prefix(DATED) + ":" == dated

    def test_the_first_tee_is_read_under_datagolfs_own_event_id(self):
        """It is stored by the in-play poll under the id DataGolf sent, "14"."""
        teed_off = _day(2021, 4, 8, 12)
        redis = SimpleNamespace(
            get=lambda key: (teed_off.isoformat() if key.endswith(":pga:14") else None)
        )
        cutoff = golf_route._pregame_cutoff(
            {}, [SimpleNamespace(external_id=DATED)], redis
        )
        assert cutoff == (teed_off, "first_play")


# ---------------------------------------------------------------------------
# No other code reads the event part by hand
# ---------------------------------------------------------------------------

#: `datagolf:{tour}:{event}:{type}`. The event part (2) is the one whose meaning
#: changed; the source, the tour and the type read the same from both ids.
_SAFE_PARTS = {0, 1, 3, -1, -4, -3}

_SQL_EVENT_PART = re.compile(
    r"SPLIT_PART\([^()]*external_id\s*,\s*':'\s*,\s*3\s*\)", re.IGNORECASE
)


def _is_colon_split(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "split"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == ":"
    )


def _unsafe_part(index: ast.AST) -> bool:
    try:
        return ast.literal_eval(index) not in _SAFE_PARTS
    except (ValueError, TypeError):
        return True  # a slice or a computed part could be the event


def _hand_read_event_parts(source: str) -> list[int]:
    """Lines that take the event part out of a DataGolf id without the parser."""
    if not re.search(r"split\(['\"]:['\"]\)|SPLIT_PART", source, re.IGNORECASE):
        return []
    nodes = list(ast.walk(ast.parse(source)))
    found = [
        node.lineno
        for node in nodes
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and _SQL_EVENT_PART.search(node.value)
    ]
    mentions = [
        number
        for number, line in enumerate(source.lower().splitlines(), 1)
        if "datagolf" in line
    ]
    for function in nodes:
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(function.lineno <= n <= function.end_lineno for n in mentions):
            continue
        body, names = list(ast.walk(function)), set()
        for node in body:
            if isinstance(node, ast.Assign) and _is_colon_split(node.value):
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    names.add(target.id)
                elif isinstance(target, ast.Tuple) and len(target.elts) == 4:
                    event = target.elts[2]
                    if not (isinstance(event, ast.Name) and event.id == "_"):
                        found.append(node.lineno)
        for node in body:
            if not isinstance(node, ast.Subscript) or not _unsafe_part(node.slice):
                continue
            by_name = isinstance(node.value, ast.Name) and node.value.id in names
            if by_name or _is_colon_split(node.value):
                found.append(node.lineno)
    return sorted(set(found))


#: What each reader looked like before this issue, and the shapes one might come back in.
_BY_HAND = {
    "the three winner passes": (
        "async def resolve(row):\n"
        "    # datagolf:pga:123:win\n"
        "    parts = row.external_id.split(':')\n"
        "    tour, event_id = parts[1], parts[2]\n"
    ),
    "straight off the split": (
        "def event(market):\n"
        "    return market.external_id.split(':')[2] if market.source == 'datagolf' else None\n"
    ),
    "unpacked": (
        "def event(datagolf_id):\n"
        "    _, tour, event_id, kind = datagolf_id.split(':')\n"
        "    return event_id\n"
    ),
    "a slice": (
        "def head(datagolf_id):\n"
        "    parts = datagolf_id.split(':')\n"
        "    return parts[:3]\n"
    ),
    "in SQL": "Q = \"SELECT SPLIT_PART(fm.external_id, ':', 3) FROM futures_markets fm\"\n",
}


class TestNobodyElseReadsTheEventPart:
    @pytest.mark.parametrize("shape", sorted(_BY_HAND))
    def test_the_check_sees_a_hand_written_reader(self, shape):
        assert _hand_read_event_parts(_BY_HAND[shape])

    def test_the_check_lets_the_tour_and_the_type_through(self):
        assert not _hand_read_event_parts(
            "def tour_and_type(market):\n"
            "    # datagolf:pga:14:win\n"
            "    parts = market.external_id.split(':')\n"
            "    if len(parts) >= 2:\n"
            "        return parts[1], parts[3], market.external_id.split(':')[0]\n"
        )

    def test_the_backend_has_only_the_shared_parser(self):
        shared = BACKEND / "app/utils/datagolf_ids.py"
        files = [*(BACKEND / "app").rglob("*.py"), *(BACKEND / "scripts").rglob("*.py")]
        assert shared in files and len(files) > 500, "the sweep has stopped looking"
        hand_made = {}
        for path in files:
            source = path.read_text(encoding="utf-8")
            if path == shared or "datagolf" not in source.lower():
                continue
            lines = _hand_read_event_parts(source)
            if lines:
                hand_made[str(path.relative_to(BACKEND))] = lines
        assert hand_made == {}, (
            "read DataGolf's event id with app.utils.datagolf_ids.parse_datagolf_id: "
            f"a returning tournament's id carries a year there ({DATED}). {hand_made}"
        )


# ---------------------------------------------------------------------------
# Which year a venue's market is about
# ---------------------------------------------------------------------------

#: The same made-up tournament two years running, and what we hold for each.
TWO_YEARS = [(_day(2020, 4, 9), "2020"), (_day(2021, 4, 8), "2021")]


class TestTheMarketsOwnDatesChooseTheYear:
    @pytest.mark.parametrize(
        "dates, year",
        [
            ((_day(2020, 4, 13), _day(2020, 4, 13)), "2020"),
            ((_day(2021, 4, 12), _day(2021, 4, 12)), "2021"),
            # A venue may close the market two weeks after the last putt.
            ((_day(2020, 4, 26), _day(2020, 4, 26)), "2020"),
            # One date is enough when it is the only one.
            ((None, _day(2021, 4, 12)), "2021"),
            # Between two years, or in a year we hold nothing for: neither.
            ((_day(2020, 10, 1), _day(2020, 10, 1)), None),
            ((_day(2019, 4, 15), _day(2019, 4, 15)), None),
            # Dates in two different years prove nothing.
            ((_day(2020, 4, 13), _day(2021, 4, 13)), None),
            # No date, no evidence.
            ((None, None), None),
        ],
    )
    def test_pick_edition(self, dates, year):
        assert pick_edition(TWO_YEARS, *dates) == year

    def test_the_window_is_three_weeks_either_side_of_the_tournament(self):
        only = [(_day(2020, 4, 9), "2020")]  # played April 9 to 12
        assert pick_edition(only, _day(2020, 3, 19)) == "2020"
        assert pick_edition(only, _day(2020, 3, 18, 23)) is None
        assert pick_edition(only, _day(2020, 5, 3)) == "2020"
        assert pick_edition(only, _day(2020, 5, 3, 1)) is None

    def test_a_date_with_no_time_zone_is_read_as_utc(self):
        no_zone = _day(2021, 4, 12).replace(tzinfo=None)
        assert pick_edition(TWO_YEARS, no_zone) == "2021"


# ---------------------------------------------------------------------------
# A schedule row finds the rows of its own year
# ---------------------------------------------------------------------------


def _found(session, event) -> list[str]:
    statement = select(FuturesMarket.external_id).where(
        datagolf.edition_rows("pga", event)
    )
    return sorted(session.execute(statement).scalars())


class _SettledBets:
    """DataGolf's settled bets. Player 1 won in 2020 and player 2 in 2021."""

    async def get_event_list(self, *, tour):
        listed = [(14, 2019), (14, 2020), (14, 2021), (15, 2020)]
        return [
            {"event_id": event_id, "calendar_year": year}
            for event_id, year in listed
            if tour == "pga"
        ]

    async def get_historical_outrights(self, *, year, market, **_):
        won = {2020: 1, 2021: 2}[year]
        return [
            {"dg_id": player, "bet_outcome_numeric": int(player == won)}
            for player in (1, 2)
            if market == "win"
        ]

    async def close(self):
        return None


GRADES = (
    "SELECT m.external_id, o.external_id, o.is_winner FROM futures_outcomes o "
    "JOIN futures_markets m ON m.id = o.market_id "
    "WHERE o.resolution_source = 'datagolf_settlement'"
)
SETTLED = [
    (DATED, "dg_1", False),
    (DATED, "dg_2", True),
    (PLAIN, "dg_1", True),
    (PLAIN, "dg_2", False),
]


def _settle(monkeypatch, db) -> None:
    """Run the settled-bets pass on the Monday after the second tournament."""

    async def _no_wait(_seconds):
        return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", _SettledBets)
    monkeypatch.setattr(asyncio, "sleep", _no_wait)
    _clock(monkeypatch, winners, _day(2021, 4, 13))
    _use(monkeypatch, winners, db)
    stats = asyncio.run(winners._resolve_golf_from_historical_outrights())
    assert stats["errors"] == []


class TestAScheduleRowFindsItsOwnYear:
    def test_each_year_finds_its_five_markets_and_not_the_others(self):
        session = _sqlite_session()
        _both_years(session)
        _seed(session, "datagolf:pga:140:win", FIRST_DAY[2021])
        _seed(session, "datagolf:opp:14:win", FIRST_DAY[2021])
        for year, dated in ((2020, None), (2021, 2021)):
            assert _found(session, _event(FIRST_DAY[year])) == sorted(
                datagolf_id("pga", "14", market_type, dated) for market_type in TYPES
            )

    def test_a_tournament_that_never_left_keeps_its_plain_ids(self):
        """Every tournament until the first one comes back."""
        session = _sqlite_session()
        _seed(session, PLAIN, FIRST_DAY[2021])
        assert _found(session, _event(FIRST_DAY[2021])) == [PLAIN]

    @pytest.mark.parametrize(
        "stored, scheduled, same_year",
        [
            # Moved by a few days, across the new year.
            (_day(2020, 12, 30), _day(2021, 1, 2), True),
            (_day(2021, 1, 2), _day(2021, 1, 2), True),
            # The year before, in the same first week.
            (_day(2020, 1, 2), _day(2021, 1, 2), False),
            # Five months apart and in two calendar years: two playings.
            (_day(2020, 11, 12), _day(2021, 4, 8), False),
            # Put off within one year: still that year's, as it always was.
            (_day(2020, 4, 9), _day(2020, 11, 12), True),
        ],
    )
    def test_where_one_year_ends_and_the_next_begins(
        self, stored, scheduled, same_year
    ):
        session = _sqlite_session()
        _seed(session, PLAIN, stored)
        assert _found(session, _event(scheduled)) == ([PLAIN] if same_year else [])

    @pytest.mark.parametrize("stored_in, same_year", [(2020, False), (2021, True)])
    def test_a_row_with_no_dates_is_the_year_it_was_stored(self, stored_in, same_year):
        session = _sqlite_session()
        _seed(session, PLAIN, None, created_at=_day(stored_in, 4, 5))
        assert bool(_found(session, _event(FIRST_DAY[2021]))) is same_year

    def test_a_schedule_row_with_no_date_reads_the_plain_ids_as_before(self):
        session = _sqlite_session()
        _both_years(session)
        assert PLAIN in _found(session, _event(None))
        assert DATED not in _found(session, _event(None))

    @pytest.mark.parametrize("year", [2020, 2021])
    async def test_the_golf_grid_draws_this_years_readings(self, year):
        """Its trend line and movers hang off these outcome ids."""
        session = _sqlite_session()
        _both_years(session, field_2021=[("Ann Archer", 0.2, None)])
        ids = await playoffs._lookup_datagolf_outcome_ids(
            _AsyncShim(session), "pga", _event(FIRST_DAY[year])
        )
        assert set(ids) == (
            {"ann archer", "ben birdie"} if year == 2020 else {"ann archer"}
        )
        outcome = session.get(FuturesOutcome, ids["ann archer"]["win"])
        market = session.get(FuturesMarket, outcome.market_id)
        assert market.external_id == (PLAIN if year == 2020 else DATED)

    def test_settled_bets_grade_only_the_year_they_were_placed_on(self, monkeypatch):
        """DataGolf lists event 14 once a year. Ann won the first, Ben the second."""
        session = _sqlite_session()
        session.connection().connection.create_function("NOW", 0, lambda: "2021-04-13")
        field = [("Ann Archer", 0.4, None), ("Ben Birdie", 0.3, None)]
        _seed(session, PLAIN, FIRST_DAY[2020], field)
        _seed(session, DATED, FIRST_DAY[2021], field)
        # First stored in 2021, and only its results of the year before are out.
        _seed(session, "datagolf:pga:15:win", FIRST_DAY[2021], field)
        _settle(monkeypatch, _Db(session))
        assert sorted(session.execute(text(GRADES)).all()) == SETTLED


# ---------------------------------------------------------------------------
# Passes that match by name take the year from the market's own dates
# ---------------------------------------------------------------------------


class _Rows:
    """What one `execute` gives back."""

    rowcount = 1

    def __init__(self, rows=()):
        self._rows = list(rows)

    def all(self):
        return self._rows

    fetchall = all

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return self.first()


class _FakeDb:
    """Answers each SELECT by the text it contains, and keeps every UPDATE."""

    def __init__(self, *answers):
        self._answers = answers
        self.writes: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if sql.startswith("UPDATE"):
            self.writes.append((sql, params or {}))
            return _Rows()
        for contains, rows in self._answers:
            if contains in sql:
                return _Rows(rows(params) if callable(rows) else rows)
        raise AssertionError(f"unexpected statement: {sql[:200]}")

    async def commit(self):
        return None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


def _venue(number, *dates, name=f"{NAME} Winner"):
    """A venue's market: its first close and its last."""
    first, last = dates if len(dates) == 2 else dates * 2
    return SimpleNamespace(
        id=number,
        name=name,
        external_id=f"KXPGATOUR-HAPO{number}",
        event_id=None,
        commence_time=first,
        resolution_date=last,
    )


def _stored_winner(year, leaderboard=None):
    return SimpleNamespace(
        name=f"{NAME} - Winner",
        external_id=PLAIN if year == 2020 else DATED,
        commence_time=FIRST_DAY[year],
        market_metadata={"leaderboard": leaderboard} if leaderboard else {},
    )


#: Ann won the first year and Ben the second, in a field that shares both.
LEADERBOARD = {
    2020: [
        {"name": "Ann Archer", "position": "1"},
        {"name": "Ben Birdie", "position": "2"},
    ],
    2021: [
        {"name": "Ben Birdie", "position": "1"},
        {"name": "Ann Archer", "position": "CUT"},
    ],
}

#: Id, dates, and the year whose leaderboard may grade it.
VENUE_MARKETS = [
    (_venue(20, _day(2020, 4, 13)), 2020),
    (_venue(120, _day(2020, 4, 26)), 2020),  # closed two weeks after the last putt
    (_venue(21, _day(2021, 4, 12)), 2021),
    (_venue(19, _day(2019, 4, 15)), None),  # a year we hold no leaderboard for
    (_venue(98, _day(2020, 4, 13), _day(2021, 4, 13)), None),  # says two years
    (_venue(99, None), None),  # says none
]


def _grade(monkeypatch, *years):
    """Run the leaderboard pass and return {(market, player): won} plus its counts."""
    players = {"Ann Archer": 1, "Ben Birdie": 2}
    db = _FakeDb(
        ("source = 'datagolf'", [_stored_winner(y, LEADERBOARD[y]) for y in years]),
        ("fm.source = 'kalshi'", [market for market, _ in VENUE_MARKETS]),
        (
            "FROM futures_outcomes",
            lambda asked: [
                SimpleNamespace(id=asked["mid"] * 10 + number, name=player)
                for player, number in players.items()
            ],
        ),
    )
    _use(monkeypatch, winners, db)
    stats = asyncio.run(winners._resolve_kalshi_golf_from_datagolf())
    assert stats["errors"] == []
    names = {number: player for player, number in players.items()}
    graded = {
        (write["oid"] // 10, names[write["oid"] % 10]): write["won"]
        for _, write in db.writes
    }
    return graded, stats


class TestAMarketIsGradedFromItsOwnYear:
    def test_two_years_under_one_name_never_grade_each_other(self, monkeypatch):
        graded, stats = _grade(monkeypatch, 2020, 2021)
        champion = {2020: "Ann Archer", 2021: "Ben Birdie"}
        assert graded == {
            (market.id, player): player == champion[year]
            for market, year in VENUE_MARKETS
            if year
            for player in champion.values()
        }
        assert stats["other_year_refused"] == 3

    @pytest.mark.parametrize("years", [(2020,), (2021,)])
    def test_the_only_leaderboard_we_hold_grades_only_its_own_year(
        self, monkeypatch, years
    ):
        """Before this year's leaderboard is stored, last year's is the only one."""
        graded, _ = _grade(monkeypatch, *years)
        assert {number for number, _ in graded} == {
            market.id for market, year in VENUE_MARKETS if year in years
        }

    def test_head_to_heads_ask_datagolf_for_their_own_year(self, monkeypatch):
        """The event id is the same every year, and with no year DataGolf picks one."""
        asked = []

        class _DataGolf:
            async def get_historical_matchups(self, **question):
                asked.append((question["event_id"], question["year"]))
                won = question["year"] == 2020
                return [
                    {
                        "player_name": "Archer, Ann",
                        "matchup_opponent": "Birdie, Ben",
                        "bet_outcome_numeric": 1 if won else 0,
                    }
                ]

            async def close(self):
                return None

        duel = f"{NAME} Head-to-Head: Ann Archer vs Ben Birdie"
        duels = [
            _venue(market.id, market.commence_time, market.resolution_date, name=duel)
            for market, _ in VENUE_MARKETS
        ]
        db = _FakeDb(
            ("SELECT DISTINCT fm.event_id", []),
            ("fm.source = 'datagolf'", [_stored_winner(2020), _stored_winner(2021)]),
            ("fm.source = 'kalshi'", duels),
            (
                "FROM futures_outcomes",
                lambda asked_for: [
                    SimpleNamespace(
                        id=asked_for["mid"] * 10 + number, name=player, is_winner=None
                    )
                    for number, player in enumerate(("Ann Archer", "Ben Birdie"), 1)
                ],
            ),
        )
        _use(monkeypatch, winners, db)
        monkeypatch.setattr(datagolf_api, "DataGolfAPIService", _DataGolf)
        monkeypatch.setattr(
            golf_route,
            "_normalize_tournament",
            lambda name, *_: "harbor_point" if NAME in name else "other",
        )

        stats = asyncio.run(winners._resolve_golf_matchups_from_datagolf())

        assert stats["errors"] == []
        assert sorted(asked) == [("14", 2020), ("14", 2021)]
        ann_won = {
            write["oid"] // 10: write["won"]
            for _, write in db.writes
            if write["oid"] % 10 == 1
        }
        assert ann_won == {20: True, 120: True, 21: False}


class TestAMarketIsDatedFromItsOwnYear:
    def _dated(self, monkeypatch, pass_name, *, years, venue, schedule=None, **options):
        db = _FakeDb(
            ("source = 'datagolf'", [_stored_winner(y) for y in years]),
            ("source = 'kalshi'", venue),
        )
        _use(monkeypatch, kalshi_task, db)

        async def _schedule():
            return schedule

        monkeypatch.setattr(golf_route, "_get_golf_schedule", _schedule)
        asyncio.run(getattr(kalshi_task, pass_name)(**options))
        return {
            write["id"]: write.get("start") or write.get("ct")
            for sql, write in db.writes
            if "SET commence_time" in sql
        }

    #: This year's schedule row, as `_get_golf_schedule` serves it.
    THIS_YEAR = (
        {"key": "harbor_point_invitational", "start_date": "2021-04-08T00:00:00+00:00"},
    )

    def test_a_finished_markets_start_is_its_own_years(self, monkeypatch):
        dated = self._dated(
            monkeypatch,
            "_fix_golf_commence_times",
            years=(2020, 2021),
            venue=[_venue(20, _day(2020, 4, 13)), _venue(21, _day(2021, 4, 12))],
            dry_run=False,
        )
        # Six in the morning on the eve of round 1, each in its own year.
        assert dated == {20: _day(2020, 4, 8, 6), 21: _day(2021, 4, 7, 6)}

    def test_a_year_we_do_not_hold_is_left_alone(self, monkeypatch):
        """Not even the guess from its own close, which moves it again on every run."""
        dated = self._dated(
            monkeypatch,
            "_fix_golf_commence_times",
            years=(2020,),
            venue=[_venue(20, _day(2020, 4, 13)), _venue(21, _day(2021, 4, 12))],
            dry_run=False,
        )
        assert dated == {20: _day(2020, 4, 8, 6)}

    def test_this_years_schedule_does_not_date_last_years_market(self, monkeypatch):
        dated = self._dated(
            monkeypatch,
            "_fix_golf_commence_times",
            years=(),
            schedule=self.THIS_YEAR,
            venue=[_venue(20, _day(2020, 4, 13)), _venue(21, _day(2021, 4, 12))],
            dry_run=False,
        )
        assert dated == {21: _day(2021, 4, 7, 6)}

    @pytest.mark.parametrize("schedule, dated_to", [(None, None), (THIS_YEAR, 9)])
    def test_a_round_market_is_not_sent_back_to_last_year(
        self, monkeypatch, schedule, dated_to
    ):
        """Kalshi lists "Round 2 Leader" days before DataGolf's row for this year."""
        round_two = _venue(22, _day(2021, 4, 25), name=f"{NAME} End of Round 2 Leader")
        dated = self._dated(
            monkeypatch,
            "_fix_golf_round_leader_dates",
            years=(2020,),
            schedule=schedule,
            venue=[round_two],
        )
        assert dated == ({22: _day(2021, 4, dated_to)} if dated_to else {})


# ---------------------------------------------------------------------------
# DataGolf is asked about its own event id
# ---------------------------------------------------------------------------


class TestDataGolfIsAskedForItsOwnEvent:
    """It knows event 14. Asked for "14-2021" it would say there is no such event."""

    @pytest.fixture
    def asked(self, monkeypatch):
        asked = []

        class _DataGolf:
            async def get_historical_results(self, *, tour, event_id, year):
                asked.append((tour, event_id, year))
                if event_id != "14":
                    return []
                return [
                    {"dg_id": n, "name": f"Player {n}", "position": str(n)}
                    for n in range(1, 61)
                ]

            async def close(self):
                return None

        async def _no_wait(_seconds):
            return None

        monkeypatch.setattr(datagolf_api, "DataGolfAPIService", _DataGolf)
        monkeypatch.setattr(asyncio, "sleep", _no_wait)
        return asked

    def test_the_field_recovery_never_writes_off_a_dated_market(
        self, monkeypatch, asked
    ):
        db = _FakeDb(
            ("EXTRACT(YEAR", [SimpleNamespace(id=5, external_id=DATED, yr=2021)]),
            ("SELECT market_metadata", [{}]),
        )
        _use(monkeypatch, winners, db)
        redis = SimpleNamespace(
            get=lambda _key: None, setex=lambda *_: None, delete=lambda *_: None
        )
        monkeypatch.setattr(redis_state, "get_redis_client", lambda: redis)

        stats = asyncio.run(winners._recover_datagolf_participation())

        assert asked == [("pga", "14", 2021)]
        assert (stats["residual_markets"], stats["errors"]) == (0, [])
        assert not any(
            winners.DATAGOLF_RESIDUAL_KEY in str(write) for _, write in db.writes
        )

    def test_a_refetched_leaderboard_lands_on_its_own_year_only(
        self, monkeypatch, asked
    ):
        looked_for = []

        def _siblings(params):
            looked_for.append(params["prefix"])
            return [SimpleNamespace(id=6, external_id=DATED, market_metadata={})]

        db = _FakeDb(
            ("jsonb_array_length", [SimpleNamespace(id=5, external_id=DATED)]),
            ("EXTRACT(YEAR", [(2021,)]),
            ("external_id LIKE :prefix", _siblings),
        )
        _use(monkeypatch, winners, db)

        stats = asyncio.run(winners._backfill_datagolf_leaderboards())

        assert stats["errors"] == [] and stats["markets_updated"] == 1
        assert asked == [("pga", "14", 2021)]
        assert looked_for == ["datagolf:pga:14-2021:%"]


# ---------------------------------------------------------------------------
# The finished page
# ---------------------------------------------------------------------------


async def _page(session, *, scheduled: int | None, status="completed") -> dict:
    """`/golf/tournaments/{slug}` with the tournament off the live listing."""
    schedule = (
        [
            {
                "key": "harbor_point_invitational",
                "name": NAME,
                "tour": "pga",
                "status": status,
                "start_date": FIRST_DAY[scheduled].strftime("%Y-%m-%d"),
                "end_date": (FIRST_DAY[scheduled] + timedelta(days=3)).strftime(
                    "%Y-%m-%d"
                ),
            }
        ]
        if scheduled
        else []
    )
    return await golf_route.get_golf_tournament(
        slug=SLUG,
        db=_AsyncShim(session),
        golf_data={"tournaments": [], "biggest_movers": [], "pga_schedule": schedule},
    )


def _champions(page: dict) -> set[str]:
    crowned = {g["name"] for g in page["golfers"] if g.get("won") or g.get("is_winner")}
    named = page["tournament"].get("champion")
    return crowned | ({named} if named else set())


class TestTheFinishedPageShowsTheRightYear:
    UNGRADED = (("Ben Birdie", 0.98, None), ("Cal Chipper", 0.01, None))
    GRADED = (("Ben Birdie", 1.0, True), ("Cal Chipper", 0.0, False))

    @pytest.mark.parametrize("scheduled", [None, 2020, 2021])
    async def test_last_years_page_is_unchanged_until_the_new_year_is_stored(
        self, scheduled
    ):
        session = _sqlite_session()
        _seed(
            session,
            PLAIN,
            FIRST_DAY[2020],
            [("Ann Archer", 1.0, True), ("Ben Birdie", 0.0, False)],
        )
        page = await _page(session, scheduled=scheduled, status="upcoming")
        assert _champions(page) == {"Ann Archer"}
        assert {g["name"] for g in page["golfers"]} == {"Ann Archer", "Ben Birdie"}

    @pytest.mark.parametrize("scheduled", [None, 2021])
    async def test_a_new_year_waiting_for_its_result_does_not_crown_the_old_winner(
        self, scheduled
    ):
        """The Monday after: 2021 is over and not graded, 2020 is graded."""
        session = _sqlite_session()
        _both_years(session, field_2021=self.UNGRADED, status_2021="resolved")
        _seed(
            session,
            "KXPGATOUR-HAPO20",
            _day(2020, 4, 13),
            [("Ann Archer", 1.0, True), ("Ben Birdie", 0.0, False)],
            source="kalshi",
            name=f"{NAME} Winner",
            closes=_day(2020, 4, 26),
        )
        page = await _page(session, scheduled=scheduled)
        assert _champions(page) == set()
        assert {g["name"] for g in page["golfers"]} == {"Ben Birdie", "Cal Chipper"}

    @pytest.mark.parametrize("scheduled", [None, 2021])
    async def test_the_new_year_crowns_its_own_winner_once_graded(self, scheduled):
        session = _sqlite_session()
        _both_years(session, field_2021=self.GRADED, status_2021="resolved")
        page = await _page(session, scheduled=scheduled)
        assert _champions(page) == {"Ben Birdie"}

    def test_one_stored_year_is_never_filtered(self):
        """Not even a venue row whose dates are far off: today's pages stay as they are."""
        markets = [
            _venue(1, _day(2020, 4, 13), _day(2021, 4, 13)),
            SimpleNamespace(
                source="datagolf",
                commence_time=FIRST_DAY[2020],
                resolution_date=None,
            ),
        ]
        markets[0].source = "kalshi"
        assert golf_route._one_edition(markets) is markets


# ---------------------------------------------------------------------------
# Both writers, through two years of the same tournament
# ---------------------------------------------------------------------------


class _Redis(dict):
    def set(self, key, value, **_options):
        self[key] = value

    def delete(self, key):
        self.pop(key, None)


class _Feed:
    """DataGolf on one day. The last tournament on its schedule is this week's."""

    def __init__(self, schedule, field):
        self._schedule = schedule
        self._players = [
            datagolf_api.DataGolfPlayer(
                dg_id=number,
                player_name=name,
                position=str(number),
                current_round=1,
                **dict.fromkeys(TYPES, chance),
            )
            for number, (name, chance) in enumerate(field.items(), 1)
        ]

    async def get_schedule(self, *, tour):
        return self._schedule if tour == "pga" else []

    async def _this_week(self, *, tour):
        if tour != "pga" or not self._players:
            return [], {}
        return self._players, {"event_name": self._schedule[-1].event_name}

    get_pre_tournament_with_info = get_in_play_with_info = _this_week

    async def close(self):
        return None


def _poll(monkeypatch, session, writer, now, schedule, field, *, db=None) -> dict:
    """Run one real poll at a made-up moment. ``db`` takes the place of SQLite."""
    _clock(monkeypatch, datagolf, now)
    _use(monkeypatch, datagolf, db or _Db(session))
    monkeypatch.setattr(
        datagolf_api, "DataGolfAPIService", lambda: _Feed(schedule, field)
    )
    monkeypatch.setattr(redis_state, "get_redis_client", _Redis)
    return asyncio.run(getattr(datagolf, writer)())


def _ids(year=None) -> list[str]:
    return [datagolf_id("pga", "14", market_type, year) for market_type in TYPES]


def _statuses(session) -> dict[str, str]:
    rows = session.execute(text("SELECT external_id, status FROM futures_markets"))
    return dict(rows.all())


def _stored(session, external_ids="%") -> list:
    """Every column of the matching markets, of their players and of the readings."""
    markets = "SELECT id FROM futures_markets WHERE external_id LIKE :ids"
    players = f"SELECT id FROM futures_outcomes WHERE market_id IN ({markets})"
    return [
        session.execute(
            text(f"SELECT * FROM {table} WHERE {key} IN ({which}) ORDER BY id"),
            {"ids": external_ids},
        ).all()
        for table, key, which in (
            ("futures_markets", "id", markets),
            ("futures_outcomes", "id", players),
            ("futures_odds_snapshots", "outcome_id", players),
        )
    ]


def _prices(session, external_id) -> dict[str, float]:
    rows = session.execute(
        text(
            "SELECT o.name, o.current_probability FROM futures_outcomes o "
            "JOIN futures_markets m ON m.id = o.market_id WHERE m.external_id = :id"
        ),
        {"id": external_id},
    )
    return dict(rows.all())


HOURLY = "_poll_datagolf_markets"
IN_PLAY = "_poll_datagolf_live"

#: Each writer, and when in tournament week it runs: two days before, or on day 2.
both_writers = pytest.mark.parametrize(
    "writer, day", [(HOURLY, -2), (IN_PLAY, 1)], ids=["hourly", "in-play"]
)


def _database():
    session = _sqlite_session()

    @sa_event.listens_for(session, "loaded_as_persistent")
    def _utc(_session, row):
        """Give back the time zone that SQLite drops and Postgres keeps."""
        for name, value in list(vars(row).items()):
            if isinstance(value, datetime) and value.tzinfo is None:
                set_committed_value(row, name, value.replace(tzinfo=timezone.utc))

    return session


@pytest.fixture
def after_2020(monkeypatch):
    """The first year, stored and settled by the writers themselves."""
    session = _database()
    schedule = [_event(FIRST_DAY[2020])]
    field = {"Ann Archer": 0.3, "Ben Birdie": 0.2}
    _poll(monkeypatch, session, HOURLY, _day(2020, 4, 7), schedule, field)
    assert _statuses(session) == dict.fromkeys(_ids(), "open")

    final = {"Ann Archer": 1.0, "Ben Birdie": 0.0}
    _poll(monkeypatch, session, IN_PLAY, _day(2020, 4, 12, 23), schedule, final)
    assert _statuses(session) == dict.fromkeys(_ids(), "resolved")
    return session


class TestTheWritersKeepTheYearsApart:
    @both_writers
    def test_a_returning_tournament_is_stored_beside_last_years(
        self, monkeypatch, after_2020, writer, day
    ):
        last_year = _stored(after_2020)
        schedule = [_event(FIRST_DAY[2021])]
        now = FIRST_DAY[2021] + timedelta(days=day)
        # The second poll finds the five markets the first one made.
        for hour, field in enumerate(
            (
                {"Ben Birdie": 0.4, "Cal Chipper": 0.1},
                {"Ben Birdie": 0.5, "Cal Chipper": 0.1},
            )
        ):
            _poll(
                monkeypatch,
                after_2020,
                writer,
                now + timedelta(hours=hour),
                schedule,
                field,
            )
            assert _statuses(after_2020) == {
                **dict.fromkeys(_ids(), "resolved"),
                **dict.fromkeys(_ids(2021), "open"),
            }
            assert _prices(after_2020, DATED) == field
        assert _stored(after_2020, "datagolf:pga:14:%") == last_year
        assert _prices(after_2020, PLAIN) == {"Ann Archer": 1.0, "Ben Birdie": 0.0}

    @pytest.mark.parametrize("how", ["final board", "hourly", "in-play"])
    def test_when_this_year_ends_only_this_year_is_settled(
        self, monkeypatch, after_2020, how
    ):
        last_year = _stored(after_2020)
        this_year = _event(FIRST_DAY[2021])
        field = {"Ben Birdie": 0.4, "Cal Chipper": 0.1}
        _poll(monkeypatch, after_2020, HOURLY, _day(2021, 4, 6), [this_year], field)

        monday = _day(2021, 4, 12, 1)
        over = _event(FIRST_DAY[2021], status="completed")
        next_week = _event(_day(2021, 4, 15), event_id="15")
        next_week.event_name = "Cedar Lake Open"
        if how == "final board":
            final = {"Ben Birdie": 1.0, "Cal Chipper": 0.0}
            _poll(monkeypatch, after_2020, IN_PLAY, monday, [this_year], final)
        elif how == "hourly":
            _poll(monkeypatch, after_2020, HOURLY, monday, [over, next_week], field)
        else:
            _poll(monkeypatch, after_2020, IN_PLAY, monday, [over, next_week], {})

        settled = {
            k for k, status in _statuses(after_2020).items() if status == "resolved"
        }
        assert settled == {*_ids(), *_ids(2021)}
        assert _stored(after_2020, "datagolf:pga:14:%") == last_year

        # DataGolf goes on answering with a finished board: nothing is opened again.
        if how == "final board":
            everything = _stored(after_2020)
            _poll(
                monkeypatch,
                after_2020,
                IN_PLAY,
                monday + timedelta(hours=1),
                [this_year],
                final,
            )
            assert _stored(after_2020) == everything

    def test_the_third_year_is_a_third_set(self, monkeypatch):
        session = _database()
        for year, first_day in ((None, _day(2019, 4, 11)), (2020, FIRST_DAY[2020])):
            for external_id in _ids(year):
                _seed(session, external_id, first_day)
        schedule, field = [_event(FIRST_DAY[2021])], {"Ben Birdie": 0.4}
        _poll(monkeypatch, session, HOURLY, _day(2021, 4, 6), schedule, field)
        assert _statuses(session) == {
            **dict.fromkeys([*_ids(), *_ids(2020)], "resolved"),
            **dict.fromkeys(_ids(2021), "open"),
        }

    @both_writers
    @pytest.mark.parametrize("year", [None, 2021], ids=["plain", "dated"])
    def test_a_market_already_stored_this_year_is_reused(
        self, monkeypatch, writer, day, year
    ):
        session = _database()
        for external_id in _ids(year):
            _seed(session, external_id, FIRST_DAY[2021], status="closed")
        now = FIRST_DAY[2021] + timedelta(days=day)
        field = {"Ben Birdie": 0.4}
        _poll(monkeypatch, session, writer, now, [_event(FIRST_DAY[2021])], field)
        assert sorted(_statuses(session)) == sorted(_ids(year))
        assert _prices(session, _ids(year)[0]) == field

    @both_writers
    def test_a_tournament_put_off_within_one_year_writes_nothing(
        self, monkeypatch, writer, day
    ):
        """As before this change: its rows name April and the schedule says November."""
        session = _database()
        for external_id in _ids():
            _seed(session, external_id, FIRST_DAY[2020], status="closed")
        before = _stored(session)
        november = _day(2020, 11, 12)
        now = november + timedelta(days=day)
        _poll(
            monkeypatch, session, writer, now, [_event(november)], {"Ben Birdie": 0.4}
        )
        assert _stored(session) == before
