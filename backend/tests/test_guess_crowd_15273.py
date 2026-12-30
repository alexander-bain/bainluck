"""The average to beat on the first ten cards of the Daily (#15273)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routes import guess, guess_crowd, guess_funnel
from app.services import get_db_rw
from app.services.durable_snapshots import STATUS_CAS_MISS
from app.utils.durable_state import EnvelopeRead

URL = "/api/guess/crowd"
NOW = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)  # 1:00 PM PT
TODAY = date(2025, 6, 15)

SIDE = {"kind": "side", "answer": 70}
FOUR = {"kind": "four", "options": [10, 30, 50, 70], "answer": 30}
SLIDER = {"kind": "chance", "answer": 40}
PACK = {"cards": [SIDE] * 5 + [FOUR] * 5 + [SLIDER] * 5}


def answers(right: int) -> list[int]:
    """A finished game with this many of the first ten right."""
    best = [1] * 5 + [1] * 5
    return [pick if i < right else 0 for i, pick in enumerate(best)] + [50] * 5


class _Store:
    """The durable table in memory, with the generation check the real one makes."""

    def __init__(self):
        self.held = {}
        self.misses = 0
        self.read_status = None
        self.write_status = None
        self.unreadable = set()

    async def read(self, _db, identity, **_kwargs):
        envelope = self.held.get(identity)
        if identity in self.unreadable:
            return EnvelopeRead(status="unavailable", tier="durable")
        status = self.read_status or ("ok" if envelope else "missing")
        return EnvelopeRead(status=status, tier="durable", envelope=envelope)

    async def publish(self, _db, envelope, *, expected_generation):
        if self.write_status is not None:
            return {"status": self.write_status}
        current = self.held.get(envelope.identity)
        if self.misses > 0 or (current.generation if current else None) != expected_generation:
            self.misses = max(0, self.misses - 1)
            return {"status": STATUS_CAS_MISS}
        self.held[envelope.identity] = envelope
        return {"status": "ok"}

    def counts(self, day=TODAY):
        envelope = self.held.get(guess_crowd.snapshot_identity(day))
        return envelope.payload["right_of_10"] if envelope else None


class _Db:
    """Finished games by day, as the two reads of the past week see them."""

    def __init__(self):
        self.games = {}
        self.reads = 0

    async def execute(self, statement):
        self.reads += 1
        rows = (
            [SimpleNamespace(day_pt=day, pack_json=PACK) for day in self.games]
            if "guess_daily_editions" in str(statement)
            else [
                SimpleNamespace(day_pt=day, answers=picks, step_times=times)
                for day, games in self.games.items()
                for picks, times in games
            ]
        )
        return SimpleNamespace(all=lambda: rows)


@pytest.fixture
def world():
    guess_crowd._reset_caches_for_tests()
    store, db = _Store(), _Db()
    app = FastAPI()
    app.include_router(guess_crowd.router)

    async def _db():
        yield db

    app.dependency_overrides[get_db_rw] = _db
    with patch.object(guess_funnel, "_now_utc", return_value=NOW), \
         patch.object(guess_crowd, "read_snapshot", side_effect=store.read), \
         patch.object(guess_crowd, "publish_cas_snapshot", side_effect=store.publish), \
         patch.object(guess, "_get_daily_rate_limit_salt", new=AsyncMock(return_value="salt")), \
         patch.object(guess, "_hit_window", new=AsyncMock(return_value=1)) as hits:
        yield SimpleNamespace(client=TestClient(app), store=store, db=db, hits=hits)
    guess_crowd._reset_caches_for_tests()


def send(world, right, day=TODAY):
    return world.client.post(URL, json={"day": day.isoformat(), "cards": 10, "right": right})


def crowd(world, day=TODAY):
    return world.client.get(URL, params={"day": day.isoformat()})


def finished(right, times=(1, 2, 3)):
    return (answers(right), list(times))


def test_a_player_adds_one_to_the_day_and_nothing_about_themselves(world, caplog):
    with caplog.at_level("INFO", logger=guess_crowd.logger.name):
        assert send(world, 4).status_code == 202
        assert send(world, 7).status_code == 202
        assert send(world, 7).status_code == 202
    assert world.store.counts() == [0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 0]
    envelope = world.store.held[guess_crowd.snapshot_identity(TODAY)]
    assert set(envelope.payload) == {"right_of_10"}
    assert caplog.records[-1].getMessage() == "guess_crowd_count day_pt=2025-06-15 players=3 right=18"


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 7},
        {"answers": [1]},
        {"right": 11},
        {"right": -1},
        {"right": 4.5},
        {"right": True},
        {"cards": 5},
        {"day": "2025-06-13"},
        {"day": "2025-06-16"},
    ],
)
def test_anything_else_is_refused(world, extra):
    body = {"day": TODAY.isoformat(), "cards": 10, "right": 4, **extra}
    assert world.client.post(URL, json=body).status_code == 422
    assert world.store.held == {}


def test_a_script_cannot_move_the_average(world):
    world.hits.return_value = guess_crowd.SEND_LIMIT + 1
    assert send(world, 10).status_code == 429
    assert world.store.held == {}


def test_a_lost_race_is_tried_again_and_a_failed_read_writes_nothing(world):
    world.store.misses = 2
    assert send(world, 5).status_code == 202
    world.store.read_status = "unavailable"
    assert send(world, 5).status_code == 503
    world.store.read_status, world.store.write_status = None, "error"
    assert send(world, 5).status_code == 503
    assert sum(world.store.counts()) == 1


def test_todays_average_from_the_twenty_fifth_player_on(world):
    yesterday = TODAY - timedelta(days=1)
    world.db.games = {yesterday: [finished(8, (i, 0, 0)) for i in range(40)]}
    for _ in range(24):
        send(world, 4)
    assert crowd(world).json() == {
        "day": "2025-06-15", "cards": 10, "source": "week", "players": 40, "right": 320,
    }
    guess_crowd._reset_caches_for_tests()
    send(world, 9)
    assert crowd(world).json() == {
        "day": "2025-06-15", "cards": 10, "source": "today", "players": 25, "right": 105,
    }


def test_the_week_counts_each_finished_game_once_where_a_day_has_no_count(world):
    yesterday, before = TODAY - timedelta(days=1), TODAY - timedelta(days=2)
    world.db.games = {
        # One game sent to two groups, and one that can't be read.
        yesterday: [finished(6), finished(6), ([1, 1], [0, 0, 0])],
        before: [finished(2, (i, 0, 0)) for i in range(3)],
    }
    # Yesterday thirty people got to card 10, and one of them finished.
    for _ in range(30):
        assert send(world, 5, day=yesterday).status_code == 202
    assert crowd(world).json() == {
        "day": "2025-06-15", "cards": 10, "source": "week", "players": 33, "right": 156,
    }


def test_a_day_with_a_count_never_reads_the_board(world):
    # The board can hold a game from a tab opened to look at a version. Here it would be the 25th.
    yesterday = TODAY - timedelta(days=1)
    world.db.games = {yesterday: [finished(5, (i, 0, 0)) for i in range(25)]}
    for _ in range(24):
        send(world, 5, day=yesterday)
    assert crowd(world).json()["source"] == "none"
    send(world, 5, day=yesterday)
    guess_crowd._reset_caches_for_tests()
    assert crowd(world).json()["players"] == 25


@pytest.mark.parametrize("back", [0, 1, 7])
def test_a_count_that_cannot_be_read_is_no_crowd_and_is_not_held(world, back):
    day = TODAY - timedelta(days=back)
    world.db.games = {TODAY - timedelta(days=n): [finished(5, (i, 0, 0)) for i in range(25)] for n in (1, 7)}
    world.store.unreadable = {guess_crowd.snapshot_identity(day)}
    assert crowd(world).status_code == 503
    world.store.unreadable = set()
    assert crowd(world).json()["players"] == 50


def test_too_few_games_is_no_crowd_and_never_a_made_up_one(world):
    send(world, 5)
    assert crowd(world).json() == {
        "day": "2025-06-15", "cards": 10, "source": "none", "players": 0, "right": 0,
    }


def test_the_reply_is_held_for_a_minute_and_other_days_are_closed(world):
    assert crowd(world).headers["Cache-Control"] == "public, max-age=60"
    reads = world.db.reads
    crowd(world)
    assert world.db.reads == reads
    assert crowd(world, TODAY + timedelta(days=1)).status_code == 404
    assert crowd(world, TODAY - timedelta(days=2)).status_code == 404


def test_only_ten_tap_cards_make_a_score_out_of_ten():
    assert guess_crowd.right_of_first_ten(PACK, answers(7)) == 7
    assert guess_crowd.right_of_first_ten(PACK, answers(7)[:10]) is None
    assert guess_crowd.right_of_first_ten({"cards": [SLIDER] * 15}, [50] * 15) is None
    assert guess_crowd.right_of_first_ten(None, answers(7)) is None


def test_the_app_serves_the_route():
    from app.main import app

    assert {
        method
        for route in app.routes
        if getattr(route, "path", None) == URL
        for method in route.methods
    } >= {"GET", "POST"}
