"""#14775 — dual-stream SKIP LOCKED for WS rerank and standalone PM chunks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects.postgresql.asyncpg import dialect

from app.tasks import polymarket_ws as pm
from app.utils.futures_rank import (
    rerank_market_field_skip_locked_stmt,
    rerank_market_fields_stmt,
)
from tests.test_pm_quote_lock_bound_10090 import writer_rig
from tests.test_ws_flush_cadence_10090 import _FakeTime


def test_rerank_market_fields_stmt_supports_skip_locked_without_changing_default():
    blocking_sql = str(rerank_market_fields_stmt([10, 20]).compile(dialect=dialect()))
    skip_sql = str(
        rerank_market_fields_stmt([10, 20], skip_locked=True).compile(dialect=dialect())
    )
    single_skip_sql = str(
        rerank_market_field_skip_locked_stmt(10).compile(dialect=dialect())
    )

    assert "SKIP LOCKED" not in blocking_sql
    assert "FOR NO KEY UPDATE OF rank_lockable SKIP LOCKED" in skip_sql
    assert "IN (" in skip_sql
    assert "PARTITION BY futures_outcomes.market_id" in skip_sql
    assert "DESC NULLS LAST" in skip_sql
    assert "rank_lockable.rank IS DISTINCT FROM field_rank.rnk" in skip_sql
    assert "FOR NO KEY UPDATE OF rank_lockable SKIP LOCKED" in single_skip_sql


def test_pm_rerank_execution_caches_skip_locked_separately_from_blocking():
    blocking_stmt, b_params = pm.pm_rerank_market_fields_execution([9, 4])
    skip_stmt, s_params = pm.pm_rerank_market_fields_execution([9, 4], skip_locked=True)
    skip_stmt_2, _ = pm.pm_rerank_market_fields_execution([11], skip_locked=True)

    assert blocking_stmt is not skip_stmt
    assert skip_stmt is skip_stmt_2
    assert b_params == {"market_ids": [9, 4]}
    assert s_params == {"market_ids": [9, 4]}

    compiled_skip = skip_stmt.compile(dialect=dialect())
    expanded = compiled_skip.construct_expanded_state(s_params)
    assert "FOR NO KEY UPDATE OF rank_lockable SKIP LOCKED" in expanded.statement
    assert "PARTITION BY futures_outcomes.market_id" in expanded.statement
    assert "DESC NULLS LAST" in expanded.statement
    assert "rank_lockable.rank IS DISTINCT FROM field_rank.rnk" in expanded.statement

    compiled_blocking = blocking_stmt.compile(dialect=dialect())
    assert "SKIP LOCKED" not in str(compiled_blocking)


@pytest.mark.asyncio
async def test_pm_single_unit_standalone_chunk_waits_then_counts_timeout_without_flush_error(
    monkeypatch,
):
    clock = _FakeTime(monkeypatch, t=1000)

    # Single standalone outcome (eid is None) on PostgreSQL keeps its 50 ms first wait
    # (`skip_units=None`) so brief locks finish inside one attempt; if that 50 ms wait
    # times out (`LockNotAvailable`), it yields via `price_lock_timeouts` with 0 errors.
    r_standalone, state_standalone = writer_rig(
        clock,
        batch={1: 0.6},
        mapping={},
        books={},
    )
    r_standalone.ns["non_blend_outcome_ids"].add(1)
    r_standalone.ns["open_outcome_ids"] = set()
    state_standalone.refusal_message = "canceling statement due to lock timeout"
    sessions = r_standalone.ns["get_task_session"]

    @asynccontextmanager
    async def pg_bound():
        async with sessions() as session:
            session.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
            yield session

    r_standalone.ns["get_task_session"] = pg_bound
    res = await r_standalone.ns["write_chunk"]({1: 0.6})
    assert state_standalone.skip == [False]
    assert res is None
    assert r_standalone.ns["stats"]["price_lock_timeouts"] == 1
    assert not r_standalone.ns["stats"].get("errors")

    # Single-event game chunk (eid = 10) keeps wait/NOWAIT and error accounting on 50 ms wait.
    r_game, state_game = writer_rig(
        clock,
        batch={1: 0.6, 2: 0.4},
        mapping={1: 10, 2: 10},
        books={},
    )
    r_game.ns["open_outcome_ids"] = set()
    game_sessions = r_game.ns["get_task_session"]

    @asynccontextmanager
    async def pg_bound_game():
        async with game_sessions() as session:
            session.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
            yield session

    r_game.ns["get_task_session"] = pg_bound_game
    assert await r_game.ns["write_chunk"]({1: 0.6, 2: 0.4}) is None
    assert state_game.skip == [False]
    assert r_game.ns["stats"]["errors"] == 1
    assert not r_game.ns["stats"].get("price_lock_timeouts")
