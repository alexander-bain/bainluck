"""Guards for #15228 (725: D, Call 246 — off-request bet_check_yes_pct on GET /api/guess/today)."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import FunnelStepCounter
from app.services import get_db_rw
from app.services.database import Base
from app.utils.guess_bet_check import (
    BET_CHECK_YES_PCT_CACHE_KEY,
    BET_CHECK_YES_PCT_CACHE_TTL_S,
    compute_bet_check_yes_pct,
    get_cached_bet_check_yes_pct,
    parse_cached_bet_check_yes_pct,
    refresh_bet_check_yes_pct_cache,
)

TEST_DAY = date(2025, 11, 15)


class _ScalarResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class _LocalAsyncSession:
    """Minimal AsyncSession adapter over in-memory SQLite for unit tests."""

    def __init__(self, sync_session, *, fail_on_execute: bool = False):
        self._session = sync_session
        self._fail_on_execute = fail_on_execute

    async def execute(self, stmt, *args, **kwargs):
        if self._fail_on_execute:
            raise RuntimeError("simulated db read failure")
        return self._session.execute(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        if self._fail_on_execute:
            raise RuntimeError("simulated db read failure")
        return _ScalarResult(self._session.scalars(stmt, *args, **kwargs).all())


class _FakeSyncRedis:
    def __init__(self, initial: dict[str, tuple[str, int | None]] | None = None):
        self.store: dict[str, tuple[str, int | None]] = dict(initial or {})
        self.deleted: list[str] = []

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.store[key] = (value, ex)

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.store.pop(key, None)


class _FakeAsyncRedis:
    def __init__(self, value: object = None, *, error: Exception | None = None):
        self._value = value
        self._error = error

    async def get(self, key: str):
        if self._error is not None:
            raise self._error
        return self._value


def test_compute_bet_check_yes_pct_thresholds_and_rounding():
    assert compute_bet_check_yes_pct(13, 43) == 23
    assert compute_bet_check_yes_pct(2, 60) is None
    assert compute_bet_check_yes_pct(5, 5) is None
    assert compute_bet_check_yes_pct(3, 27) == 10
    assert compute_bet_check_yes_pct(29, 0) is None
    assert compute_bet_check_yes_pct(-1, 50) is None


def test_parse_cached_bet_check_yes_pct_rejects_invalid_and_boolean_values():
    assert parse_cached_bet_check_yes_pct(b'{"pct":23}') == 23
    assert parse_cached_bet_check_yes_pct('{"pct":100}') == 100
    assert parse_cached_bet_check_yes_pct('{"pct":null}') is None
    assert parse_cached_bet_check_yes_pct('{"pct":9}') is None
    assert parse_cached_bet_check_yes_pct('{"pct":101}') is None
    assert parse_cached_bet_check_yes_pct('{"pct":true}') is None
    assert parse_cached_bet_check_yes_pct("not json") is None


@pytest.mark.asyncio
async def test_refresh_bet_check_yes_pct_cache_aggregates_doors_and_clears_on_db_error():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        session.add_all(
            [
                # Inside 30-day window across G, S, E doors and campaigns -> 13 yes, 43 no
                FunnelStepCounter(
                    day_pt=TEST_DAY,
                    door="G",
                    step="bet_check_yes",
                    app_version="web",
                    campaign="none",
                    count=9,
                ),
                FunnelStepCounter(
                    day_pt=TEST_DAY - timedelta(days=5),
                    door="S",
                    step="bet_check_yes",
                    app_version="1.0.10",
                    campaign="none",
                    count=3,
                ),
                FunnelStepCounter(
                    day_pt=TEST_DAY - timedelta(days=29),
                    door="E",
                    step="bet_check_yes",
                    app_version="web",
                    campaign="test",
                    count=1,
                ),
                FunnelStepCounter(
                    day_pt=TEST_DAY,
                    door="G",
                    step="bet_check_no",
                    app_version="web",
                    campaign="m01",
                    count=30,
                ),
                FunnelStepCounter(
                    day_pt=TEST_DAY - timedelta(days=10),
                    door="S",
                    step="bet_check_no",
                    app_version="1.0.10",
                    campaign="none",
                    count=13,
                ),
                # Outside 30-day window (30 days earlier = 31st day) and unrelated steps: excluded
                FunnelStepCounter(
                    day_pt=TEST_DAY - timedelta(days=30),
                    door="G",
                    step="bet_check_yes",
                    app_version="web",
                    campaign="none",
                    count=99,
                ),
                FunnelStepCounter(
                    day_pt=TEST_DAY,
                    door="G",
                    step="arrived",
                    app_version="web",
                    campaign="none",
                    count=500,
                ),
            ]
        )
        session.commit()

        fake_redis = _FakeSyncRedis()
        res = await refresh_bet_check_yes_pct_cache(
            _LocalAsyncSession(session),
            redis_cli=fake_redis,
            target_end=TEST_DAY,
        )
        assert res["status"] == "ok"
        assert res["bet_check_yes_pct"] == 23
        assert res["yes_total"] == 13
        assert res["no_total"] == 43
        raw, ttl = fake_redis.store[BET_CHECK_YES_PCT_CACHE_KEY]
        assert json.loads(raw) == {"pct": 23}
        assert ttl == BET_CHECK_YES_PCT_CACHE_TTL_S

        # A DB read error deletes any previously cached number so GET never serves a stale pct.
        err_res = await refresh_bet_check_yes_pct_cache(
            _LocalAsyncSession(session, fail_on_execute=True),
            redis_cli=fake_redis,
            target_end=TEST_DAY,
        )
        assert err_res["status"] == "error"
        assert err_res["bet_check_yes_pct"] is None
        assert BET_CHECK_YES_PCT_CACHE_KEY not in fake_redis.store
        assert BET_CHECK_YES_PCT_CACHE_KEY in fake_redis.deleted


@pytest.mark.asyncio
async def test_get_cached_bet_check_yes_pct_fails_closed_to_none_on_error():
    assert await get_cached_bet_check_yes_pct(_FakeAsyncRedis(b'{"pct":23}')) == 23
    assert await get_cached_bet_check_yes_pct(_FakeAsyncRedis(None)) is None
    assert (
        await get_cached_bet_check_yes_pct(
            _FakeAsyncRedis(error=RuntimeError("redis down"))
        )
        is None
    )


@pytest.mark.asyncio
async def test_get_today_guess_pack_serves_cached_pct_without_funnel_query(monkeypatch):
    import app.routes.guess as guess_route

    edition = SimpleNamespace(
        day_pt=TEST_DAY,
        edition_code="BL-TEST",
        frozen_at=datetime(2025, 11, 15, 8, 5, tzinfo=timezone.utc),
        pack_json={"cards": []},
        source_snapshot=[],
    )

    async def _fake_edition(_db, _day):
        return edition

    class _NoQuerySession:
        pass

    async def _override_db():
        yield _NoQuerySession()

    monkeypatch.setattr(guess_route, "get_or_freeze_daily_edition", _fake_edition)
    monkeypatch.setattr(guess_route, "attach_follow_targets_to_pack", lambda pack, _snap: pack)
    monkeypatch.setattr(guess_route, "today_pt", lambda: TEST_DAY)
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                monkeypatch.setattr(
                    guess_route,
                    "_get_async_rl_redis",
                    lambda: _FakeAsyncRedis(b'{"pct":23}'),
                )
                hit = await client.get("/api/guess/today")
                assert hit.status_code == 200
                assert hit.json()["bet_check_yes_pct"] == 23

                monkeypatch.setattr(
                    guess_route,
                    "_get_async_rl_redis",
                    lambda: _FakeAsyncRedis(None),
                )
                miss = await client.get("/api/guess/today")
                assert miss.status_code == 200
                assert miss.json()["bet_check_yes_pct"] is None

                monkeypatch.setattr(
                    guess_route,
                    "_get_async_rl_redis",
                    lambda: _FakeAsyncRedis(error=RuntimeError("redis down")),
                )
                err = await client.get("/api/guess/today")
                assert err.status_code == 200
                assert err.json()["bet_check_yes_pct"] is None
    finally:
        app.dependency_overrides.pop(get_db_rw, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("log_fails", [False, True])
async def test_refresh_task_also_logs_daily_returns_and_survives_a_log_failure(
    monkeypatch, log_fails
):
    import app.tasks.base as task_base
    from app.utils import guess_return_forecast
    from app.utils.guess_bet_check import run_refresh_bet_check_yes_pct

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    logged_days = []

    async def _log(_db, *, as_of_day):
        logged_days.append(as_of_day)
        if log_fails:
            raise RuntimeError("simulated db read failure")
        return 1

    monkeypatch.setattr(guess_return_forecast, "log_daily_return_counts", _log)
    try:
        with sessionmaker(engine)() as session:

            @asynccontextmanager
            async def _task_session():
                yield _LocalAsyncSession(session)

            monkeypatch.setattr(task_base, "get_task_session", _task_session)
            fake_redis = _FakeSyncRedis()
            res = await run_refresh_bet_check_yes_pct(target_end=TEST_DAY, redis_cli=fake_redis)
    finally:
        engine.dispose()

    assert res["status"] == "ok"
    assert logged_days == [TEST_DAY]
    assert BET_CHECK_YES_PCT_CACHE_KEY in fake_redis.store


def test_bet_check_yes_pct_beat_and_task_wiring(monkeypatch):
    import app.tasks as tasks_pkg
    from app.tasks import HEAVY_TASKS, _HEAVY_KEEP_ON_BACKGROUND, celery_app
    from app.utils import guess_bet_check

    task_name = "app.tasks.refresh_guess_bet_check_yes_pct"
    beat_name = "refresh-guess-bet-check-yes-pct"

    assert task_name in celery_app.tasks
    assert task_name in _HEAVY_KEEP_ON_BACKGROUND
    assert task_name not in HEAVY_TASKS

    entry = celery_app.conf.beat_schedule[beat_name]
    assert entry["task"] == task_name
    assert entry["options"]["queue"] == "background"
    assert entry["options"]["expires"] == 900
    assert entry["schedule"].minute == {4, 19, 34, 49}

    calls = []
    monkeypatch.setattr(tasks_pkg, "_tracked_run", lambda name, coro: calls.append((name, coro)))
    monkeypatch.setattr(guess_bet_check, "run_refresh_bet_check_yes_pct", lambda: ("sentinel",))
    tasks_pkg.refresh_guess_bet_check_yes_pct()
    assert calls == [("refresh_guess_bet_check_yes_pct", ("sentinel",))]
