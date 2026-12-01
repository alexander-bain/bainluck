"""#14141 (Cut #4): two-tier `settled_at` watermark for `_settled_sweep`."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models.models import FuturesMarket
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
async def test_incremental_settled_sweep_sql_aligns_with_settled_at_index():
    """Verify the model index and SQL predicate stay index-sargable for `ix_futures_markets_settled_at`."""
    idx_cols = {
        idx.name: [col.name for col in idx.columns]
        for idx in FuturesMarket.__table__.indexes
    }
    settled_indexes = [
        name for name, cols in idx_cols.items() if cols and cols[0] == "settled_at"
    ]
    assert settled_indexes, f"Expected index with leading settled_at, got {idx_cols}"
    assert any(
        col.name == "settled_at" and col.index for col in FuturesMarket.__table__.columns
    )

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
    session = _MockSession(rows=[])
    stats = {"funnel": {}}

    await pmm._settled_sweep(
        session, stats, NOW, lambda: 700.0, redis_client=redis
    )
    assert stats["funnel"]["settled_sweep_mode"] == "incremental"
    sql = _sql_str(session.statements[0])
    assert "futures_markets.settled_at >=" in sql
    # Ensure no function wraps `settled_at` (which would disable B-tree range scan)
    assert "(futures_markets.settled_at)" not in sql
    assert "coalesce(futures_markets.settled_at" not in sql.lower()
