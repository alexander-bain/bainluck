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
import logging
import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from celery.exceptions import SoftTimeLimitExceeded

import app.services.database as db_mod
import app.services.polymarket_api as poly_api_mod
import app.tasks.base as task_base
import app.tasks.redis_state as redis_state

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
    assert len(phase_b_withs) == 2
    for write_block in phase_b_withs:
        for node in ast.walk(write_block):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr != "get_event_by_id", (
                    "Gamma HTTP call must stay outside Phase B DB session"
                )
                assert node.func.attr != "sleep", (
                    "asyncio.sleep must stay outside Phase B DB session"
                )


def test_get_task_session_omits_idle_timeout_kwarg_when_unset(monkeypatch):
    asked: list[dict] = []

    class _DummyEngine:
        async def dispose(self):
            return None

    class _DummySession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def commit(self):
            return None

        async def rollback(self):
            return None

        async def close(self):
            return None

    def _fake_engine(**kwargs):
        asked.append(dict(kwargs))
        return _DummyEngine()

    monkeypatch.setattr(task_base, "_get_task_engine", _fake_engine)
    monkeypatch.setattr(
        task_base, "async_sessionmaker", lambda *_a, **_kw: (lambda: _DummySession())
    )

    async def _run():
        async with task_base.get_task_session(
            statement_timeout_ms=2_000, lock_timeout_ms=500
        ):
            pass
        async with task_base.get_task_session(
            statement_timeout_ms=2_000,
            lock_timeout_ms=500,
            idle_in_transaction_session_timeout_ms=30_000,
        ):
            pass

    asyncio.run(_run())
    assert asked == [
        {"statement_timeout_ms": 2_000, "lock_timeout_ms": 500},
        {
            "statement_timeout_ms": 2_000,
            "lock_timeout_ms": 500,
            "idle_in_transaction_session_timeout_ms": 30_000,
        },
    ]


def test_open_task_session_helper_and_zero_arg_stub_compatibility(monkeypatch):
    seen_kw = []

    class _CM:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *_a):
            return False

    def _kw_factory(*, idle_in_transaction_session_timeout_ms=None):
        seen_kw.append(idle_in_transaction_session_timeout_ms)
        return _CM()

    assert isinstance(
        task_base.open_task_session_with_idle_timeout(
            _kw_factory, idle_in_transaction_session_timeout_ms=30_000
        ),
        _CM,
    )
    assert seen_kw == [30_000]

    assert isinstance(
        task_base.open_task_session_with_idle_timeout(
            lambda: _CM(), idle_in_transaction_session_timeout_ms=30_000
        ),
        _CM,
    )

    # Drive the real _backfill_polymarket_winners_from_api under a zero-arg stub.
    row = SimpleNamespace(
        id=1,
        external_id="0xabc1",
        group_type="polymarket_single",
        poly_event_id="evt-1",
    )
    grades: dict[tuple[int, str], bool] = {}

    class _Result:
        def __init__(self, rows):
            self._rows = list(rows)

        def all(self):
            return self._rows

    class _StubRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def setex(self, k, _ttl, v):
            self.store[k] = str(v)

        def delete(self, k):
            self.store.pop(k, None)

        def smembers(self, _k):
            return set()

        def sadd(self, _k, *_v):
            return None

        def expire(self, _k, _ttl):
            return True

    async def _execute(stmt, params=None):
        if type(stmt).__name__ == "Update":
            bound = stmt.compile().params
            key = (bound.get("market_id_1"), bound.get("external_id_1"))
            grades[key] = bound.get("is_winner")
            return MagicMock(rowcount=1)
        sql = str(getattr(stmt, "text", stmt))
        p = params or {}
        if "head_hours" in p:
            return _Result([])
        if "FROM futures_markets fm" in sql:
            return _Result([row] if row.id > (p.get("last_id") or 0) else [])
        return MagicMock(rowcount=1)

    sess = AsyncMock()
    sess.execute = AsyncMock(side_effect=_execute)
    sess.commit = AsyncMock()

    class _ZeroArgCM:
        async def __aenter__(self):
            return sess

        async def __aexit__(self, *_a):
            return False

    class _Svc:
        async def get_event_by_id(self, _eid):
            return {
                "markets": [
                    {
                        "conditionId": "0xabc1",
                        "closed": True,
                        "outcomePrices": ["1", "0"],
                    }
                ]
            }

        async def close(self):
            return None

    rc = _StubRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: rc)
    monkeypatch.setattr(bw_mod, "get_task_session", lambda: _ZeroArgCM())
    monkeypatch.setattr(poly_api_mod, "PolymarketAPIService", _Svc)

    stats = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(limit=10, recency_head=True)
    )
    assert stats["errors"] == []
    assert stats["winners_set"] == 1
    assert grades == {(1, "0xabc1"): True, (1, "0xabc1_side1"): False}


class _TxnHarness:
    """Transactional in-memory universe for Checker's #16877 timeout/retry replays."""

    OFFSET_KEY = "bainluck:pm_winner_backfill_offset"

    def __init__(self, count: int = 205):
        self.universe = [
            SimpleNamespace(
                id=i,
                external_id=f"0xcid{i}",
                group_type="polymarket_single",
                poly_event_id=f"evt-{i}",
            )
            for i in range(1, count + 1)
        ]
        self.persisted: dict[int, bool] = {}
        self.store: dict[str, str] = {}
        self.clock = 0.0
        self.outcome_sql_count = 0
        self.commit_count = 0
        self.rollback_count = 0
        self.soft_limit_at: float | None = None
        self.raise_on_sql_call: int | None = None
        self.raise_on_commit_call: int | None = None
        self.get_step = 0.0
        self.sql_step = 0.0
        self.last_op = None
        self.sleeps: list[float] = []

    def cursor(self) -> int | None:
        v = self.store.get(self.OFFSET_KEY)
        return int(v) if v is not None else None

    def install(self, monkeypatch):
        h = self

        class _Redis:
            def get(self, k):
                return h.store.get(k)

            def setex(self, k, _ttl, v):
                h.store[k] = str(v)
                if k == h.OFFSET_KEY:
                    h.last_op = ("set", int(v))

            def delete(self, k):
                h.store.pop(k, None)
                if k == h.OFFSET_KEY:
                    h.last_op = ("delete", None)

            def smembers(self, _k):
                return set()

            def sadd(self, _k, *_v):
                return None

            def expire(self, _k, _ttl):
                return True

        class _Result:
            def __init__(self, rows):
                self._rows = list(rows)

            def all(self):
                return self._rows

        class _Session:
            def __init__(self):
                self.staged: dict[int, bool] = {}

            async def execute(self, stmt, params=None):
                if type(stmt).__name__ == "Update":
                    h.clock += h.sql_step
                    h.outcome_sql_count += 1
                    if h.soft_limit_at is not None and h.clock >= h.soft_limit_at:
                        raise SoftTimeLimitExceeded("simulated soft limit")
                    if (
                        h.raise_on_sql_call is not None
                        and h.outcome_sql_count == h.raise_on_sql_call
                    ):
                        raise SoftTimeLimitExceeded("simulated mid-sql soft limit")
                    bound = stmt.compile().params
                    mid = bound.get("market_id_1")
                    if bound.get("external_id_1") == f"0xcid{mid}":
                        self.staged[mid] = bool(bound.get("is_winner"))
                        return MagicMock(rowcount=1)
                    return MagicMock(rowcount=0)

                sql = str(getattr(stmt, "text", stmt))
                p = params or {}
                if "head_hours" in p:
                    return _Result([])
                if "FROM futures_markets fm" in sql:
                    last_id = p.get("last_id") or 0
                    lim = p.get("limit") or len(h.universe)
                    rows = [r for r in h.universe if r.id > last_id][:lim]
                    return _Result(rows)
                if "UPDATE futures_outcomes" in sql:
                    h.clock += h.sql_step
                    h.outcome_sql_count += 1
                    if h.soft_limit_at is not None and h.clock >= h.soft_limit_at:
                        raise SoftTimeLimitExceeded("simulated soft limit")
                    if (
                        h.raise_on_sql_call is not None
                        and h.outcome_sql_count == h.raise_on_sql_call
                    ):
                        raise SoftTimeLimitExceeded("simulated mid-sql soft limit")
                    return MagicMock(rowcount=1)
                return MagicMock(rowcount=0)

            async def commit(self):
                h.commit_count += 1
                if (
                    h.raise_on_commit_call is not None
                    and h.commit_count == h.raise_on_commit_call
                ):
                    raise RuntimeError("commit failed")
                h.persisted.update(self.staged)
                self.staged.clear()

            async def rollback(self):
                h.rollback_count += 1
                self.staged.clear()

        class _CM:
            def __init__(self, **_kwargs):
                self._s = _Session()

            async def __aenter__(self):
                return self._s

            async def __aexit__(self, exc_type, _exc, _tb):
                if exc_type is not None:
                    await self._s.rollback()
                return False

        class _Svc:
            async def get_event_by_id(self, eid):
                h.clock += h.get_step
                idx = int(str(eid).split("-")[1])
                return {
                    "markets": [
                        {
                            "conditionId": f"0xcid{idx}",
                            "closed": True,
                            "outcomePrices": ["1", "0"] if idx % 2 else ["0", "1"],
                        }
                    ]
                }

            async def close(self):
                return None

        async def _no_sleep(_s):
            h.sleeps.append(_s)
            return None

        import time as _time

        monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: _Redis())
        monkeypatch.setattr(bw_mod, "get_task_session", _CM)
        monkeypatch.setattr(poly_api_mod, "PolymarketAPIService", _Svc)
        monkeypatch.setattr(_time, "monotonic", lambda: h.clock)
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)


def test_phase_b_deadline_and_rollback_retries_match_control(monkeypatch):
    # Uninterrupted control.
    ctrl = _TxnHarness(205)
    ctrl.install(monkeypatch)
    ctrl_stats = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert ctrl_stats["errors"] == []
    assert ctrl_stats["completed"] == 205
    assert ctrl_stats["cursor_op"] == "delete"
    assert len(ctrl.persisted) == 205

    # 1) Checker's exact deadline replay: enter at 447, deadline 450,
    #    1/64s per GET, 1/8s per outcome SQL statement, soft limit at 540.
    dl = _TxnHarness(205)
    dl.clock = 447.0
    dl.get_step = 1.0 / 64.0
    dl.sql_step = 1.0 / 8.0
    dl.soft_limit_at = 540.0
    dl.install(monkeypatch)
    run1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=450.0, recency_head=True
        )
    )
    assert run1["errors"] == []
    assert 0 < len(dl.persisted) < 20
    assert run1["completed"] == len(dl.persisted)
    assert run1["markets_checked"] == len(dl.persisted)
    assert run1["winners_set"] + run1["losers_set"] == len(dl.persisted)
    assert dl.cursor() == len(dl.persisted)
    assert run1["deadline_hit"] == "phase_b_inner"

    # Retry finishes every remaining row with exact parity to the control.
    dl.clock = 0.0
    dl.soft_limit_at = None
    run2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert run2["errors"] == []
    assert run2["cursor_op"] == "delete"
    assert dl.persisted == ctrl.persisted

    # 2) Mid-SQL SoftTimeLimitExceeded on batch 2 rolls back batch 2 without
    #    advancing cursor past the 20 committed rows from batch 1.
    sql_fail = _TxnHarness(205)
    sql_fail.install(monkeypatch)
    # 20 events * 3 SQL statements per event (price_sync + update + side1/none)
    # Wait: binary match runs price_sync + bare update + side1 price_sync + side1 update = 4 SQL/event
    # Trigger inside batch 2 cleanly (> 80).
    sql_fail.raise_on_sql_call = 85
    sf1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert sf1["errors"]
    assert sql_fail.rollback_count == 1
    assert len(sql_fail.persisted) == 20
    assert sf1["completed"] == 20
    assert sf1["markets_checked"] == 20
    assert sf1["winners_set"] == 10
    assert sf1["losers_set"] == 10
    assert sql_fail.cursor() == 20

    sql_fail.raise_on_sql_call = None
    sf2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert sf2["errors"] == []
    assert sf2["cursor_op"] == "delete"
    assert sql_fail.persisted == ctrl.persisted

    # 3) Failed commit() on batch 2 rolls back batch 2 without advancing cursor
    #    past the 20 committed rows from batch 1.
    cm_fail = _TxnHarness(205)
    cm_fail.install(monkeypatch)
    # commit #1 is Phase B batch 1 (20 rows); fail commit #2 (batch 2).
    # First commit is the initial SELECT session? Wait: _CM tracks commit() calls
    # explicitly made by our code (not context-manager exit). Let's find batch 2:
    # Phase B batch 1 calls commit() #1; batch 2 calls commit() #2.
    cm_fail.raise_on_commit_call = 2
    cf1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert cf1["errors"]
    assert cm_fail.rollback_count == 1
    assert len(cm_fail.persisted) == 20
    assert cf1["completed"] == 20
    assert cf1["markets_checked"] == 20
    assert cf1["winners_set"] == 10
    assert cf1["losers_set"] == 10
    assert cm_fail.cursor() == 20

    cm_fail.raise_on_commit_call = None
    cf2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=1000.0, recency_head=True
        )
    )
    assert cf2["errors"] == []
    assert cf2["cursor_op"] == "delete"
    assert cm_fail.persisted == ctrl.persisted


def test_phase_b_batch_size_20_multi_batch_parity_and_200_event_cadence(
    monkeypatch, caplog
):
    """Verify batch_size=20 settles >200 events identically with 200-event pacing."""
    h = _TxnHarness(420)
    h.install(monkeypatch)
    with caplog.at_level(logging.INFO, logger=bw_mod.logger.name):
        stats = asyncio.run(
            bw_mod._backfill_polymarket_winners_from_api(
                limit=5000, deadline=1000.0, recency_head=True
            )
        )

    assert stats["errors"] == []
    assert stats["completed"] == 420
    assert stats["markets_checked"] == 420
    assert stats["winners_set"] == 210
    assert stats["losers_set"] == 210
    assert stats["cursor_op"] == "delete"
    assert len(h.persisted) == 420
    assert h.persisted == {i: bool(i % 2) for i in range(1, 421)}
    # Bounded 20-event write transactions: 420 / 20 == 21 commits.
    assert h.commit_count == 21
    # Log/sleep cadence preserved at every 200 events (sleep skipped on final batch).
    assert h.sleeps == [0.3, 0.3]
    progress_msgs = [
        r.getMessage()
        for r in caplog.records
        if "Polymarket API backfill:" in r.getMessage()
        and "/420 events" in r.getMessage()
    ]
    assert len(progress_msgs) == 3
    assert "200/420 events" in progress_msgs[0]
    assert "400/420 events" in progress_msgs[1]
    assert "420/420 events" in progress_msgs[2]


class _PhaseATxnHarness:
    """Transactional in-memory harness for Polymarket Phase A condition-ID loop."""

    OFFSET_KEY = "bainluck:pm_winner_backfill_offset"

    def __init__(self, count: int = 5):
        self.universe = [
            SimpleNamespace(
                id=i,
                external_id=str(555000 + i),
                group_type="polymarket_single",
                poly_event_id=None,
            )
            for i in range(1, count + 1)
        ]
        self.persisted: dict[str, bool] = {}
        self.store: dict[str, str] = {}
        self.clock = 0.0
        self.write_sessions_opened = 0
        self.sql_calls = 0
        self.commit_count = 0
        self.rollback_count = 0
        self.raise_on_sql_call: int | None = None
        self.raise_on_commit = False
        self.expire_on_fetch = False
        self.expire_on_sql_call: int | None = None
        self.deadline_val = 1000.0

    def cursor(self) -> int | None:
        v = self.store.get(self.OFFSET_KEY)
        return int(v) if v is not None else None

    def install(self, monkeypatch):
        h = self

        class _Redis:
            def get(self, k):
                return h.store.get(k)

            def setex(self, k, _ttl, v):
                h.store[k] = str(v)

            def delete(self, k):
                h.store.pop(k, None)

            def smembers(self, _k):
                return set()

            def sadd(self, _k, *_v):
                return None

            def expire(self, _k, _ttl):
                return True

        class _Result:
            def __init__(self, rows):
                self._rows = list(rows)

            def all(self):
                return self._rows

        class _Session:
            def __init__(self):
                self.staged: dict[str, bool] = {}

            async def execute(self, stmt, params=None):
                sql = str(getattr(stmt, "text", stmt))
                p = params or {}
                if "head_hours" in p:
                    return _Result([])
                if "FROM futures_markets fm" in sql:
                    last_id = p.get("last_id") or 0
                    lim = p.get("limit") or len(h.universe)
                    rows = [r for r in h.universe if r.id > last_id][:lim]
                    return _Result(rows)
                if "UPDATE futures_outcomes" in sql:
                    h.sql_calls += 1
                    if (
                        h.raise_on_sql_call is not None
                        and h.sql_calls == h.raise_on_sql_call
                    ):
                        raise RuntimeError("phase a sql boom")
                    self.staged[str(p["cid"])] = bool(p["won"])
                    if (
                        h.expire_on_sql_call is not None
                        and h.sql_calls == h.expire_on_sql_call
                    ):
                        h.clock = h.deadline_val + 1.0
                    return MagicMock(rowcount=1)
                return MagicMock(rowcount=0)

            async def commit(self):
                h.commit_count += 1
                if h.raise_on_commit:
                    raise RuntimeError("phase a commit boom")
                h.persisted.update(self.staged)
                self.staged.clear()

            async def rollback(self):
                h.rollback_count += 1
                self.staged.clear()

        class _CM:
            def __init__(self, **kwargs):
                if kwargs.get("idle_in_transaction_session_timeout_ms") is not None:
                    h.write_sessions_opened += 1
                self._s = _Session()

            async def __aenter__(self):
                return self._s

            async def __aexit__(self, exc_type, _exc, _tb):
                if exc_type is not None:
                    await self._s.rollback()
                return False

        class _Svc:
            async def get_market_by_condition(self, cid):
                if h.expire_on_fetch:
                    h.clock = h.deadline_val + 1.0
                idx = int(str(cid)) - 555000
                return {
                    "closed": True,
                    "outcomePrices": ["1", "0"] if idx % 2 else ["0", "1"],
                }

            async def get_event_by_id(self, _eid):
                return None

            async def close(self):
                return None

        import time as _time

        monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: _Redis())
        monkeypatch.setattr(bw_mod, "get_task_session", _CM)
        monkeypatch.setattr(poly_api_mod, "PolymarketAPIService", _Svc)
        monkeypatch.setattr(_time, "monotonic", lambda: h.clock)


def test_phase_a_post_commit_cursor_deadline_and_stats_restore(monkeypatch):
    # Uninterrupted control: 5 numeric condition rows -> 10 outcome writes.
    ctrl = _PhaseATxnHarness(5)
    ctrl.install(monkeypatch)
    ctrl_stats = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=ctrl.deadline_val, recency_head=False
        )
    )
    assert ctrl_stats["errors"] == []
    assert ctrl_stats["completed"] == 5
    assert ctrl_stats["markets_checked"] == 5
    assert ctrl_stats["prices_synced"] == 5
    assert ctrl_stats["winners_set"] == 5
    assert ctrl_stats["losers_set"] == 5
    assert ctrl_stats["cursor_op"] == "delete"
    assert len(ctrl.persisted) == 10
    assert ctrl.write_sessions_opened == 1

    # 1) Statement exception mid-loop rolls back, restores stats, holds cursor at 0.
    sql_err = _PhaseATxnHarness(5)
    sql_err.raise_on_sql_call = 3
    sql_err.install(monkeypatch)
    se1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=sql_err.deadline_val, recency_head=False
        )
    )
    assert se1["errors"]
    assert sql_err.rollback_count == 1
    assert sql_err.persisted == {}
    assert se1["completed"] == 0
    assert se1["markets_checked"] == 0
    assert se1["prices_synced"] == 0
    assert se1["winners_set"] == 0
    assert se1["losers_set"] == 0
    assert sql_err.cursor() == 0

    sql_err.raise_on_sql_call = None
    se2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=sql_err.deadline_val, recency_head=False
        )
    )
    assert se2["errors"] == []
    assert se2["cursor_op"] == "delete"
    assert sql_err.persisted == ctrl.persisted

    # 2) Commit exception rolls back, restores stats, holds cursor at 0.
    cm_err = _PhaseATxnHarness(5)
    cm_err.raise_on_commit = True
    cm_err.install(monkeypatch)
    ce1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=cm_err.deadline_val, recency_head=False
        )
    )
    assert ce1["errors"]
    assert cm_err.rollback_count == 1
    assert cm_err.persisted == {}
    assert ce1["completed"] == 0
    assert ce1["markets_checked"] == 0
    assert ce1["prices_synced"] == 0
    assert ce1["winners_set"] == 0
    assert ce1["losers_set"] == 0
    assert cm_err.cursor() == 0

    cm_err.raise_on_commit = False
    ce2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=cm_err.deadline_val, recency_head=False
        )
    )
    assert ce2["errors"] == []
    assert ce2["cursor_op"] == "delete"
    assert cm_err.persisted == ctrl.persisted

    # 3) Pre-session deadline break: sets deadline_hit="phase_a" and never opens write session.
    pre_dl = _PhaseATxnHarness(5)
    pre_dl.expire_on_fetch = True
    pre_dl.install(monkeypatch)
    pd1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=pre_dl.deadline_val, recency_head=False
        )
    )
    assert pd1["errors"] == []
    assert pd1["deadline_hit"] == "phase_a"
    assert pre_dl.write_sessions_opened == 0
    assert pre_dl.persisted == {}
    assert pd1["completed"] == 0
    assert pre_dl.cursor() == 0

    pre_dl.expire_on_fetch = False
    pre_dl.clock = 0.0
    pd2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=pre_dl.deadline_val, recency_head=False
        )
    )
    assert pd2["errors"] == []
    assert pd2["cursor_op"] == "delete"
    assert pre_dl.persisted == ctrl.persisted

    # 4) Mid-loop deadline break: commits first 2 markets, advances cursor to 2, retry finishes all 5.
    mid_dl = _PhaseATxnHarness(5)
    mid_dl.expire_on_sql_call = 4  # end of market 2 (2 SQL statements per market)
    mid_dl.install(monkeypatch)
    md1 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=mid_dl.deadline_val, recency_head=False
        )
    )
    assert md1["errors"] == []
    assert md1["deadline_hit"] == "phase_a"
    assert md1["completed"] == 2
    assert md1["markets_checked"] == 2
    assert md1["prices_synced"] == 2
    assert md1["winners_set"] == 2
    assert md1["losers_set"] == 2
    assert len(mid_dl.persisted) == 4
    assert mid_dl.cursor() == 2

    mid_dl.expire_on_sql_call = None
    mid_dl.clock = 0.0
    md2 = asyncio.run(
        bw_mod._backfill_polymarket_winners_from_api(
            limit=5000, deadline=mid_dl.deadline_val, recency_head=False
        )
    )
    assert md2["errors"] == []
    assert md2["cursor_op"] == "delete"
    assert mid_dl.persisted == ctrl.persisted
