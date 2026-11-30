"""#14011 — Guard tests for `/api/me/team-futures` & `/api/shared/team-futures` statement timeout handling and L1 market-ID chunking."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.exc import DBAPIError

from app.dependencies.auth import get_current_user
from app.main import app
from app.routes import user as user_route
from app.services.database import get_db
from app.utils import team_futures_shared_cache as sc_mod


class QueryCanceledError(Exception):
    """Stand-in for asyncpg.QueryCanceledError recognized by ``is_statement_timeout``."""


def _wrapped_timeout_exc() -> DBAPIError:
    cause = QueryCanceledError("canceling statement due to statement timeout")
    return DBAPIError("SELECT ...", {}, cause)


def _mock_result(rows: list) -> MagicMock:
    res = MagicMock()
    res.all.return_value = rows
    return res


@pytest.fixture(autouse=True)
def _clean_team_futures_caches():
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()
    yield
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()


@pytest.mark.asyncio
async def test_me_and_shared_team_futures_return_503_json_on_statement_timeout_never_500():
    """Statement timeout inside `_query_team_futures` returns 503 JSON (not 500) and skips cache."""
    fake_user = SimpleNamespace(id=14011)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,), (2,)]))

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with patch.object(
                user_route,
                "_query_team_futures",
                AsyncMock(side_effect=_wrapped_timeout_exc()),
            ):
                r_me = await client.get("/api/me/team-futures?limit=100")
                r_sh = await client.get("/api/shared/team-futures?team_ids=1,2&limit=50")

            assert r_me.status_code == 503
            assert isinstance(r_me.json().get("detail"), str) and r_me.json()["detail"].strip()
            assert r_sh.status_code == 503
            assert isinstance(r_sh.json().get("detail"), str) and r_sh.json()["detail"].strip()
            assert user_route._team_futures_cache == {}
            assert user_route._shared_team_futures_cache == {}

            ok_payload = {"items": [{"market_id": 42, "probability": 0.35}], "teams": [], "team_ids": [1, 2], "total_count": 1}
            with patch.object(
                user_route,
                "_query_team_futures",
                AsyncMock(return_value=ok_payload),
            ):
                r_me_ok = await client.get("/api/me/team-futures?limit=100")
                r_sh_ok = await client.get("/api/shared/team-futures?team_ids=1,2&limit=50")
            assert r_me_ok.status_code == 200
            assert r_sh_ok.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_me_team_futures_returns_503_when_favorites_query_times_out():
    """Statement timeout on the initial `UserFavorite` lookup also answers 503 JSON, never 500."""
    fake_user = SimpleNamespace(id=14012)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(side_effect=_wrapped_timeout_exc())

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/me/team-futures?limit=100")
        assert resp.status_code == 503
        assert isinstance(resp.json().get("detail"), str) and resp.json()["detail"].strip()
        assert user_route._team_futures_cache == {}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_non_timeout_errors_still_propagate_and_timeout_is_screen_subclass():
    """Only statement timeouts become 503; real bugs are never masked, and TeamFuturesTimeoutError degrades team pages."""
    assert issubclass(user_route.TeamFuturesTimeoutError, user_route.TeamFuturesScreenUnavailableError)
    fake_user = SimpleNamespace(id=14013)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,)]))

    with patch.object(
        user_route,
        "_query_team_futures",
        AsyncMock(side_effect=RuntimeError("unexpected failure")),
    ):
        with pytest.raises(RuntimeError, match="unexpected failure"):
            await user_route.get_team_futures(limit=20, user=fake_user, db=mock_db)


def test_open_fk_markets_l1_cache_roundtrip_and_clear(monkeypatch):
    """L1 RAM cache isolates engines, enforces 60s TTL, and clears via shared helper."""
    clock = [5000.0]
    monkeypatch.setattr(sc_mod.time, "monotonic", lambda: clock[0])

    sc_mod.write_open_fk_markets_l1(101, {"basketball": (1, 2), None: (3,)})
    assert sc_mod.read_open_fk_markets_l1(101) == {"basketball": (1, 2), None: (3,)}
    assert sc_mod.read_open_fk_markets_l1(202) is None

    clock[0] += 61.0
    assert sc_mod.read_open_fk_markets_l1(101) is None

    sc_mod.write_open_fk_markets_l1(101, {"hockey": (9,)})
    sc_mod.clear_team_futures_shared_cache()
    assert sc_mod.read_open_fk_markets_l1(101) is None


def test_format_team_futures_stage_timings_allowlists_and_drops_free_text():
    """Diagnostic formatter emits only fixed stage names and integer durations/counts."""
    msg = user_route._format_team_futures_stage_timings(
        {
            "active_stage": "fk_stmt",
            "active_stage_ms": 8001,
            "teams_load": 14,
            "rows1": 35,
            "user_secret": "do-not-log-this",
            "open_fk_count": True,
        },
        total_ms=8025,
    )
    assert "total_ms=8025" in msg
    assert "active_stage=fk_stmt" in msg
    assert "active_stage_ms=8001" in msg
    assert "teams_load=14ms" in msg
    assert "rows1=35" in msg
    assert "user_secret" not in msg
    assert "do-not-log-this" not in msg
    assert "open_fk_count" not in msg

    sanitized = user_route._format_team_futures_stage_timings(
        {"active_stage": "arbitrary_user_input\ninjected"},
        total_ms=10,
    )
    assert "active_stage=none" in sanitized
    assert "injected" not in sanitized


@pytest.mark.asyncio
async def test_timeout_logs_active_stage_from_query_and_favorites(caplog):
    """Timeouts log the active stage + elapsed stage ms for both routes and never cache."""
    team_row = SimpleNamespace(
        id=1,
        sport_id=10,
        name="Boston Celtics",
        espn_id="2",
        logo_url_small=None,
        logo_url=None,
        primary_color=None,
        alternate_names=None,
        roster_players=None,
    )

    class _StageTimeoutDB:
        def __init__(self, *, fail_on: str):
            self.fail_on = fail_on

        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "user_favorites" in sql:
                if self.fail_on == "favorites":
                    raise _wrapped_timeout_exc()
                return _mock_result([(1,)])
            if "FROM teams" in sql:
                return _mock_result([(team_row, "basketball_nba")])
            if "FROM futures_outcomes" in sql and self.fail_on == "fk_stmt":
                raise _wrapped_timeout_exc()
            return _mock_result([])

    fake_user = SimpleNamespace(id=14019)
    caplog.set_level(logging.WARNING, logger=user_route.logger.name)

    app.dependency_overrides[get_current_user] = lambda: fake_user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            app.dependency_overrides[get_db] = lambda: _StageTimeoutDB(fail_on="fk_stmt")
            r_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=50")
            assert r_sh.status_code == 503

            app.dependency_overrides[get_db] = lambda: _StageTimeoutDB(fail_on="favorites")
            r_me = await client.get("/api/me/team-futures?limit=50")
            assert r_me.status_code == 503
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    msgs = [rec.getMessage() for rec in caplog.records]
    sh_logs = [m for m in msgs if m.startswith("shared/team-futures timed out")]
    me_logs = [m for m in msgs if m.startswith("me/team-futures timed out")]
    assert len(sh_logs) == 1
    assert "active_stage=fk_stmt" in sh_logs[0]
    assert "active_stage_ms=" in sh_logs[0]
    assert "teams_load=" in sh_logs[0]
    assert len(me_logs) == 1
    assert "active_stage=favorites" in me_logs[0]
    assert "active_stage_ms=" in me_logs[0]
    assert user_route._shared_team_futures_cache == {}
    assert user_route._team_futures_cache == {}


@pytest.mark.asyncio
async def test_slow_200_logs_stage_timings_and_fast_200_does_not(monkeypatch, caplog):
    """Slow 200 responses emit per-stage logs while fast responses stay quiet."""
    clock = [100.0]

    async def _query_and_advance(team_ids, db, limit=20, timings=None):
        if timings is not None:
            timings["teams_load"] = 12
            timings["fk_stmt"] = 1800
            timings["active_stage"] = "none"
        clock[0] += 1.8 if limit == 50 else 0.1
        return {"items": [], "teams": [], "team_ids": list(team_ids), "total_count": 0}

    monkeypatch.setattr(user_route.time, "perf_counter", lambda: clock[0])
    fake_user = SimpleNamespace(id=14020)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,)]))

    caplog.set_level(logging.WARNING, logger=user_route.logger.name)
    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with patch.object(user_route, "_query_team_futures", side_effect=_query_and_advance):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r_slow_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=50")
                r_fast_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=20")
                r_slow_me = await client.get("/api/me/team-futures?limit=50")
                r_fast_me = await client.get("/api/me/team-futures?limit=20")
            assert r_slow_sh.status_code == 200 and r_fast_sh.status_code == 200
            assert r_slow_me.status_code == 200 and r_fast_me.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    msgs = [rec.getMessage() for rec in caplog.records]
    slow_sh = [m for m in msgs if m.startswith("shared/team-futures slow")]
    slow_me = [m for m in msgs if m.startswith("me/team-futures slow")]
    assert len(slow_sh) == 1
    assert "total_ms=1800" in slow_sh[0] and "fk_stmt=1800ms" in slow_sh[0]
    assert len(slow_me) == 1
    assert "total_ms=1800" in slow_me[0] and "fk_stmt=1800ms" in slow_me[0]
