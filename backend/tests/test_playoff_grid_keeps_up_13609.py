"""A championship grid somebody is reading is never an hour behind (#13609).

The hourly warm was the only thing that rebuilt it, so the grid could sit up to 65 minutes behind
the prices beside it on a league page. Now a read that finds the copy more than five minutes old
is still answered with that copy at once, and one such read starts one rebuild behind it.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import playoffs as pg
from app.tasks import refresh_playoff_grid
from app.utils import request_cache

# The task of the same name hides the module on the package.
pcp = importlib.import_module("app.tasks.precompute_category_pages")

MLB = "bainluck:category:playoffs:mlb"
LOCK = f"{MLB}:refreshing"
NOW = datetime(2020, 5, 1, 12, 0, tzinfo=timezone.utc)


class _Noon(datetime):
    """The route's clock, stopped: how long this file takes to run ages nothing."""

    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def _stopped_clock(monkeypatch):
    monkeypatch.setattr(pg, "datetime", _Noon)


def _copy(**built_ago) -> dict:
    grid = {"teams": [{"name": "Harbor City"}], "columns": [{"key": "championship"}]}
    if built_ago:
        grid["last_updated"] = (NOW - timedelta(**built_ago)).isoformat()
    return grid


class _Redis:
    """The three calls the route makes, with a real ``nx``."""

    def __init__(
        self, copy: dict, *, key: str = MLB, lock_error: Exception | None = None
    ):
        self.store = {key: json.dumps(copy)}
        self.lock_error = lock_error
        self.lock_ttls: list[int] = []

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, *, nx=False, ex=None):
        assert key.endswith(":refreshing"), "a read never writes the grid itself"
        if self.lock_error is not None:
            raise self.lock_error
        if nx and key in self.store:
            return None
        self.store[key] = value
        self.lock_ttls.append(ex)
        return True

    async def aclose(self):
        return None


async def _read(rc: _Redis, *, times: int = 1, slug: str = "mlb", send=None):
    """Read the grid ``times`` times; returns the answers and what was sent to the worker."""
    send = send or MagicMock()
    live_build = AsyncMock(
        side_effect=AssertionError("a reader with a copy never waits for a build")
    )
    with (
        patch("app.tasks.redis_state.get_async_redis_client", return_value=rc),
        patch.object(request_cache, "get_shared_async_redis", AsyncMock(return_value=rc)),
        patch.object(pg, "get_playoff_grid", live_build),
        patch.object(refresh_playoff_grid, "apply_async", send),
    ):
        answers = [
            await pg.get_playoff_grid_cached(slug, None, 10, False, MagicMock())
            for _ in range(times)
        ]
        while request_cache._background_tasks:
            await asyncio.gather(
                *request_cache._background_tasks, return_exceptions=True
            )
    return answers, send


async def test_ten_readers_of_an_aging_copy_get_it_at_once_and_start_one_rebuild():
    copy = _copy(minutes=6)
    rc = _Redis(copy)
    answers, send = await _read(rc, times=10)
    assert answers == [copy] * 10
    send.assert_called_once_with(args=["mlb"], expires=pg.GRID_REFRESH_AFTER_S)
    assert rc.lock_ttls == [pg.GRID_REFRESH_AFTER_S] == [300]


@pytest.mark.parametrize(
    "copy",
    [
        _copy(minutes=2),
        _copy(seconds=300),
        _copy(),  # no build time at all
        _copy() | {"last_updated": None},
        _copy() | {"last_updated": "this morning"},
        _copy()
        | {
            "last_updated": "2020-05-01T12:00:00"
        },  # no zone: not a moment we can compare
    ],
)
async def test_a_young_copy_or_one_without_a_readable_time_starts_nothing(copy):
    rc = _Redis(copy)
    answers, send = await _read(rc, times=3)
    assert answers == [copy] * 3
    send.assert_not_called()
    assert LOCK not in rc.store


async def test_any_redis_trouble_means_the_copy_and_no_rebuild():
    copy = _copy(minutes=6)
    answers, send = await _read(
        _Redis(copy, lock_error=ConnectionError("redis is away"))
    )
    assert answers == [copy]
    send.assert_not_called()


async def test_the_lock_uses_the_shared_connection_and_a_stuck_one_is_not_waited_for():
    copy = _copy(minutes=6)
    rc = _Redis(copy)
    rc.aclose = AsyncMock(side_effect=AssertionError("the shared connection stays open"))
    with patch.object(request_cache, "get_shared_async_redis", AsyncMock(return_value=rc)) as shared:
        with patch.object(refresh_playoff_grid, "apply_async", MagicMock()):
            assert await pg._start_one_grid_rebuild("mlb") is True
            assert await pg._start_one_grid_rebuild("mlb") is False
    assert shared.await_count == 2

    async def stuck(*_args, **_kwargs):
        await asyncio.sleep(60)

    rc.set = stuck
    with patch.object(request_cache, "get_shared_async_redis", AsyncMock(return_value=rc)):
        assert await asyncio.wait_for(pg._start_one_grid_rebuild("nba"), timeout=5) is False


async def test_a_worker_queue_that_refuses_still_costs_the_reader_nothing():
    copy = _copy(minutes=6)
    answers, send = await _read(
        _Redis(copy), send=MagicMock(side_effect=OSError("queue is away"))
    )
    assert answers == [copy]
    assert send.call_count == 1


async def test_the_name_that_reaches_the_worker_is_ours_and_never_the_address():
    rc = _Redis(_copy(minutes=6), key="bainluck:category:playoffs:ncaa-basketball")
    _answers, send = await _read(rc, slug="ncaab")
    send.assert_called_once_with(args=["ncaa-basketball"], expires=300)

    made_up = _Redis(_copy(minutes=6))
    with patch.object(request_cache, "get_shared_async_redis", AsyncMock(return_value=made_up)):
        assert await pg._start_one_grid_rebuild("mlb\nFAKE LOG LINE") is False
    assert list(made_up.store) == [MLB]


async def test_the_last_good_copy_keeps_its_own_refresh_and_starts_no_second_one():
    rc = _Redis(_copy(minutes=90), key=f"{MLB}:stale")
    with patch.object(pg, "_schedule_grid_refresh") as its_own:
        answers, send = await _read(rc)
    assert (answers[0]["teams"], answers[0]["stale"]) == (_copy()["teams"], True)
    its_own.assert_called_once_with("mlb")
    send.assert_not_called()
    assert LOCK not in rc.store


def test_the_address_still_takes_what_it_took():
    """The rebuild sits around the reader, and the web framework must see the reader's own inputs."""
    (route,) = [r for r in pg.router.routes if r.endpoint is pg.get_playoff_grid_cached]
    assert [p.name for p in route.dependant.path_params] == ["league_slug"]
    assert [p.name for p in route.dependant.query_params] == ["hours", "top", "debug"]


class _WorkerRedis:
    def __init__(self, strings: dict[str, str]):
        self.strings = strings

    def setex(self, key, _ttl, value):
        self.strings[key] = value


async def _rebuild(built, *, slug: str = "mlb"):
    """Run the worker's half against a made-up build; returns its summary and the stored copies."""
    good = json.dumps(_copy(minutes=6))
    rc = _WorkerRedis({MLB: good, f"{MLB}:stale": good})
    session = MagicMock()
    session.return_value.__aenter__ = AsyncMock()
    session.return_value.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=rc),
        patch("app.tasks.base.get_task_session", session),
        patch("app.routes.playoffs.get_playoff_grid", built),
        patch.object(
            pcp, "_warm_season_answers", AsyncMock(return_value={"outcome": "ok"})
        ),
    ):
        summary = await pcp._refresh_playoff_grid(slug)
    return summary, {k: v != good for k, v in rc.strings.items() if k.startswith(MLB)}


async def test_the_rebuild_replaces_both_copies():
    summary, replaced = await _rebuild(AsyncMock(return_value=_copy(seconds=1)))
    assert (summary["terminal"], summary["outcome"], summary["league"]) == (
        "complete",
        "ok",
        "mlb",
    )
    assert replaced == {MLB: True, f"{MLB}:stale": True}


@pytest.mark.parametrize(
    ("built", "terminal", "outcome"),
    [
        (AsyncMock(return_value={"teams": [], "columns": []}), "complete", "empty"),
        (AsyncMock(side_effect=RuntimeError("no database")), "failed", "error"),
        (AsyncMock(side_effect=asyncio.TimeoutError), "failed", "timeout"),
    ],
)
async def test_an_empty_or_broken_rebuild_leaves_the_good_copy_in_place(
    built, terminal, outcome
):
    summary, replaced = await _rebuild(built)
    assert (summary["terminal"], summary["outcome"]) == (terminal, outcome)
    assert replaced == {MLB: False, f"{MLB}:stale": False}


async def test_a_league_we_do_not_have_is_not_built():
    built = AsyncMock(side_effect=AssertionError("built a league that does not exist"))
    summary, _replaced = await _rebuild(built, slug="moon-league")
    assert summary == {"terminal": "skipped", "reason": "unknown_league"}


async def test_the_hourly_pass_and_a_readers_rebuild_are_the_same_code():
    one = AsyncMock(
        side_effect=lambda _rc, slug, _deadline: {
            "outcome": "ok" if slug == "mlb" else "empty"
        }
    )
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=MagicMock()),
        patch.object(pcp, "GRID_WARM_LEAGUES", ["nba", "mlb"]),
        patch.object(pcp, "_warm_one_grid", one),
    ):
        assert await pcp._precompute_grids() == ["mlb"]
        assert (await pcp._refresh_playoff_grid("mlb"))["outcome"] == "ok"
    assert [call.args[1] for call in one.await_args_list] == ["nba", "mlb", "mlb"]


def test_the_task_runs_on_the_background_worker_inside_its_own_limits():
    from app.tasks import celery_app

    assert celery_app.conf.task_routes["app.tasks.refresh_playoff_grid"] == {
        "queue": "background"
    }
    assert pcp.GRID_REFRESH_TIMEOUT_S < refresh_playoff_grid.soft_time_limit
    assert refresh_playoff_grid.soft_time_limit < refresh_playoff_grid.time_limit
    assert (
        refresh_playoff_grid.time_limit < pg.GRID_REFRESH_AFTER_S
    )  # one at a time per league


def test_it_waits_its_turn_beside_the_discover_base_build():
    from celery.exceptions import Retry

    ran = MagicMock(side_effect=lambda _name, coro: coro.close())
    with (
        patch.object(pcp, "discover_base_running", return_value=True),
        patch("app.tasks._tracked_run", ran),
        patch.object(refresh_playoff_grid, "retry", side_effect=Retry()) as retry,
        pytest.raises(Retry),
    ):
        refresh_playoff_grid.run("mlb")
    retry.assert_called_once()
    ran.assert_not_called()
