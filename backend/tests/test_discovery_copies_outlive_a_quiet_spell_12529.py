"""#12529: a sport nobody opened for a few hours must not make its next reader wait.

A game's related markets start from two sport-level scans: "which season markets
does this sport have" and "does it have any series market". Their answers are kept
in Redis with a second, older copy that is served while a refresh runs behind it.
That copy lived 10 to 60 minutes, so the first reader of a sport after a quiet hour
ran the scan himself (2 to 5 seconds, 85% of the builds over 2 seconds on Dec 23).

The Redis here has a clock and drops keys when their time is up, so these tests see
what a reader sees after N hours of silence and not only which number was stored.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import literal
from sqlalchemy.dialects import postgresql

from app.models.models import Event, Sport
from app.routes import events as events_route
from app.tasks import related_futures_warm as warmer
from app.utils import related_futures_cache as rfc
from app.utils import season_market_discovery as smd
from tests.test_season_market_discovery_lat_p144 import (
    _event,
    _RecordingSession,
    _tier_rows,
)

HOUR = 3600
START = 1_900_000_000.0


class _ClockRedis:
    """get / setex over a dict, with keys that end when the clock passes them."""

    def __init__(self):
        self.now = START
        self.store: dict[str, tuple[float, str]] = {}

    def get(self, key):
        entry = self.store.get(key)
        return entry[1] if entry and self.now < entry[0] else None

    def setex(self, key, ttl, value):
        self.store[key] = (self.now + ttl, value)
        return True

    def pttl(self, key):
        entry = self.store.get(key)
        return int((entry[0] - self.now) * 1000) if entry and self.now < entry[0] else -2


@pytest.fixture
def rc(monkeypatch):
    client = _ClockRedis()
    monkeypatch.setattr(smd, "_client", lambda: client)
    monkeypatch.setattr(smd.time, "time", lambda: client.now)
    _another_process()
    yield client
    _another_process()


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
def test_the_list_is_still_there_after_a_quiet_spell(rc, finished, ids, quiet_hours, gone_after):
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "finished", "rows"),
    [
        ("completed", True, _tier_rows()),
        ("scheduled", False, _tier_rows()),
        ("completed", True, []),
        ("scheduled", False, []),
    ],
)
async def test_the_first_reader_after_five_quiet_hours_runs_no_scan(rc, status, finished, rows):
    """The real build of a game page's related markets, with its statements recorded."""
    smd.write("icehockey_nhl", finished, [r.id for r in rows])
    rc.now = START + 5 * HOUR
    _another_process()

    session = _RecordingSession(_event("icehockey_nhl", status=status), rows)
    days = -2 if finished else 2
    session.event.commence_time = datetime.now(timezone.utc) + timedelta(days=days)
    refreshed: list[str] = []
    with patch.object(
        events_route,
        "_serve_stale_and_refresh",
        side_effect=lambda name, _rebuild: refreshed.append(name) or True,
    ):
        await events_route._build_related_futures(session.event.id, session, debug=False)

    assert session.discovery_calls == 0
    # ...and the old list is replaced behind that reader.
    assert f"season_disc:icehockey_nhl:{int(finished)}" in refreshed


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
