"""#14515: parallel Pass-2 chunking + 2h empty-cache TTL for ``feed_snapshot_fallback``."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils import feed_snapshot_fallback as fsf
from app.utils import unified_game_read as ugr

T0 = datetime(2025, 1, 18, 16, 0, tzinfo=timezone.utc)


def test_pass2_empty_cache_ttl_is_2h_and_strictly_within_recent_window():
    assert fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_TTL_SECONDS == 7200
    assert (
        fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_TTL_SECONDS
        < fsf.SNAPSHOT_FALLBACK_RECENT_WINDOW.total_seconds()
    )


class _StubAsyncSession(AsyncSession):
    def __init__(self, *, rows_by_id: dict[int, float] | None = None, fail_ids: set[int] | None = None):
        self.rows_by_id = rows_by_id or {}
        self.fail_ids = fail_ids or set()
        self.pass1_calls: list[list[int]] = []
        self.pass2_calls: list[list[int]] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        ids = list((params or {}).get("ids") or [])
        if "captured_at >= :since" in sql:
            self.pass1_calls.append(ids)
            return SimpleNamespace(all=lambda: [])
        self.pass2_calls.append(ids)
        if any(eid in self.fail_ids for eid in ids):
            raise RuntimeError("simulated chunk timeout")
        rows = [
            SimpleNamespace(event_id=eid, home_win_probability=self.rows_by_id[eid])
            for eid in ids
            if eid in self.rows_by_id
        ]
        return SimpleNamespace(all=lambda: rows)


@pytest.mark.asyncio
async def test_pass2_parallel_splits_disjoint_chunks_by_size_and_headroom(monkeypatch):
    monkeypatch.setenv(fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_ENV, "0")
    monkeypatch.delenv(fsf.SNAPSHOT_FALLBACK_PARALLEL_CHUNKS_ENV, raising=False)

    extra_calls: list[list[int]] = []
    rows_by_id = {i: round(0.1 + (i % 70) / 100.0, 2) for i in range(1, 90)}
    fake_engine = object()

    class _FakeExtraSession:
        def __init__(self, *, bind=None, expire_on_commit=False):
            assert bind is fake_engine

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, _stmt, params=None):
            ids = list((params or {}).get("ids") or [])
            extra_calls.append(ids)
            rows = [
                SimpleNamespace(event_id=eid, home_win_probability=rows_by_id[eid])
                for eid in ids
                if eid in rows_by_id
            ]
            return SimpleNamespace(all=lambda: rows)

    monkeypatch.setattr(fsf, "_open_pass2_extra_session", lambda _e: _FakeExtraSession(bind=_e))
    monkeypatch.setattr(ugr, "resolve_postgres_async_engine", lambda _db: fake_engine)
    monkeypatch.setattr(ugr, "parallel_pool_headroom_ok", lambda _e, **_kw: True)

    # 84 IDs -> 4 chunks (1 on db + 3 on extra sessions), exact same answer as unchunked.
    ids_84 = list(range(1, 85))
    db84 = _StubAsyncSession(rows_by_id=rows_by_id)
    got_84 = await fsf.read_snapshot_fallbacks(db84, ids_84, now=T0)
    assert got_84 == {eid: rows_by_id[eid] for eid in ids_84}
    assert len(db84.pass2_calls) == 1
    assert len(extra_calls) == 3
    seen_union = db84.pass2_calls[0] + [eid for chunk in extra_calls for eid in chunk]
    assert sorted(seen_union) == ids_84

    # 54 IDs -> 3 chunks (1 on db + 2 extra sessions).
    extra_calls.clear()
    ids_54 = list(range(1, 55))
    db54 = _StubAsyncSession(rows_by_id=rows_by_id)
    got_54 = await fsf.read_snapshot_fallbacks(db54, ids_54, now=T0)
    assert got_54 == {eid: rows_by_id[eid] for eid in ids_54}
    assert len(db54.pass2_calls) == 1
    assert len(extra_calls) == 2

    # 24 IDs -> 2 chunks (1 on db + 1 extra session).
    extra_calls.clear()
    ids_24 = list(range(1, 25))
    db24 = _StubAsyncSession(rows_by_id=rows_by_id)
    got_24 = await fsf.read_snapshot_fallbacks(db24, ids_24, now=T0)
    assert got_24 == {eid: rows_by_id[eid] for eid in ids_24}
    assert len(db24.pass2_calls) == 1
    assert len(extra_calls) == 1

    # Tight pool headroom (needed <= 2 allowed for 84 IDs) steps down cleanly to 3 chunks.
    extra_calls.clear()
    monkeypatch.setattr(ugr, "parallel_pool_headroom_ok", lambda _e, *, needed, **_kw: needed <= 2)
    db_tight = _StubAsyncSession(rows_by_id=rows_by_id)
    got_tight = await fsf.read_snapshot_fallbacks(db_tight, ids_84, now=T0)
    assert got_tight == {eid: rows_by_id[eid] for eid in ids_84}
    assert len(db_tight.pass2_calls) == 1
    assert len(extra_calls) == 2

    # Rollback kill switch disables chunking cleanly.
    extra_calls.clear()
    monkeypatch.setenv(fsf.SNAPSHOT_FALLBACK_PARALLEL_CHUNKS_ENV, "0")
    db_off = _StubAsyncSession(rows_by_id=rows_by_id)
    got_off = await fsf.read_snapshot_fallbacks(db_off, ids_84, now=T0)
    assert got_off == {eid: rows_by_id[eid] for eid in ids_84}
    assert db_off.pass2_calls == [ids_84]
    assert extra_calls == []


@pytest.mark.asyncio
async def test_pass2_parallel_propagates_chunk_exception_without_partial_return(monkeypatch):
    monkeypatch.setenv(fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_ENV, "0")
    monkeypatch.delenv(fsf.SNAPSHOT_FALLBACK_PARALLEL_CHUNKS_ENV, raising=False)

    fake_engine = object()

    class _FailingExtraSession:
        def __init__(self, *, bind=None, expire_on_commit=False):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, _stmt, _params=None):
            raise RuntimeError("pass2 extra chunk failed")

    monkeypatch.setattr(fsf, "_open_pass2_extra_session", lambda _e: _FailingExtraSession())
    monkeypatch.setattr(ugr, "resolve_postgres_async_engine", lambda _db: fake_engine)
    monkeypatch.setattr(ugr, "parallel_pool_headroom_ok", lambda _e, **_kw: True)

    db = _StubAsyncSession(rows_by_id={i: 0.55 for i in range(1, 31)})
    with pytest.raises(RuntimeError, match="pass2 extra chunk failed"):
        await fsf.read_snapshot_fallbacks(db, list(range(1, 31)), now=T0 + timedelta(seconds=1))
