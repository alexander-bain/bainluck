"""Unit tests for #14164 exact-copy FuturesOddsSnapshot dedup across backfill writers."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _StoreSession:
    """In-memory store answering exact-key `(oid, bm, ts)` unnest/EXISTS queries."""

    def __init__(self, existing=()):
        self.existing = {(int(o), str(b), t) for o, b, t in existing}
        self.select_calls = 0
        self.sqls: list[str] = []

    async def execute(self, stmt, params=None):
        self.select_calls += 1
        sql = str(stmt)
        self.sqls.append(sql)
        if "FROM futures_odds_snapshots" not in sql:
            return _FakeResult([])
        p = dict(params or {})
        hits = []
        for oid, bm, ts in zip(p.get("oids", ()), p.get("bms", ()), p.get("ts", ())):
            key = (int(oid), str(bm), ts)
            if key in self.existing:
                hits.append(key)
        return _FakeResult(hits)


@pytest.mark.asyncio
async def test_filter_new_snapshot_rows_empty_skips_query():
    session = _StoreSession()
    assert await filter_new_snapshot_rows(session, []) == []
    assert session.select_calls == 0


@pytest.mark.asyncio
async def test_filter_new_snapshot_rows_uses_exact_key_lookup_no_range_scan():
    import inspect
    from app.utils import futures_snapshot_dedup

    src = inspect.getsource(futures_snapshot_dedup)
    assert "unnest(" in src
    assert "WHERE EXISTS" in src
    assert "captured_at >=" not in src
    assert "captured_at <=" not in src

    t1 = datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 9, 4, 16, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 9, 4, 17, 0, tzinfo=timezone.utc)
    session = _StoreSession(existing=[(101, "kalshi", t1)])

    rows = [
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.41, "captured_at": t1},
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.42, "captured_at": t2},
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.43, "captured_at": t3},
    ]
    filtered = await filter_new_snapshot_rows(session, rows, chunk_size=2)
    assert session.select_calls == 2
    assert [r["captured_at"] for r in filtered] == [t2, t3]


@pytest.mark.asyncio
async def test_filter_new_snapshot_rows_dedups_in_batch_and_against_db():
    t1 = datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 9, 4, 16, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 9, 4, 17, 0, tzinfo=timezone.utc)

    # Naive UTC timestamp matching aware stored row must still dedup,
    # while a distinct bookmaker at the same timestamp is preserved.
    existing = [(101, "kalshi", t1)]
    session = _StoreSession(existing=existing)

    rows = [
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.41, "captured_at": t1},
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.42, "captured_at": t2},
        # Exact intra-batch duplicate of t2 (naive UTC)
        {
            "outcome_id": 101,
            "bookmaker": "kalshi",
            "probability": 0.42,
            "captured_at": t2.replace(tzinfo=None),
        },
        # Different bookmaker at already-stored kalshi timestamp t1 -> kept
        {"outcome_id": 101, "bookmaker": "polymarket", "probability": 0.44, "captured_at": t1},
        # New timestamp for kalshi -> kept
        {"outcome_id": 101, "bookmaker": "kalshi", "probability": 0.43, "captured_at": t3},
    ]

    filtered = await filter_new_snapshot_rows(session, rows)
    assert session.select_calls == 1
    assert [(r["outcome_id"], r["bookmaker"], r["captured_at"], r["probability"]) for r in filtered] == [
        (101, "kalshi", t2, 0.42),
        (101, "polymarket", t1, 0.44),
        (101, "kalshi", t3, 0.43),
    ]


@pytest.mark.asyncio
async def test_kalshi_open_sparse_rescan_skips_already_stored_candles(monkeypatch):
    """Re-running `open_sparse` with identical Sep 4 candles writes 0 on the second pass."""
    from types import SimpleNamespace as _NS

    import app.services.kalshi_api as kalshi_api
    import app.tasks.kalshi as kalshi_tasks

    t1 = datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 9, 4, 16, 0, tzinfo=timezone.utc)
    stored: set[tuple[int, str, datetime]] = set()
    commits = 0

    class _MemSession:
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "ORDER BY" in sql and "futures_outcomes" in sql:
                row = _NS(outcome_id=225945065, ticker="KXCHASE-26-YES")
                return SimpleNamespace(fetchall=lambda: [row])
            if "FROM futures_odds_snapshots" in sql and "unnest(" in sql:
                p = dict(params or {})
                hits = [
                    (oid, bm, ts)
                    for oid, bm, ts in zip(p["oids"], p["bms"], p["ts"])
                    if (oid, bm, ts) in stored
                ]
                return SimpleNamespace(fetchall=lambda: hits)
            if "INSERT INTO futures_odds_snapshots" in sql:
                compiled = stmt.compile().params
                i = 0
                while f"outcome_id_m{i}" in compiled or (i == 0 and "outcome_id" in compiled):
                    if f"outcome_id_m{i}" in compiled:
                        oid = compiled[f"outcome_id_m{i}"]
                        bm = compiled[f"bookmaker_m{i}"]
                        ts = compiled[f"captured_at_m{i}"]
                    else:
                        oid = compiled["outcome_id"]
                        bm = compiled["bookmaker"]
                        ts = compiled["captured_at"]
                    stored.add((oid, bm, ts))
                    i += 1
                return SimpleNamespace(rowcount=i)
            return SimpleNamespace(rowcount=1, fetchall=lambda: [])

        async def commit(self):
            nonlocal commits
            commits += 1

        async def rollback(self):
            return None

    @asynccontextmanager
    async def _ctx(*a, **k):
        yield _MemSession()

    class _Service:
        async def get_market_candlesticks(self, ticker, period_interval=60, **kw):
            return [
                {"t": int(t1.timestamp()), "yes_price": 0.45},
                {"t": int(t2.timestamp()), "yes_price": 0.46},
            ]

        async def close(self):
            return None

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(kalshi_tasks, "get_task_session", _ctx)
    monkeypatch.setattr(kalshi_api, "KalshiAPIService", lambda *a, **k: _Service())
    monkeypatch.setattr("asyncio.sleep", _no_sleep)

    run1 = await kalshi_tasks._backfill_kalshi_price_history(limit=10, mode="open_sparse")
    assert run1["snapshots_created"] == 2
    assert run1["snapshots_skipped_duplicate"] == 0
    assert len(stored) == 2

    run2 = await kalshi_tasks._backfill_kalshi_price_history(limit=10, mode="open_sparse")
    assert run2["snapshots_created"] == 0
    assert run2["snapshots_skipped_duplicate"] == 2
    assert len(stored) == 2
