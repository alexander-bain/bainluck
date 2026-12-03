"""Unit tests for #14426: team-futures savepoint rollback retry and favorites savepoint."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import DBAPIError

from app.routes import user as user_route


class _QueryCanceledError(Exception):
    sqlstate = "57014"


def _timeout_exc(msg: str = "canceling statement due to statement timeout") -> DBAPIError:
    return DBAPIError("SELECT 1", {}, _QueryCanceledError(msg))


@pytest.mark.asyncio
async def test_pg_capped_tx_retries_savepoint_rollback_once_on_statement_timeout(
    monkeypatch,
) -> None:
    """#14426: if ROLLBACK TO SAVEPOINT is interrupted by statement timeout, retry once."""
    rollback_calls = 0

    async def _flaky_rollback():
        nonlocal rollback_calls
        rollback_calls += 1
        if rollback_calls == 1:
            raise _timeout_exc()

    savepoint = SimpleNamespace(
        rollback=AsyncMock(side_effect=_flaky_rollback),
        commit=AsyncMock(),
    )
    mock_db = MagicMock()
    mock_db.begin_nested = AsyncMock(return_value=savepoint)
    restored: list[str] = []

    monkeypatch.setattr(user_route, "_get_local_timeout_pg", AsyncMock(return_value="30s"))
    monkeypatch.setattr(user_route, "_set_local_timeout_pg", AsyncMock())

    async def _fake_restore(_db, prev):
        restored.append(prev)

    monkeypatch.setattr(user_route, "_restore_local_timeout_pg", _fake_restore)

    with pytest.raises(RuntimeError, match="inner-timeout"):
        async with user_route._pg_capped_tx(mock_db, True, 8000):
            raise RuntimeError("inner-timeout")

    assert rollback_calls == 2
    assert savepoint.commit.await_count == 0
    assert restored == ["30s"]


@pytest.mark.asyncio
async def test_pg_capped_tx_does_not_mask_inner_error_when_retry_fails(monkeypatch) -> None:
    """#14426: even if both savepoint rollbacks fail, raise the original exception and log."""
    savepoint = SimpleNamespace(
        rollback=AsyncMock(side_effect=[_timeout_exc(), RuntimeError("still dead")]),
        commit=AsyncMock(),
    )
    mock_db = MagicMock()
    mock_db.begin_nested = AsyncMock(return_value=savepoint)

    monkeypatch.setattr(user_route, "_get_local_timeout_pg", AsyncMock(return_value="5s"))
    monkeypatch.setattr(user_route, "_set_local_timeout_pg", AsyncMock())
    monkeypatch.setattr(user_route, "_restore_local_timeout_pg", AsyncMock())

    with pytest.raises(ValueError, match="original-error"):
        async with user_route._pg_capped_tx(mock_db, True, 8000):
            raise ValueError("original-error")

    assert savepoint.rollback.await_count == 2


@pytest.mark.asyncio
async def test_fetch_favorite_team_ids_uses_savepoint_and_rolls_back_on_pg_timeout(
    monkeypatch,
) -> None:
    """#14426: favorites lookup wraps PG queries in a savepoint so timeouts roll back cleanly."""
    rollback_calls = 0

    async def _flaky_rb():
        nonlocal rollback_calls
        rollback_calls += 1
        if rollback_calls == 1:
            raise _timeout_exc()

    savepoint = SimpleNamespace(
        rollback=AsyncMock(side_effect=_flaky_rb),
        commit=AsyncMock(),
    )
    mock_db = MagicMock()
    mock_db.begin_nested = AsyncMock(return_value=savepoint)
    mock_db.execute = AsyncMock(side_effect=_timeout_exc())

    monkeypatch.setattr(user_route, "_is_postgresql_session", lambda _db: True)
    fake_user = SimpleNamespace(id=14426)

    with pytest.raises(user_route.TeamFuturesTimeoutError) as exc_info:
        await user_route.get_team_futures(limit=20, user=fake_user, db=mock_db)

    assert exc_info.value.status_code == 503
    assert mock_db.begin_nested.await_count == 1
    assert rollback_calls == 2
    assert savepoint.commit.await_count == 0


@pytest.mark.asyncio
async def test_fetch_favorite_team_ids_commits_savepoint_on_pg_success(monkeypatch) -> None:
    """#14426: normal PG favorites query commits its savepoint and returns team IDs."""
    savepoint = SimpleNamespace(rollback=AsyncMock(), commit=AsyncMock())
    fav_res = MagicMock()
    fav_res.all.return_value = [(10,), (20,)]
    mock_db = MagicMock()
    mock_db.begin_nested = AsyncMock(return_value=savepoint)
    mock_db.execute = AsyncMock(return_value=fav_res)

    monkeypatch.setattr(user_route, "_is_postgresql_session", lambda _db: True)
    with patch.object(
        user_route,
        "_query_team_futures",
        AsyncMock(return_value={"items": [], "teams": [], "team_ids": [10, 20], "total_count": 0}),
    ):
        payload = await user_route.get_team_futures(
            limit=20, user=SimpleNamespace(id=14427), db=mock_db
        )

    assert payload["team_ids"] == [10, 20]
    assert savepoint.commit.await_count == 1
    assert savepoint.rollback.await_count == 0
