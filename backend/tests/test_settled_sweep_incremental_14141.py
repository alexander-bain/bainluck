"""#14141 (Cut #4): two-tier `settled_at` watermark for `_settled_sweep`."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from app.tasks import prediction_market_matching as pmm

NOW = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)


class _FakeRedis:
    def __init__(self, initial=None):
        self.store: dict[str, bytes] = {}
        if initial is not None:
            for k, v in initial.items():
                self.store[k] = v.encode() if isinstance(v, str) else v
        self.deletes: list[str] = []

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str):
        self.store[key] = value.encode()

    def delete(self, key: str):
        self.deletes.append(key)
        self.store.pop(key, None)


class _BrokenRedis:
    def get(self, key: str):
        raise ConnectionError("redis down")

    def setex(self, key: str, ttl: int, value: str):
        raise ConnectionError("redis down")

    def delete(self, key: str):
        raise ConnectionError("redis down")


class _MockSession:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.statements = []

    async def execute(self, stmt, params=None):
        self.statements.append(stmt)
        rows = self.rows

        class _Res:
            def all(self):
                return list(rows)

        return _Res()


def _sql_str(stmt) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


@pytest.mark.asyncio
async def test_cold_state_runs_full_sweep_and_saves_state():
    redis = _FakeRedis()
    session = _MockSession(rows=[])
    stats = {"funnel": {}}

    stamped = await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=redis
    )
    assert stamped == 0
    assert stats["funnel"]["settled_sweep_mode"] == "full"
    sql = _sql_str(session.statements[0])
    assert "futures_markets.settled_at" not in sql

    saved = json.loads(redis.store[pmm._SETTLED_SWEEP_STATE_KEY].decode())
    assert datetime.fromisoformat(saved["last_full_sweep_at"]) == NOW
    assert datetime.fromisoformat(saved["watermark"]) == NOW


@pytest.mark.asyncio
async def test_warm_state_runs_incremental_with_overlap_and_preserves_full_timestamp():
    last_full = NOW - timedelta(hours=1)
    prev_watermark = NOW - timedelta(minutes=15)
    redis = _FakeRedis(
        {
            pmm._SETTLED_SWEEP_STATE_KEY: json.dumps(
                {
                    "last_full_sweep_at": last_full.isoformat(),
                    "watermark": prev_watermark.isoformat(),
                }
            )
        }
    )
    session = _MockSession(rows=[])
    stats = {"funnel": {}}

    await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=redis
    )
    assert stats["funnel"]["settled_sweep_mode"] == "incremental"
    sql = _sql_str(session.statements[0])
    assert "futures_markets.settled_at >=" in sql
    expected_since = (
        prev_watermark - timedelta(seconds=pmm._SETTLED_SWEEP_OVERLAP_S)
    ).strftime("%Y-%m-%d %H:%M:%S")
    assert expected_since in sql

    saved = json.loads(redis.store[pmm._SETTLED_SWEEP_STATE_KEY].decode())
    assert datetime.fromisoformat(saved["last_full_sweep_at"]) == last_full
    assert datetime.fromisoformat(saved["watermark"]) == NOW


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "full_offset, mark_offset",
    [
        (timedelta(hours=6, minutes=1), timedelta(minutes=15)),
        (timedelta(hours=-1), timedelta(minutes=15)),
    ],
)
async def test_expired_or_skewed_state_falls_back_to_full_and_refreshes(
    full_offset, mark_offset
):
    redis = _FakeRedis(
        {
            pmm._SETTLED_SWEEP_STATE_KEY: json.dumps(
                {
                    "last_full_sweep_at": (NOW - full_offset).isoformat(),
                    "watermark": (NOW - mark_offset).isoformat(),
                }
            )
        }
    )
    session = _MockSession(rows=[])
    stats = {"funnel": {}}

    await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=redis
    )
    assert stats["funnel"]["settled_sweep_mode"] == "full"
    assert "futures_markets.settled_at" not in _sql_str(session.statements[0])

    saved = json.loads(redis.store[pmm._SETTLED_SWEEP_STATE_KEY].decode())
    assert datetime.fromisoformat(saved["last_full_sweep_at"]) == NOW
    assert datetime.fromisoformat(saved["watermark"]) == NOW


@pytest.mark.asyncio
async def test_hitting_max_cap_clears_state_so_next_run_is_full(monkeypatch):
    redis = _FakeRedis(
        {
            pmm._SETTLED_SWEEP_STATE_KEY: json.dumps(
                {
                    "last_full_sweep_at": (NOW - timedelta(minutes=30)).isoformat(),
                    "watermark": (NOW - timedelta(minutes=15)).isoformat(),
                }
            )
        }
    )
    rows = [
        SimpleNamespace(
            id=i, source="kalshi", external_id=f"KX-TEST-{i}", name=f"Market {i}"
        )
        for i in range(1, 6)
    ]
    monkeypatch.setattr(pmm, "_SETTLED_SWEEP_MAX", 5)

    async def fake_flush(session, receipts, stats, phase):
        stats["funnel"]["receipts_written"] = stats["funnel"].get("receipts_written", 0) + len(
            receipts
        )

    monkeypatch.setattr(pmm, "_flush_pass_receipts", fake_flush)
    session = _MockSession(rows=rows)
    stats = {"funnel": {}}

    stamped = await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=redis
    )
    assert stamped == 5
    assert pmm._SETTLED_SWEEP_STATE_KEY not in redis.store
    assert pmm._SETTLED_SWEEP_STATE_KEY in redis.deletes

    # Next cycle runs full automatically because state was cleared.
    stats_next = {"funnel": {}}
    session_next = _MockSession(rows=[])
    await pmm._settled_sweep(
        session_next, stats_next, NOW + timedelta(minutes=15), lambda: 700.0,
        redis_client=redis,
    )
    assert stats_next["funnel"]["settled_sweep_mode"] == "full"


@pytest.mark.asyncio
async def test_redis_errors_fail_open_to_full_sweep():
    session = _MockSession(rows=[])
    stats = {"funnel": {}}

    stamped = await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=_BrokenRedis()
    )
    assert stamped == 0
    assert stats["funnel"]["settled_sweep_mode"] == "full"


@pytest.mark.asyncio
async def test_postgres_incremental_uses_settled_at_index_and_full_catches_null_settled_at(
    monkeypatch,
):
    db_url = os.getenv("SEARCH_TEST_DATABASE_URL") or os.getenv("TEST_DATABASE_URL")
    if not db_url:
        pytest.skip("Postgres test database URL not configured")

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

    async_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(async_url)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with engine.begin() as conn:
            for ddl in (
                """
                CREATE TABLE IF NOT EXISTS futures_markets (
                    id SERIAL PRIMARY KEY,
                    source VARCHAR(50) NOT NULL,
                    external_id VARCHAR(200),
                    name VARCHAR(300) NOT NULL,
                    status VARCHAR(30),
                    event_id INTEGER,
                    settled_at TIMESTAMPTZ
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS ix_futures_markets_settled_at
                    ON futures_markets (settled_at)
                """,
                """
                CREATE TABLE IF NOT EXISTS market_match_receipts (
                    id BIGSERIAL PRIMARY KEY,
                    market_id INTEGER NOT NULL UNIQUE REFERENCES futures_markets(id) ON DELETE CASCADE,
                    source VARCHAR(50) NOT NULL,
                    external_id VARCHAR(200),
                    market_name VARCHAR(300),
                    phase VARCHAR(32) NOT NULL,
                    outcome VARCHAR(32) NOT NULL,
                    reject_reason VARCHAR(40),
                    linked_event_id INTEGER,
                    previous_event_id INTEGER,
                    actor VARCHAR(24),
                    candidates JSONB DEFAULT '[]'::jsonb,
                    detail JSONB,
                    first_attempted_at TIMESTAMPTZ NOT NULL,
                    last_attempted_at TIMESTAMPTZ NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 1,
                    container_id BIGINT
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS ix_match_receipt_last_attempted
                    ON market_match_receipts (last_attempted_at)
                """,
                """
                CREATE INDEX IF NOT EXISTS ix_match_receipt_reason
                    ON market_match_receipts (reject_reason, source)
                """,
                "TRUNCATE market_match_receipts, futures_markets RESTART IDENTITY",
            ):
                await conn.execute(text(ddl))
            old_ts = NOW - timedelta(days=30)
            await conn.execute(
                text(
                    """
                    INSERT INTO futures_markets (source, external_id, name, status, event_id, settled_at)
                    SELECT 'kalshi', 'OLD-' || g, 'Old Market ' || g, 'resolved', NULL, :old_ts
                    FROM generate_series(1, 5000) AS g
                    """
                ),
                {"old_ts": old_ts},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO market_match_receipts (
                        market_id, source, external_id, market_name, phase, outcome,
                        reject_reason, first_attempted_at, last_attempted_at
                    )
                    SELECT id, source, external_id, name, 'settled_sweep', 'rejected',
                           'settled', :old_ts, :old_ts
                    FROM futures_markets
                    """
                ),
                {"old_ts": old_ts},
            )
            recent_ts = NOW - timedelta(minutes=20)
            await conn.execute(
                text(
                    """
                    INSERT INTO futures_markets (source, external_id, name, status, event_id, settled_at)
                    SELECT 'kalshi', 'NEW-' || g, 'New Market ' || g, 'resolved', NULL, :recent_ts
                    FROM generate_series(1, 5) AS g
                    """
                ),
                {"recent_ts": recent_ts},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO futures_markets (source, external_id, name, status, event_id, settled_at)
                    VALUES ('kalshi', 'LEGACY-NULL', 'Legacy Null Settled', 'resolved', NULL, NULL)
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO market_match_receipts (
                        market_id, source, external_id, market_name, phase, outcome,
                        reject_reason, first_attempted_at, last_attempted_at
                    )
                    SELECT id, source, external_id, name, 'pass1_ticker', 'rejected',
                           'name_mismatch', :recent_ts, :recent_ts
                    FROM futures_markets
                    WHERE external_id LIKE 'NEW-%' OR external_id = 'LEGACY-NULL'
                    """
                ),
                {"recent_ts": recent_ts},
            )
            await conn.execute(text("ANALYZE futures_markets"))
            await conn.execute(text("ANALYZE market_match_receipts"))

        @asynccontextmanager
        async def _pg_session(**_kw):
            async with Session() as s:
                yield s

        monkeypatch.setattr(pmm, "get_task_session", _pg_session)

        async def _explain_incremental(redis):
            captured = []
            async with Session() as s:
                orig_execute = s.execute

                async def capture(stmt, params=None):
                    captured.append(stmt)
                    return await orig_execute(stmt, params)

                s.execute = capture
                stats = {"funnel": {}}
                await pmm._settled_sweep(
                    s, stats, NOW, lambda: 700.0, redis_client=redis
                )
            async with Session() as s:
                sql_lit = str(
                    captured[0].compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                )
                # Force index consideration on the 5k-row test table to prove
                # `futures_markets.settled_at >= ...` uses `ix_futures_markets_settled_at`
                # (production holds ~460k resolved rows where the planner chooses it natively).
                await s.execute(text("SET LOCAL enable_seqscan = off"))
                plan = (await s.execute(text(f"EXPLAIN (FORMAT JSON) {sql_lit}"))).scalar()
            return stats, plan

        redis = _FakeRedis(
            {
                pmm._SETTLED_SWEEP_STATE_KEY: json.dumps(
                    {
                        "last_full_sweep_at": (NOW - timedelta(hours=1)).isoformat(),
                        "watermark": (NOW - timedelta(minutes=15)).isoformat(),
                    }
                )
            }
        )
        inc_stats, plan = await _explain_incremental(redis)
        assert inc_stats["funnel"]["settled_sweep_mode"] == "incremental"
        assert inc_stats["funnel"]["settled_receipted"] == 5

        def _collect_indexes(node):
            names = []
            if isinstance(node, dict):
                if "Index Name" in node:
                    names.append(node["Index Name"])
                if "Plan" in node:
                    names.extend(_collect_indexes(node["Plan"]))
                for child in node.get("Plans", ()):
                    names.extend(_collect_indexes(child))
            elif isinstance(node, list):
                for item in node:
                    names.extend(_collect_indexes(item))
            return names

        used_indexes = _collect_indexes(plan)
        assert "ix_futures_markets_settled_at" in used_indexes, (
            f"Expected ix_futures_markets_settled_at in plan, got {used_indexes}"
        )

        # Simulate expired full-sweep interval: full sweep catches the settled_at IS NULL row.
        redis.store[pmm._SETTLED_SWEEP_STATE_KEY] = json.dumps(
            {
                "last_full_sweep_at": (NOW - timedelta(hours=6, minutes=5)).isoformat(),
                "watermark": (NOW - timedelta(minutes=15)).isoformat(),
            }
        )
        full_stats = {"funnel": {}}
        async with Session() as s:
            stamped_full = await pmm._settled_sweep(
                s, full_stats, NOW, lambda: 700.0, redis_client=redis
            )
        assert full_stats["funnel"]["settled_sweep_mode"] == "full"
        assert stamped_full == 1
    finally:
        await engine.dispose()
