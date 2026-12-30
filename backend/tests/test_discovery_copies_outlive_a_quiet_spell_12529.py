"""#12529: a sport nobody opened for a few hours must not make its next reader wait.

A game's related markets start from two sport-level scans: "which season markets
does this sport have" and "does it have any series market". Their answers are kept
in Redis with a second, older copy that is served while a refresh runs behind it.
That copy lived 10 to 60 minutes, so the first reader of a sport after a quiet hour
waited for the scan (2 to 5 seconds, 85% of the builds over 2 seconds on Dec 23).

A copy that old can name a market that has settled since, so its ids are looked up
again before a reader gets them. The Redis here has a clock and drops keys when their
time is up, and the made-up league answers each statement by that statement's own
conditions, so these tests see the list a reader sees after N hours of silence.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import literal
from sqlalchemy.dialects import postgresql

from app.models.models import Event, Sport
from app.routes import events as events_route
from app.tasks import related_futures_warm as warmer
from app.utils import related_futures_cache as rfc
from app.utils import season_market_discovery as smd

HOUR = 3600
START = 1_900_000_000.0
FAR_END = datetime(2099, 6, 1, tzinfo=timezone.utc)


class _ClockRedis:
    """A dict whose keys end when the clock passes them, with the lease commands."""

    def __init__(self):
        self.now = START
        self.store: dict[str, tuple[float, str]] = {}

    def get(self, key):
        entry = self.store.get(key)
        return entry[1] if entry and self.now < entry[0] else None

    def setex(self, key, ttl, value):
        self.store[key] = (self.now + ttl, value)
        return True

    def set(self, key, value, nx=False, ex=None):
        if nx and self.get(key) is not None:
            return None
        return self.setex(key, ex, value)

    def exists(self, key):
        return int(self.get(key) is not None)

    def eval(self, _script, _count, key, token):
        return int(self.get(key) == token and self.store.pop(key, None) is not None)

    def pttl(self, key):
        entry = self.store.get(key)
        return int((entry[0] - self.now) * 1000) if entry and self.now < entry[0] else -2


class _Rows(list):
    """The few result methods the build uses."""

    def all(self):
        return list(self)

    def scalars(self):
        return self

    def first(self):
        return self[0] if self else None

    def scalar_one_or_none(self):
        return self[0] if self else None


def _statuses(binds: dict) -> list[str]:
    """The statuses a statement lets through, bound as one word or as a list."""
    bound = binds["status_1"]
    return [bound] if isinstance(bound, str) else sorted(bound)


class _League:
    """A made-up league: one game and two season markets.

    Whoever asks, a statement is answered from the same rows by its own conditions
    (ids, tier, status), so a list shows only what that statement lets through.
    """

    def __init__(self, game: str = "coming"):
        status, starts_in = {
            "coming": ("scheduled", timedelta(days=2)),
            "live": ("live", timedelta(hours=-1)),
            "finished": ("completed", timedelta(days=-2)),
        }[game]
        self.event = SimpleNamespace(
            id=101, sport_id=7, sport=SimpleNamespace(id=7, key="icehockey_nhl", name="NHL"),
            home_team_name="Harbor Gulls", away_team_name="Summit Foxes",
            commence_time=datetime.now(timezone.utc) + starts_in, status=status,
            box_score_data=None, win_probability_sources=None, period=None, game_clock=None,
        )
        self.asked: list[tuple[str, str]] = []
        self.markets = [
            self._market(11, "Stanley Cup Champion"),
            self._market(12, "Eastern Conference Champion"),
        ]

    @staticmethod
    def _market(mid: int, name: str):
        market = SimpleNamespace(
            id=mid, name=name, market_tier=mid - 10, status="open", resolution_date=FAR_END,
            source="odds_api", external_id=f"made-up-{mid}", event_id=None, group_id=None,
            category="championship", mutually_exclusive=None, market_metadata=None,
        )
        market.outcome = SimpleNamespace(
            id=mid * 100, market_id=mid, market=market, name="Harbor Gulls", team_id=None,
            external_id=None, rank=1, current_probability=0.3, opening_probability=0.25,
            probability_change_24h=None, last_updated=datetime.now(timezone.utc),
            current_yes_bid=None, current_yes_ask=None, is_winner=None, resolution_source=None,
        )
        return market

    def door(self, who: str):
        """A session opener whose statements are written down under `who`."""

        @asynccontextmanager
        async def _open(**_budgets):
            yield SimpleNamespace(execute=lambda stmt, *_a: self._answer(who, stmt))

        return _open

    async def _answer(self, who: str, stmt):
        sql, binds = " ".join(str(stmt).split()), stmt.compile().params
        if "FROM events" in sql:
            return _Rows([self.event])
        if sql.startswith("SELECT sports.id"):
            return _Rows([SimpleNamespace(id=7)])
        if sql.startswith("SELECT futures_outcomes.id"):
            return _Rows(m.outcome for m in self.markets if m.id in binds["market_id_1"])
        if "futures_markets.market_tier IN" not in sql:
            return _Rows()
        ids = binds.get("id_1")
        self.asked.append((who, "scan" if ids is None else "look-up"))
        return _Rows(
            m for m in self.markets
            if (ids is None or m.id in ids)
            and m.market_tier in binds["market_tier_1"]
            and (m.status is None or m.status in _statuses(binds))
        )

    async def page(self) -> tuple[set[str], bool]:
        """The names of the season markets one reader gets, and whether that page is saved."""
        async with self.door("reader")() as session:
            body, *_, saved = await events_route._build_related_futures(101, session)
        return {row["market_name"] for row in body["home_team_futures"]}, saved

    async def read(self) -> set[str]:
        return (await self.page())[0]


@pytest.fixture
def rc(monkeypatch):
    client = _ClockRedis()
    monkeypatch.setattr(smd, "_client", lambda: client)
    monkeypatch.setattr(smd.time, "time", lambda: client.now)
    for name, answer in (("_related_futures_withheld_ids", set()), ("_count_bookmakers_per_outcome", {})):
        monkeypatch.setattr(events_route, name, AsyncMock(return_value=answer))
    monkeypatch.setattr(
        "app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)
    )
    _another_process()
    yield client
    _another_process()


@pytest.fixture
def league(monkeypatch, request):
    made_up = _League(getattr(request, "param", "coming"))
    monkeypatch.setattr("app.tasks.base.get_task_session", made_up.door("look-up"))
    monkeypatch.setattr("app.services.database.async_session_maker", made_up.door("behind"))
    return made_up


@pytest.fixture
def behind(monkeypatch):
    """The refreshes a reader started, to be run when the test says so."""
    started: dict[str, object] = {}
    monkeypatch.setattr(
        events_route,
        "_serve_stale_and_refresh",
        lambda name, rebuild: started.setdefault(name, rebuild) is not None,
    )
    return started


def _another_process() -> None:
    """Empty every in-process copy, as in a worker that has not served this sport."""
    smd._reset_l1_for_tests()
    events_route._SERIES_SPORTS_CACHE.clear()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()


@pytest.mark.parametrize(
    ("finished", "ids", "quiet_hours", "gone_after"),
    [
        (True, [11, 12], 12, 25),  # finished game: settled markets belong on its list
        (False, [11, 12], 5, 7),  # coming or live game: open markets only, so shorter
        (True, [], 12, 25),
        (False, [], 12, 25),
    ],
)
def test_the_list_is_still_there_after_a_quiet_spell(
    rc, league, finished, ids, quiet_hours, gone_after
):
    smd.write("soccer_harbor_league", finished, ids)

    rc.now = START + quiet_hours * HOUR
    _another_process()
    assert smd.read("soccer_harbor_league", finished) is None  # the fresh copy keeps its 1-5 min
    assert smd.read_stale("soccer_harbor_league", finished) == ids

    rc.now = START + gone_after * HOUR
    _another_process()
    assert smd.read_stale("soccer_harbor_league", finished) is None


@pytest.mark.parametrize("has_series", [True, False])
def test_the_series_answer_is_still_there_after_a_quiet_spell(rc, has_series):
    smd.write_series("soccer_harbor_league", True, has_series, (7,))

    rc.now = START + 12 * HOUR
    assert smd.read_series("soccer_harbor_league", True, (7,)) is None
    assert smd.read_series_stale("soccer_harbor_league", True, (7,)) is has_series

    rc.now = START + 25 * HOUR
    assert smd.read_series_stale("soccer_harbor_league", True, (7,)) is None


BOTH = {"Stanley Cup Champion", "Eastern Conference Champion"}
WITHOUT_IT = {"Stanley Cup Champion"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("league", "became", "end", "shown"),
    [
        ("coming", "open", FAR_END, BOTH),
        ("coming", "resolved", FAR_END, WITHOUT_IT),
        ("coming", "closed", None, WITHOUT_IT),
        ("coming", "withdrawn", FAR_END, WITHOUT_IT),
        ("live", "open", FAR_END, BOTH),
        ("live", "resolved", FAR_END, WITHOUT_IT),
        ("live", "closed", None, WITHOUT_IT),
        # A finished game keeps the markets that settled, but not one its provider withdrew.
        ("finished", "resolved", FAR_END, BOTH),
        ("finished", "closed", None, BOTH),
        ("finished", "withdrawn", FAR_END, WITHOUT_IT),
    ],
    indirect=["league"],
)
async def test_the_first_and_the_next_reader_after_five_quiet_hours(
    rc, league, behind, became, end, shown
):
    """No scan for either of them, and the list a scan would give them right now."""
    assert await league.read() == BOTH  # somebody opens a game of this sport...
    rc.now = START + 5 * HOUR  # ...and then nobody does
    league.markets[1].status, league.markets[1].resolution_date = became, end
    league.asked.clear()

    _another_process()
    assert await league.read() == shown
    assert ("reader", "scan") not in league.asked

    await behind.pop(f"season_disc:icehockey_nhl:{int(league.event.status == 'completed')}")()
    assert ("behind", "scan") in league.asked
    league.asked.clear()

    _another_process()
    assert await league.read() == shown
    assert league.asked == []

    rc.store.clear()
    _another_process()
    assert await league.read() == shown  # the reader who has to wait for the scan
    assert league.asked == [("reader", "scan")]


@pytest.mark.asyncio
@pytest.mark.parametrize("league", ["coming", "live", "finished"], indirect=True)
@pytest.mark.parametrize(("quiet_hours", "saved"), [(0.5, True), (5, False)])
async def test_a_page_with_a_list_from_before_the_quiet_hours_is_not_saved(
    rc, league, behind, quiet_hours, saved
):
    """Saved, it would keep a market listed in those hours from every reader of this
    game for as long as its page lives: an hour for a finished one."""
    league.markets, listed_later = league.markets[:1], league.markets[1]
    assert await league.page() == (WITHOUT_IT, True)
    rc.now = START + quiet_hours * HOUR
    league.markets.append(listed_later)

    _another_process()
    assert await league.page() == (WITHOUT_IT, saved)
    await behind.pop(f"season_disc:icehockey_nhl:{int(league.event.status == 'completed')}")()

    _another_process()
    assert await league.page() == (BOTH, True)


@pytest.mark.asyncio
async def test_a_page_built_behind_its_reader_takes_todays_lists(rc, league, monkeypatch):
    """Nobody waits for it, so it runs the search instead of using an old copy."""
    league.markets, listed_later = league.markets[:1], league.markets[1]
    await league.read()
    rc.now = START + 5 * HOUR
    league.markets.append(listed_later)
    _another_process()

    saved = AsyncMock()
    monkeypatch.setattr(events_route, "_publish_related_futures", saved)
    await asyncio.create_task(events_route._rebuild_related_futures(101))
    body = saved.await_args.args[2]
    assert {row["market_name"] for row in body["home_team_futures"]} == BOTH
    assert ("behind", "scan") in league.asked
    assert smd.NOBODY_WAITS.get() is False  # only in the task that builds behind


@pytest.mark.parametrize("ids", [[11, 12], []])
@pytest.mark.parametrize(("quiet_hours", "used"), [(0.5, True), (5, False)])
def test_where_nobody_waits_only_a_copy_younger_than_an_hour_is_used(rc, ids, quiet_hours, used):
    smd.write("icehockey_nhl", True, ids)
    smd.write_series("icehockey_nhl", True, False, (7,))
    rc.now = START + quiet_hours * HOUR
    _another_process()
    reset = smd.NOBODY_WAITS.set(True)
    try:
        assert smd.read_stale("icehockey_nhl", True) == (ids if used else None)
        assert smd.read_series_stale("icehockey_nhl", True, (7,)) is (False if used else None)
    finally:
        smd.NOBODY_WAITS.reset(reset)


@pytest.mark.asyncio
@pytest.mark.parametrize("trouble", ["the database refuses", "the look-up hangs"])
async def test_an_old_copy_that_cannot_be_looked_up_is_not_used(
    rc, league, behind, monkeypatch, trouble
):
    await league.read()
    rc.now = START + 5 * HOUR
    league.markets[1].status = "resolved"
    league.asked.clear()

    async def _execute(_stmt):
        if trouble == "the look-up hangs":
            await asyncio.Event().wait()
        raise ConnectionError("made up")

    @asynccontextmanager
    async def _session(**_budgets):
        yield SimpleNamespace(execute=_execute)

    pinned_now = datetime(2031, 3, 4, 18, 0, 0, tzinfo=timezone.utc)

    class _PinnedWarmerDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return pinned_now.astimezone(tz) if tz is not None else pinned_now.replace(tzinfo=None)

    monkeypatch.setattr(warmer, "datetime", _PinnedWarmerDT)
    monkeypatch.setattr("app.tasks.base.get_task_session", _session)
    monkeypatch.setattr(smd, "RECHECK_TIMEOUT_SECONDS", 0.05)
    _another_process()
    assert await league.read() == WITHOUT_IT
    assert league.asked == [("reader", "scan")]


@pytest.mark.parametrize("finished", [True, False])
def test_a_copy_younger_than_an_hour_is_served_without_a_look_up(rc, league, finished):
    smd.write("icehockey_nhl", finished, [11, 12])
    rc.now = START + 50 * 60
    _another_process()
    assert smd.read_stale("icehockey_nhl", finished) == [11, 12]
    assert league.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("league", ["coming", "finished"], indirect=True)
async def test_the_look_up_has_the_conditions_of_the_scan(rc, league, behind, monkeypatch):
    """Two statements that drift apart would show one reader another list than the next."""
    conditions: dict[str, tuple] = {}
    answer = league._answer

    async def _noted(who, stmt):
        sql, binds = str(stmt), stmt.compile().params
        if "futures_markets.market_tier IN" in sql:
            conditions["look-up" if "id_1" in binds else "scan"] = (
                _statuses(binds), binds["market_tier_1"], "futures_markets.status IS NULL" in sql
            )
        return await answer(who, stmt)

    monkeypatch.setattr(league, "_answer", _noted)
    await league.read()
    rc.now = START + 5 * HOUR
    _another_process()
    await league.read()
    assert conditions["look-up"] == conditions["scan"]


@pytest.mark.asyncio
@pytest.mark.parametrize("has_series", [True, False])
async def test_the_series_question_runs_no_scan_after_five_quiet_hours(rc, has_series):
    smd.write_series("icehockey_nhl", True, has_series, (7,))
    rc.now = START + 5 * HOUR
    _another_process()

    class _NoScan:
        async def execute(self, _statement):
            raise AssertionError("the reader ran the scan")

    refreshed: list[str] = []
    with patch.object(
        events_route,
        "_serve_stale_and_refresh",
        side_effect=lambda name, _rebuild: refreshed.append(name) or True,
    ):
        answer = await events_route._sport_has_open_series_markets(
            _NoScan(), 123, "icehockey_nhl", [7], True,
            literal(True), [literal(True)], [literal(True)], [],
        )
    assert answer is has_series
    assert refreshed == ["series_disc:icehockey_nhl:1:(7,)"]


def test_copy_age_counts_from_the_scan(rc):
    assert smd.copy_age_seconds("tennis_atp", False) is None
    smd.write("tennis_atp", False, [11])
    smd.write("tennis_wta", False, [])
    rc.now = START + 90
    assert smd.copy_age_seconds("tennis_atp", False) == pytest.approx(90)
    assert smd.copy_age_seconds("tennis_wta", False) == pytest.approx(90)
    assert smd.copy_age_seconds("tennis_atp", True) is None  # the other shape is its own copy
    # A store that cannot be read counts as "no copy", never as an error.
    assert smd.copy_age_seconds("tennis_atp", False, rc=object()) is None


async def _run_warmer(monkeypatch, rc, sports: list[str]) -> tuple[dict, list[tuple[str, bool]]]:
    answers = iter([[], [SimpleNamespace(key=k) for k in sports]])

    class _Session:
        async def execute(self, *_a, **_kw):
            rows = next(answers)
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def _session():
        # The later sessions belong to the scans, which are replaced below.
        yield _Session()

    scanned: list[tuple[str, bool]] = []

    async def _scan(_db, sport_key, is_finished, rc=None):
        scanned.append((sport_key, is_finished))
        smd.write(sport_key, is_finished, [1], rc=rc)
        return True

    pinned_now = datetime(2031, 3, 4, 18, 0, 0, tzinfo=timezone.utc)

    class _PinnedWarmerDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return pinned_now.astimezone(tz) if tz is not None else pinned_now.replace(tzinfo=None)

    monkeypatch.setattr(warmer, "datetime", _PinnedWarmerDT)
    monkeypatch.setattr("app.tasks.base.get_task_session", _session)
    monkeypatch.setattr(events_route, "_warm_sport_discovery_slots", _scan)
    with patch.object(rfc, "read", return_value=(None, "miss")):
        summary = await warmer._warm_related_futures(rc=rc)
    return summary, scanned


@pytest.mark.asyncio
async def test_the_warm_up_goes_on_to_the_sports_that_have_no_copy(rc, monkeypatch):
    """It used to redo the same lists every five minutes and stop before the others."""
    sports = [f"soccer_league_{i:02d}" for i in range(40)]
    for key in sports[:30]:
        for finished in (False, True):
            smd.write(key, finished, [1])
    rc.now = START + 20 * 60  # past the 5-minute clock, well inside the hour

    summary, scanned = await _run_warmer(monkeypatch, rc, sports)

    assert {key for key, _ in scanned} == set(sports[30:])
    assert summary["discovery_warmed"] == 20
    assert summary["discovery_skipped_fresh"] == 60

    rc.now += 2 * HOUR  # an hour later every list is due again
    _, scanned = await _run_warmer(monkeypatch, rc, sports)
    assert len(scanned) == 80


def test_the_warm_up_asks_for_every_sport_and_the_nearest_game_first():
    now = datetime(2031, 3, 4, 18, 0, tzinfo=timezone.utc)
    sql = str(
        warmer._sports_nearest_game_first(Sport, Event, now).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "GROUP BY sports.key" in sql
    assert "ORDER BY min(abs(EXTRACT(epoch FROM events.commence_time" in sql
    assert f"LIMIT {warmer.MAX_DISCOVERY_SPORTS}" in sql and warmer.MAX_DISCOVERY_SPORTS >= 200
