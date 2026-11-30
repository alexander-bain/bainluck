"""#14011 — Guard tests for `/api/me/team-futures` & `/api/shared/team-futures` statement timeout handling and L1 market-ID chunking."""

from __future__ import annotations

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
