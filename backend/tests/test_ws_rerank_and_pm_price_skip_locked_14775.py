"""#14775 — dual-stream SKIP LOCKED for WS rerank and standalone PM chunks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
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


def test_rerank_skip_locked_tracking_cte_compiles_with_field_rank_expr():
    from app.utils.futures_rank import rerank_market_fields_skip_locked_with_skipped_stmt

    stmt = rerank_market_fields_skip_locked_with_skipped_stmt([10, 20])
    sql = str(stmt.compile(dialect=dialect()))
    assert "FOR NO KEY UPDATE OF rank_lockable SKIP LOCKED" in sql
    assert "PARTITION BY futures_outcomes.market_id" in sql
    assert "DESC NULLS LAST" in sql
    assert "rank_updated.id IS NULL" in sql

    cached_stmt, cached_params = pm.pm_rerank_skip_locked_tracking_execution([10, 20])
    assert cached_params == {"market_ids": [10, 20]}
    expanded = cached_stmt.compile(dialect=dialect()).construct_expanded_state(cached_params)
    assert "FOR NO KEY UPDATE OF rank_lockable SKIP LOCKED" in expanded.statement


@pytest.mark.asyncio
async def test_kalshi_quiet_book_and_ask_ceiling_drain_pending_rerank_markets(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    from app.tasks import kalshi as kalshi_mod
    from app.tasks import kalshi_ws as kws
    from app.tasks import live_blend_refresh as lbr

    state_obj = kws._KalshiPriceOwner()
    state_obj.ask_ceilings[101] = (55, "KX-101", 0.42)
    buffer_lock = asyncio.Lock()
    stats = {"errors": 0, "ranks_rederived": 0}
    blend_refresher = SimpleNamespace(publish_market_changes=lambda _s: asyncio.sleep(0))

    async def fake_publish(_s):
        return None

    blend_refresher.publish_market_changes = fake_publish
    async def fake_rec(*_a, **_kw):
        return {101: datetime(2020, 1, 1, tzinfo=timezone.utc)}

    monkeypatch.setattr(lbr, "forget_preview_outcomes", lambda *_a, **_kw: None)
    monkeypatch.setattr(kws, "queue_market_change", lambda *_a, **_kw: None)
    monkeypatch.setattr(kalshi_mod, "record_kalshi_ask_ceilings", fake_rec)

    executed: list[tuple[bool, tuple[int, ...]]] = []

    @asynccontextmanager
    async def pg_session():
        class _S:
            bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

            async def execute(self, stmt, _params=None):
                sql_str = str(stmt)
                if "SET LOCAL" in sql_str or "set_config" in sql_str:
                    return SimpleNamespace(rowcount=1)
                is_skip_cte = "rank_updated" in sql_str
                executed.append((is_skip_cte, tuple(state_obj.pending_rerank_markets)))
                if is_skip_cte and len(executed) == 1:
                    return SimpleNamespace(
                        mappings=lambda: SimpleNamespace(
                            all=lambda: [{"id": 102, "market_id": 55, "skipped": True}]
                        )
                    )
                if is_skip_cte:
                    return SimpleNamespace(
                        mappings=lambda: SimpleNamespace(
                            all=lambda: [{"id": 102, "market_id": 55, "skipped": False}]
                        )
                    )
                return SimpleNamespace(rowcount=1)

        yield _S()

    # Pass 1: ask-ceiling write commits, sibling leg is skipped -> market 55 queued.
    await state_obj.flush_ask_ceilings(
        pg_session, buffer_lock, blend_refresher, stats, final_drain=False
    )
    assert state_obj.pending_rerank_markets == {55}

    # Pass 2: book is completely quiet, flush_pending_reranks retries market 55 and clears it.
    assert await state_obj.flush_pending_reranks(
        pg_session, buffer_lock, stats, final_drain=False
    )
    assert state_obj.pending_rerank_markets == set()
    assert stats["ranks_rederived"] == 1

    # Pass 3: if market 55 is still pending on final_drain, blocking statement runs and clears it.
    state_obj.pending_rerank_markets.add(55)
    assert await state_obj.flush_pending_reranks(
        pg_session, buffer_lock, stats, final_drain=True
    )
    assert state_obj.pending_rerank_markets == set()
    assert executed[-1][0] is False  # blocking path on final_drain


def test_ws_drain_stranded_counts_include_pending_rerank_markets():
    import ast
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    for rel, expected_name in (
        ("app/tasks/kalshi_ws.py", "pending_rerank_markets"),
        ("app/tasks/polymarket_ws.py", "pending_rerank_markets"),
    ):
        source = (backend / rel).read_text(encoding="utf-8")
        tree = ast.parse(source)
        drain_fn = None
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "drain_prices":
                drain_fn = node
                break
        assert drain_fn is not None, f"{rel} missing drain_prices"
        assignments = [
            ast.get_source_segment(source, stmt.value) or ""
            for stmt in ast.walk(drain_fn)
            if isinstance(stmt, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "stranded" for t in stmt.targets)
        ]
        # Both CancelledError and post-attempt exhaustion paths must include pending_rerank_markets.
        assert len(assignments) == 2, f"{rel} expected 2 stranded assignments, saw {assignments}"
        for expr in assignments:
            assert "price_buffer" in expr and expected_name in expr, f"{rel}: {expr}"
