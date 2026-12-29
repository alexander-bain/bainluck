"""Offline regression tests for #16877: prevent long-held transactions across I/O.

Covers:
1. `build_connect_args` / `_get_task_engine` / `get_task_session` thread optional
   `idle_in_transaction_session_timeout_ms` as a string startup setting without
   changing unarmed engines (preserving #4482).
2. `_backfill_candlestick_snapshots` (`app/tasks/kalshi.py`) commits and closes
   its initial `futures_outcomes` read before touching Redis or Kalshi HTTP,
   runs every `service.get_events(...)` and `asyncio.sleep(...)` call with NO
   DB session open, and uses bounded short write transactions per page plus the
   closing reset.
3. `_backfill_polymarket_winners_from_api` (`app/tasks/backfill_winners.py`)
   Phase B runs every `service.get_event_by_id(...)` and `asyncio.sleep(...)`
   call with NO DB session open, then opens a short bounded write transaction
   only when payloads were fetched.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.services.database as db_mod
import app.tasks.base as task_base

PROD_URL = "postgresql+asyncpg://u:p@ec2-1-2-3-4.compute.amazonaws.com:5432/d"
SQLITE_URL = "sqlite+aiosqlite:///:memory:"

kalshi_mod = importlib.import_module("app.tasks.kalshi")
bw_mod = importlib.import_module("app.tasks.backfill_winners")


def test_idle_in_transaction_timeout_is_opt_in_and_forwarded(monkeypatch):
    default_args = db_mod.build_connect_args(PROD_URL)
    assert "idle_in_transaction_session_timeout" not in default_args["server_settings"]

    armed = db_mod.build_connect_args(
        PROD_URL, idle_in_transaction_session_timeout_ms=30_000
    )
    assert armed["server_settings"]["idle_in_transaction_session_timeout"] == "30000"
    assert isinstance(
        armed["server_settings"]["idle_in_transaction_session_timeout"], str
    )

    sqlite_args = db_mod.build_connect_args(
        SQLITE_URL, idle_in_transaction_session_timeout_ms=30_000
    )
    assert "server_settings" not in sqlite_args

    captured = {}
    monkeypatch.setattr(
        task_base,
        "create_async_engine",
        lambda url, **kwargs: captured.update(kwargs) or object(),
    )
    monkeypatch.setattr(task_base, "DATABASE_URL", PROD_URL)
    task_base._get_task_engine(idle_in_transaction_session_timeout_ms=45_000)
    assert (
        captured["connect_args"]["server_settings"][
            "idle_in_transaction_session_timeout"
        ]
        == "45000"
    )


def test_get_task_session_rejects_idle_timeout_on_lent_engine():
    async def _run():
        async with task_base.get_task_session(
            idle_in_transaction_session_timeout_ms=10_000, engine=object()
        ):
            pass

    with pytest.raises(ValueError, match="lent engine"):
        asyncio.run(_run())


_FROZEN_NOW = datetime(2030, 6, 15, 18, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)


def test_kalshi_candlestick_backfill_never_holds_session_during_http_or_sleep(
    monkeypatch,
):
    state = {"active_sessions": 0, "sessions_opened": 0, "timeouts": [], "commits": 0}
    sql_seen: list[str] = []

    class _FakeRes:
        rowcount = 1

        def fetchall(self):
            return [("KXTEST",)]

        def all(self):
            return [(101,)]

    class _FakeSession:
        async def execute(self, stmt, params=None):
            sql_seen.append(str(stmt))
            return _FakeRes()

        async def commit(self):
            state["commits"] += 1

    class _Ctx:
        def __init__(self, **kwargs):
            state["timeouts"].append(kwargs.get("idle_in_transaction_session_timeout_ms"))

        async def __aenter__(self):
            state["active_sessions"] += 1
            state["sessions_opened"] += 1
            return _FakeSession()

        async def __aexit__(self, *_exc):
            state["active_sessions"] -= 1
            return False

    class _FakeKalshi:
        def __init__(self):
            self.calls = 0

        async def get_events(self, **kwargs):
            assert state["active_sessions"] == 0, (
                "DB session must be closed before Kalshi HTTP request"
            )
            self.calls += 1
            if self.calls == 1:
                return (
                    [
                        {
                            "markets": [
                                {
                                    "ticker": "KXTEST-A",
                                    "status": "settled",
                                    "result": "yes",
                                    "previous_price_dollars": "0.42",
                                    "volume_fp": "120",
                                    "close_time": datetime(
                                        2030, 6, 15, 18, 0, tzinfo=timezone.utc
                                    ).isoformat(),
                                }
                            ]
                        }
                    ],
                    "next-cursor",
                )
            return ([], None)

        async def close(self):
            return None

    class _FakeRedis:
        def get(self, key):
            assert state["active_sessions"] == 0, (
                "DB session must be closed before Redis cursor read"
            )
            return None

        def set(self, key, val, ex=None):
            assert state["active_sessions"] == 0
            return True

    async def _fake_sleep(_s):
        assert state["active_sessions"] == 0, (
            "DB session must be closed before asyncio.sleep"
        )

    import app.services.kalshi_api as kalshi_api
    import app.services.futures_chart_cache as fcc
    import app.tasks.redis_state as redis_state

    monkeypatch.setattr(kalshi_mod, "datetime", _FrozenDatetime, raising=False)
    monkeypatch.setattr(kalshi_mod, "get_task_session", _Ctx)
    monkeypatch.setattr(kalshi_api, "KalshiAPIService", _FakeKalshi)
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _FakeRedis())
    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    monkeypatch.setattr(fcc, "mark_futures_chart_cache_dirty", AsyncMock())

    stats = asyncio.run(kalshi_mod._backfill_candlestick_snapshots(limit=50))

    assert stats["series"] == 1
    assert stats["events"] == 1
    assert stats["errors"] == []
    assert state["active_sessions"] == 0
    # 1 initial read + 1 page write + 1 closing reset = 3 short sessions
    assert state["sessions_opened"] == 3
    assert all(t == 30_000 for t in state["timeouts"])
    assert any("UPDATE futures_outcomes" in s for s in sql_seen)


def test_polymarket_phase_b_has_no_http_or_sleep_inside_db_session():
    """Structural check ensuring Phase B fetches all Gamma payloads outside the session."""
    src = pathlib.Path(bw_mod.__file__).read_text()
    tree = ast.parse(src)
    fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef)
        and n.name == "_backfill_polymarket_winners_from_api"
    )
    # Locate the Phase B write session (`idle_in_transaction_session_timeout_ms=30_000`).
    phase_b_withs = [
        n
        for n in ast.walk(fn)
        if isinstance(n, ast.AsyncWith)
        and any(
            isinstance(item.context_expr, ast.Call)
            and any(
                kw.arg == "idle_in_transaction_session_timeout_ms"
                for kw in item.context_expr.keywords
            )
            for item in n.items
        )
    ]
    assert len(phase_b_withs) == 1
    write_block = phase_b_withs[0]
    for node in ast.walk(write_block):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr != "get_event_by_id", (
                "Gamma HTTP call must stay outside Phase B DB session"
            )
            assert node.func.attr != "sleep", (
                "asyncio.sleep must stay outside Phase B DB session"
            )
