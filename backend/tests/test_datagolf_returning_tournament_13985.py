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
