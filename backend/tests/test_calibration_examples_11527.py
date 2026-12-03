"""Regression tests for #11527: bounded /api/calibration/examples + async Redis cache."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.routes import calibration as cal


class _QueryCanceledError(Exception):
    sqlstate = "57014"


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class _Result:
    def __init__(self, *, scalar=None, rows=()):
        self._scalar = scalar
        self._rows = list(rows)

    def scalar(self):
        return self._scalar

    def all(self):
        return list(self._rows)


class _OwnedCM:
    def __init__(self, session) -> None:
        self.session = session

    async def __aenter__(self):
        self.session.opened = getattr(self.session, "opened", 0) + 1
        return self.session

    async def __aexit__(self, *exc):
        self.session.closed = getattr(self.session, "closed", 0) + 1
        return False


class _UntouchableRequestDB:
    def __init__(self, owned) -> None:
        self.owned = owned

    async def execute(self, stmt, params=None):
        raise AssertionError(f"request session touched unexpectedly: {stmt}")


class _FakeCandidateDB:
    def __init__(
        self,
        clock: _Clock,
        *,
        settled_seeds=(),
        fallback_seeds=(),
        roster=(),
        chunk_rows=(),
        durations=(),
        shares_identity: bool = False,
    ) -> None:
        self.clock = clock
        self.settled_seeds = list(settled_seeds)
        self.fallback_seeds = list(fallback_seeds)
        self.roster = list(roster)
        self.chunk_rows = list(chunk_rows)
        self.durations = list(durations)
        self.shares_identity = shares_identity
        self.timeout_ms: int | None = None
        self.armed: list[int] = []
        self.statements: list[tuple[str, dict | None]] = []
        self.opened = 0
        self.closed = 0

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().startswith("SET LOCAL statement_timeout"):
            self.timeout_ms = int(sql.split("=")[1])
            self.armed.append(self.timeout_ms)
            return _Result()
        self.statements.append((sql, params))
        duration = self.durations.pop(0) if self.durations else 0.0
        if self.timeout_ms is not None and duration * 1000 > self.timeout_ms:
            self.clock.advance(self.timeout_ms / 1000)
            raise _QueryCanceledError("canceling statement due to statement timeout")
        self.clock.advance(duration)
        if "shares_identity" in sql:
            return _Result(scalar=self.shares_identity)
        if "LIMIT :candidate_limit" in sql:
            if "fm.settled_at IS NOT NULL" in sql:
                return _Result(rows=self.settled_seeds)
            return _Result(rows=self.fallback_seeds)
        if "SELECT market_id, vm_id, is_grouped" in sql:
            return _Result(rows=self.roster)
        chunk_ids = set((params or {}).get("vm_roster_market_ids") or ())
        return _Result(rows=[r for r in self.chunk_rows if r.market_id in chunk_ids])


class _HangingOwnedDB:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.opened = 0
        self.closed = 0

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().startswith("SET LOCAL"):
            return _Result()
        self.entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


@pytest.fixture(autouse=True)
def _clean_examples_cache():
    cal._examples_cache.clear()
    yield
    cal._examples_cache.clear()


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(cal, "_examples_clock", c)
    return c


def _sample_row(mid: int, oid: int, *, price: float = 0.74, won: bool = True):
    return SimpleNamespace(
        market_id=mid,
        outcome_id=oid,
        market_name=f"Market {mid}",
        outcome_name=f"Outcome {oid}",
        price=price,
        is_winner=won,
        settle_date=None,
    )


def _body(res):
    if hasattr(res, "body"):
        return json.loads(res.body)
    return res


def _status(res) -> int:
    return getattr(res, "status_code", 200)


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.asyncio
async def test_kalshi_and_polymarket_expand_group_seeds_and_run_chunked_canonical_sql(
    clock, monkeypatch, source
) -> None:
    """#11527: Kalshi & Polymarket resolve virtual-question seeds (with non-null group_id) cleanly."""
    seeds = [
        SimpleNamespace(market_id=101, group_id=f"{source}:evt-1", event_id=None),
    ]
    roster = [
        SimpleNamespace(market_id=101, vm_id=f"g:{source}:evt-1", is_grouped=True),
        SimpleNamespace(market_id=102, vm_id=f"g:{source}:evt-1", is_grouped=True),
    ]
    rows = [_sample_row(101, 1001), _sample_row(102, 1002, won=False)]
    owned = _FakeCandidateDB(clock, settled_seeds=seeds, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = await cal.calibration_examples(
        db=_UntouchableRequestDB(owned),
        source=source,
        bucket=7,
        well_traded=1,
        limit=5,
    )
    assert _status(res) == 200
    body = _body(res)
    assert body["sampling"]["scope"] == "candidate_chunks"
    assert body["sampling"]["basis"] == "live_canonical_population"
    assert sorted(e["outcome_id"] for e in body["examples"]) == [1001, 1002]

    # Seed lookup + candidate roster expansion + frozen chunk query; never full monolith.
    assert any("fm.settled_at IS NOT NULL" in sql for sql, _ in owned.statements)
    assert any("seed_pool AS" in sql for sql, _ in owned.statements)
    assert any("frozen_vm_roster AS" in sql for sql, _ in owned.statements)
    assert not any("ORDER BY RANDOM()" in sql for sql, _ in owned.statements)
    assert (owned.opened, owned.closed) == (1, 1)


@pytest.mark.asyncio
async def test_candidate_seeds_fall_back_to_id_desc_when_settled_at_sparse(
    clock, monkeypatch
) -> None:
    """When settled_at yields < limit rows, fall back cleanly to status='resolved' ORDER BY id DESC."""
    fallback = [
        SimpleNamespace(market_id=501, group_id="kalshi:old-1", event_id=None),
        SimpleNamespace(market_id=502, group_id="kalshi:old-2", event_id=None),
    ]
    roster = [
        SimpleNamespace(market_id=501, vm_id="m:501", is_grouped=False),
        SimpleNamespace(market_id=502, vm_id="m:502", is_grouped=False),
    ]
    owned = _FakeCandidateDB(
        clock,
        settled_seeds=[],
        fallback_seeds=fallback,
        roster=roster,
        chunk_rows=[_sample_row(501, 5001), _sample_row(502, 5002)],
    )
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    body = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(owned), source="kalshi", bucket=7, well_traded=1, limit=5
        )
    )
    assert len(body["examples"]) == 2
    assert any("ORDER BY fm.settled_at DESC" in sql for sql, _ in owned.statements)
    assert any("ORDER BY fm.id DESC" in sql for sql, _ in owned.statements)


@pytest.mark.parametrize("source", ["kalshi", "datagolf"])
@pytest.mark.asyncio
async def test_early_stop_halts_chunk_loop_once_sample_target_is_reached(
    clock, monkeypatch, source
) -> None:
    """Collecting >= 20 rows in early chunks stops scanning remaining chunks."""
    monkeypatch.setattr(cal, "_EXAMPLES_CHUNK_MARKETS", 1)
    roster = [
        SimpleNamespace(market_id=m, vm_id=f"m:{m}", is_grouped=False)
        for m in range(1, 5)
    ]
    # 25 outcomes sitting in market 1 already clear sample_target = max(5*4, 20) = 20.
    chunk_rows = [_sample_row(1, 10_000 + i) for i in range(25)] + [
        _sample_row(m, 20_000 + m) for m in range(2, 5)
    ]
    owned = _FakeCandidateDB(
        clock,
        settled_seeds=[SimpleNamespace(market_id=m, group_id=None, event_id=None) for m in range(1, 5)],
        roster=roster,
        chunk_rows=chunk_rows,
    )
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = await cal.calibration_examples(
        db=_UntouchableRequestDB(owned), source=source, bucket=7, well_traded=1, limit=5
    )
    assert _status(res) == 200
    chunk_execs = [p for sql, p in owned.statements if p and "vm_roster_market_ids" in p]
    assert len(chunk_execs) == 1
    assert chunk_execs[0]["vm_roster_market_ids"] == [1]


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.asyncio
async def test_slow_query_returns_bounded_503_json_never_router_html_timeout(
    clock, monkeypatch, source
) -> None:
    """Slow case (#11527 Done-when): statement timeout returns JSON 503 inside request budget."""
    wall = cal._EXAMPLES_SCOPED_STATEMENT_WALL_S
    owned = _FakeCandidateDB(clock, durations=[wall + 1.0])
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = await cal.calibration_examples(
        db=_UntouchableRequestDB(owned), source=source, bucket=7, well_traded=1, limit=5
    )
    assert _status(res) == 503
    assert _body(res) == {
        "source": source,
        "bucket_idx": 7,
        "reason": "examples_query_timeout",
    }
    assert (owned.opened, owned.closed) == (1, 1)


@pytest.mark.asyncio
async def test_hung_candidate_query_cancels_at_deadline_and_closes_session(
    monkeypatch,
) -> None:
    """Hung checkout/query on kalshi hits event-loop backstop, cancels task, closes owned session."""
    monkeypatch.setattr(cal, "_EXAMPLES_SCOPED_DEADLINE_S", 0.05)
    monkeypatch.setattr(cal, "_EXAMPLES_SCOPED_CLEANUP_S", 0.3)
    owned = _HangingOwnedDB()
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    t0 = time.monotonic()
    res = await cal.calibration_examples(
        db=_UntouchableRequestDB(owned), source="kalshi", bucket=7, well_traded=1, limit=5
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert _status(res) == 503
    assert _body(res) == {
        "source": "kalshi",
        "bucket_idx": 7,
        "reason": "examples_deadline",
    }
    assert owned.cancelled.is_set()
    assert (owned.opened, owned.closed) == (1, 1)


@pytest.mark.asyncio
async def test_shared_async_redis_cache_serves_and_fails_open(
    clock, monkeypatch
) -> None:
    """Async Redis hit avoids DB work, slices limit cleanly, and failures fail open."""
    from app.utils import request_cache as rc_mod

    store: dict[str, str] = {}

    class _FakeAsyncRedis:
        def __init__(self, *, broken: bool = False) -> None:
            self.broken = broken

        async def get(self, key: str):
            if self.broken:
                raise RuntimeError("redis down")
            return store.get(key)

        async def set(self, key: str, value: str, ex=None):
            if self.broken:
                raise RuntimeError("redis down")
            store[key] = value
            return True

    fake_redis = _FakeAsyncRedis()

    async def _get_redis():
        return fake_redis

    monkeypatch.setattr(cal, "_examples_redis_enabled", lambda _db: True)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _get_redis)

    seeds = [SimpleNamespace(market_id=10, group_id=None, event_id=None)]
    roster = [SimpleNamespace(market_id=10, vm_id="m:10", is_grouped=False)]
    rows = [_sample_row(10, 100 + i) for i in range(6)]
    owned = _FakeCandidateDB(clock, settled_seeds=seeds, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    first = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(owned), source="kalshi", bucket=7, well_traded=1, limit=5
        )
    )
    assert len(first["examples"]) == 5
    assert len(store) == 1

    # Simulate another web dyno with empty in-process cache -> hits Redis with 0 DB calls.
    cal._examples_cache.clear()
    second_owned = _FakeCandidateDB(clock)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(second_owned))
    second = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(second_owned), source="kalshi", bucket=7, well_traded=1, limit=3
        )
    )
    assert len(second["examples"]) == 3
    assert second["sampling"]["limit"] == 3
    assert second_owned.statements == []

    # Redis outage must fail open to DB compute cleanly.
    cal._examples_cache.clear()
    fake_redis.broken = True
    third_owned = _FakeCandidateDB(clock, settled_seeds=seeds, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(third_owned))
    third = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(third_owned), source="kalshi", bucket=7, well_traded=1, limit=2
        )
    )
    assert len(third["examples"]) == 2
    assert len(third_owned.statements) > 0


@pytest.mark.asyncio
async def test_shared_redis_cache_keys_isolate_range_filter_and_population_version(
    clock, monkeypatch
) -> None:
    """#11527 review: two ranges, two price-moved filters, and two versions never collide."""
    from app.tasks import precompute_calibration as pc
    from app.utils import request_cache as rc_mod

    store: dict[str, str] = {}

    class _FakeAsyncRedis:
        async def get(self, key: str):
            return store.get(key)

        async def set(self, key: str, value: str, ex=None):
            store[key] = value
            return True

    fake_redis = _FakeAsyncRedis()

    async def _get_redis():
        return fake_redis

    monkeypatch.setattr(cal, "_examples_redis_enabled", lambda _db: True)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _get_redis)

    def _run_with_rows(mid: int, oid: int, price: float, *, bucket: int, wt: int):
        seeds = [SimpleNamespace(market_id=mid, group_id=None, event_id=None)]
        roster = [SimpleNamespace(market_id=mid, vm_id=f"m:{mid}", is_grouped=False)]
        owned = _FakeCandidateDB(
            clock,
            settled_seeds=seeds,
            roster=roster,
            chunk_rows=[_sample_row(mid, oid, price=price)],
        )
        monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))
        return owned, cal.calibration_examples(
            db=_UntouchableRequestDB(owned),
            source="kalshi",
            bucket=bucket,
            well_traded=wt,
            limit=5,
        )

    # 1. Range isolation: bucket 7 vs bucket 2
    monkeypatch.setattr(pc, "CALIBRATION_POPULATION_VERSION", "pop-v1")
    owned7, coro7 = _run_with_rows(701, 7010, 0.75, bucket=7, wt=1)
    res7 = _body(await coro7)
    assert [e["outcome_id"] for e in res7["examples"]] == [7010]
    assert len(owned7.statements) > 0

    cal._examples_cache.clear()
    owned2, coro2 = _run_with_rows(201, 2010, 0.25, bucket=2, wt=1)
    res2 = _body(await coro2)
    assert [e["outcome_id"] for e in res2["examples"]] == [2010]
    assert len(owned2.statements) > 0

    # 2. Price-moved filter isolation: well_traded=1 vs well_traded=0
    cal._examples_cache.clear()
    owned_all, coro_all = _run_with_rows(702, 7020, 0.76, bucket=7, wt=0)
    res_all = _body(await coro_all)
    assert [e["outcome_id"] for e in res_all["examples"]] == [7020]
    assert len(owned_all.statements) > 0

    # 3. Population version isolation: pop-v1 vs pop-v2
    cal._examples_cache.clear()
    monkeypatch.setattr(pc, "CALIBRATION_POPULATION_VERSION", "pop-v2")
    owned_v2, coro_v2 = _run_with_rows(703, 7030, 0.77, bucket=7, wt=1)
    res_v2 = _body(await coro_v2)
    assert [e["outcome_id"] for e in res_v2["examples"]] == [7030]
    assert len(owned_v2.statements) > 0

    assert len(store) == 4


@pytest.mark.parametrize("wt", [True, False])
@pytest.mark.parametrize("use_settled_at", [True, False])
def test_candidate_sql_compiles_for_postgresql_asyncpg(wt: bool, use_settled_at: bool) -> None:
    dialect = postgresql.dialect(paramstyle="numeric")
    c_seeds = text(cal._examples_candidate_seeds_sql(wt, use_settled_at=use_settled_at)).compile(
        dialect=dialect
    )
    assert ":1" in str(c_seeds) and ":2" in str(c_seeds) and ":3" in str(c_seeds)
    c_roster = text(cal._examples_candidate_roster_sql()).compile(dialect=dialect)
    assert "CAST(:2 AS bigint[])" in str(c_roster)
    assert "CAST(:3 AS text[])" in str(c_roster)
    assert "CAST(:4 AS bigint[])" in str(c_roster)


@pytest.mark.asyncio
async def test_write_examples_redis_uses_50h_for_non_empty_and_1h_for_empty(monkeypatch) -> None:
    """#11527: Redis stores populated buckets 50h and empty buckets 1h."""
    from app.utils import request_cache as rc_mod

    seen_ttls: list[int | None] = []

    class _FakeAsyncRedis:
        async def set(self, key: str, value: str, ex=None):
            seen_ttls.append(ex)
            return True

    fake_redis = _FakeAsyncRedis()

    async def _get_redis():
        return fake_redis

    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _get_redis)
    await cal._write_examples_redis("k:populated", {"examples": [{"outcome_id": 1}]})
    await cal._write_examples_redis("k:empty", {"examples": []})
    assert seen_ttls == [cal._EXAMPLES_REDIS_TTL, cal._EXAMPLES_EMPTY_REDIS_TTL]
    assert cal._EXAMPLES_REDIS_TTL == 50 * 3600
    assert cal._EXAMPLES_EMPTY_REDIS_TTL == 3600


@pytest.mark.asyncio
async def test_fast_wave_stops_at_15_seeds_when_limit_reached(clock, monkeypatch) -> None:
    """#11527: dense bucket hits >= limit rows in Wave 1 (15 seeds) without Wave 2 or fallback."""
    fast_limit = cal._EXAMPLES_FAST_CANDIDATE_MARKETS
    seeds = [
        SimpleNamespace(market_id=m, group_id=None, event_id=None)
        for m in range(1, fast_limit + 10)
    ]
    roster = [
        SimpleNamespace(market_id=m, vm_id=f"m:{m}", is_grouped=False)
        for m in range(1, fast_limit + 10)
    ]
    rows = [_sample_row(m, m * 100) for m in range(1, 7)]

    class _LimitedSeedDB(_FakeCandidateDB):
        async def execute(self, stmt, params=None):
            if "LIMIT :candidate_limit" in str(stmt) and "fm.settled_at IS NOT NULL" in str(stmt):
                lim = (params or {}).get("candidate_limit")
                self.statements.append((str(stmt), params))
                return _Result(rows=self.settled_seeds[:lim])
            return await super().execute(stmt, params)

    owned = _LimitedSeedDB(clock, settled_seeds=seeds, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(owned),
            source="kalshi",
            bucket=7,
            well_traded=1,
            limit=5,
        )
    )
    assert len(res["examples"]) == 5
    assert res["sampling"]["seed_limit"] == fast_limit
    seed_queries = [p["candidate_limit"] for sql, p in owned.statements if p and "candidate_limit" in p]
    assert seed_queries == [fast_limit]


@pytest.mark.asyncio
async def test_sparse_wave1_escalates_to_wave2_and_fallback(clock, monkeypatch) -> None:
    """#11527: sparse Wave 1 (< limit usable rows) escalates to 60 seeds and id DESC fallback."""
    fast_limit = cal._EXAMPLES_FAST_CANDIDATE_MARKETS
    # First 15 settled markets produce 0 surviving bucket rows; fallback id DESC supplies 5 rows.
    wave1 = [
        SimpleNamespace(market_id=m, group_id=None, event_id=None)
        for m in range(1, fast_limit + 1)
    ]
    wave2_extra = [
        SimpleNamespace(market_id=100 + m, group_id=None, event_id=None)
        for m in range(1, 5)
    ]
    all_settled = wave1 + wave2_extra
    fallback = [
        SimpleNamespace(market_id=200 + m, group_id=None, event_id=None)
        for m in range(1, 4)
    ]
    roster = [
        SimpleNamespace(market_id=s.market_id, vm_id=f"m:{s.market_id}", is_grouped=False)
        for s in all_settled + fallback
    ]
    # Only seeds 101..104 (Wave 2) have bucket rows (4 < limit=5).
    rows = [_sample_row(100 + m, (100 + m) * 10) for m in range(1, 5)]

    class _EscalatingDB(_FakeCandidateDB):
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "LIMIT :candidate_limit" in sql:
                lim = (params or {}).get("candidate_limit")
                self.statements.append((sql, params))
                if "fm.settled_at IS NOT NULL" in sql:
                    return _Result(rows=self.settled_seeds[:lim])
                return _Result(rows=self.fallback_seeds[:lim])
            if "SELECT market_id, vm_id, is_grouped" in sql:
                seed_ids = set((params or {}).get("seed_ids") or ())
                self.statements.append((sql, params))
                return _Result(rows=[r for r in self.roster if r.market_id in seed_ids])
            return await super().execute(stmt, params)

    owned = _EscalatingDB(clock, settled_seeds=all_settled, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(owned),
            source="polymarket",
            bucket=7,
            well_traded=1,
            limit=5,
        )
    )
    assert sorted(e["outcome_id"] for e in res["examples"]) == [1010, 1020, 1030, 1040]
    assert res["sampling"]["seed_limit"] == cal._EXAMPLES_CANDIDATE_MARKETS
    seed_queries = [p["candidate_limit"] for sql, p in owned.statements if p and "candidate_limit" in p]
    assert seed_queries == [fast_limit, cal._EXAMPLES_CANDIDATE_MARKETS]


@pytest.mark.asyncio
async def test_prewarm_calibration_examples_skips_warm_isolates_errors_and_honors_budget(
    monkeypatch,
) -> None:
    """#11527: prewarmer fills cold buckets, skips warm Redis keys, isolates errors, stops at budget."""
    from app.tasks import precompute_calibration as pc

    monkeypatch.setattr(pc, "CALIBRATION_POPULATION_VERSION", "pop-prewarm-test")
    warm_key = cal._examples_redis_key("pop-prewarm-test", "kalshi", 0, True)

    async def _fake_read(key: str):
        return {"examples": [{"outcome_id": 1}]} if key == warm_key else None

    calls: list[tuple[str, int, int]] = []

    async def _fake_examples(*, db, source: str, bucket: int, well_traded: int = 1, limit: int = 5):
        calls.append((source, bucket, well_traded))
        if bucket == 1:
            raise RuntimeError("boom on bucket 1")
        if bucket == 2:
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=503, content={"reason": "timeout"})
        return {"examples": [{"outcome_id": bucket}]}

    class _DummySessionCM:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(cal, "_read_examples_redis", _fake_read)
    monkeypatch.setattr(cal, "calibration_examples", _fake_examples)

    summary = await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi",),
        buckets=(0, 1, 2, 3),
        well_traded_values=(True,),
        skip_warm=True,
        budget_seconds=60.0,
    )
    assert summary["skipped"] == 1
    assert summary["failed"] == 2  # bucket 1 raised, bucket 2 returned 503
    assert summary["warmed"] == 1  # bucket 3 succeeded
    assert summary["budget_exhausted"] is False
    assert calls == [("kalshi", 1, 1), ("kalshi", 2, 1), ("kalshi", 3, 1)]

    # Budget exhaustion halts before running any buckets when elapsed >= budget.
    calls.clear()
    summary_budget = await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi",),
        buckets=(0, 1),
        skip_warm=False,
        budget_seconds=0.0,
    )
    assert summary_budget["budget_exhausted"] is True
    assert calls == []


def test_precompute_calibration_main_triggers_prewarm_only_on_publish_status(monkeypatch) -> None:
    """#11527: daily calibration task triggers examples prewarm on ok/published, skips otherwise."""
    from app import tasks
    from app.tasks import heavy_memory_turns as turns
    from app.tasks import precompute_calibration as pc

    class _Lease:
        acquired = True
        key = "lease"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    prewarm_calls: list[str] = []
    stub_results = iter([{"status": "ok"}, {"status": "skipped"}, {"ran": "stub"}])

    monkeypatch.setattr("app.utils.single_flight.single_flight", lambda *a, **kw: _Lease())
    monkeypatch.setattr(turns, "clear_calibration_pending", lambda: None)
    monkeypatch.setattr(turns, "log_memory", lambda *a, **kw: None)
    monkeypatch.setattr(turns, "rss_mb", lambda: 100.0)
    monkeypatch.setattr(pc, "_precompute_calibration_main", lambda: None)
    monkeypatch.setattr(tasks, "_tracked_run", lambda _name, _coro: next(stub_results))
    monkeypatch.setattr(
        tasks,
        "_prewarm_calibration_examples_best_effort",
        lambda: prewarm_calls.append("warmed"),
    )

    assert tasks.precompute_calibration_main() == {"status": "ok"}
    assert prewarm_calls == ["warmed"]

    assert tasks.precompute_calibration_main() == {"status": "skipped"}
    assert prewarm_calls == ["warmed"]

    assert tasks.precompute_calibration_main() == {"ran": "stub"}
    assert prewarm_calls == ["warmed"]


@pytest.mark.asyncio
async def test_prewarm_skip_warm_false_refreshes_stale_redis_and_retries_failed_last(
    clock, monkeypatch
) -> None:
    """#11527: skip_warm=False bypasses/overwrites stale Redis entries; failed buckets run last next pass."""
    from app.tasks import precompute_calibration as pc
    from app.utils import request_cache as rc_mod

    cal._PREWARM_LAST_FAILED.clear()
    monkeypatch.setattr(pc, "CALIBRATION_POPULATION_VERSION", "pop-refresh-test")

    stale_key = cal._examples_redis_key("pop-refresh-test", "kalshi", 0, True)
    store: dict[str, str] = {
        stale_key: json.dumps(
            {
                "source": "kalshi",
                "bucket_idx": 0,
                "examples": [{"outcome_id": 9999}],
                "note": None,
                "population_version": "pop-refresh-test",
                "sampling": {"limit": 5},
            }
        )
    }

    class _FakeAsyncRedis:
        async def get(self, key: str):
            return store.get(key)

        async def set(self, key: str, value: str, ex=None):
            store[key] = value
            return True

    async def _get_redis():
        return _FakeAsyncRedis()

    seeds = [SimpleNamespace(market_id=11, group_id=None, event_id=None)]
    roster = [SimpleNamespace(market_id=11, vm_id="m:11", is_grouped=False)]
    rows = [_sample_row(11, 2024)]
    owned = _FakeCandidateDB(clock, settled_seeds=seeds, roster=roster, chunk_rows=rows)

    class _DummySessionCM:
        async def __aenter__(self):
            return _UntouchableRequestDB(owned)

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(cal, "_examples_redis_enabled", lambda _db: True)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _get_redis)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    # 1. skip_warm=False bypasses stale Redis & L1 cache and writes fresh examples to Redis.
    cal._examples_cache["kalshi|0|1|5"] = ({"examples": [{"outcome_id": 8888}]}, time.time())
    summary = await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi",),
        buckets=(0,),
        well_traded_values=(True,),
        skip_warm=False,
        budget_seconds=60.0,
    )
    assert summary["warmed"] == 1
    assert summary["skipped"] == 0
    refreshed = json.loads(store[stale_key])
    assert [e["outcome_id"] for e in refreshed["examples"]] == [2024]

    # 2. Failed bucket is moved to the back on the subsequent prewarm pass.
    cal._PREWARM_LAST_FAILED.clear()
    seen_order: list[int] = []

    async def _fake_examples(*, db, source: str, bucket: int, well_traded: int = 1, limit: int = 5):
        seen_order.append(bucket)
        if bucket == 1 and len(seen_order) == 1:
            raise RuntimeError("transient slow bucket")
        return {"examples": [{"outcome_id": bucket}]}

    monkeypatch.setattr(cal, "calibration_examples", _fake_examples)
    await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi",),
        buckets=(1, 2),
        well_traded_values=(True,),
        skip_warm=False,
        budget_seconds=60.0,
    )
    assert seen_order == [1, 2]
    assert ("kalshi", True, 1) in cal._PREWARM_LAST_FAILED

    seen_order.clear()
    await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi",),
        buckets=(1, 2),
        well_traded_values=(True,),
        skip_warm=False,
        budget_seconds=60.0,
    )
    assert seen_order == [2, 1]
    cal._PREWARM_LAST_FAILED.clear()


def test_prewarm_best_effort_hook_catches_prewarm_exceptions(monkeypatch) -> None:
    """#11527: _prewarm_calibration_examples_best_effort isolates exceptions and returns None."""
    from app import tasks
    from app.tasks import base as tasks_base

    class _FakeEngine:
        async def dispose(self):
            return None

    async def _boom(**_kwargs):
        raise RuntimeError("prewarm boom")

    monkeypatch.setattr(tasks_base, "_get_task_engine", lambda: _FakeEngine())
    monkeypatch.setattr(cal, "prewarm_calibration_examples", _boom)

    assert tasks._prewarm_calibration_examples_best_effort() is None


@pytest.mark.asyncio
async def test_candidate_sample_wave2_skips_seen_vm_ids_from_wave1(clock, monkeypatch) -> None:
    """#11527: Wave 2 never re-evaluates a vm_id already covered in Wave 1."""
    fast_limit = cal._EXAMPLES_FAST_CANDIDATE_MARKETS
    wave1 = [
        SimpleNamespace(market_id=m, group_id=None, event_id=None)
        for m in range(1, fast_limit + 1)
    ]
    wave2 = wave1 + [
        SimpleNamespace(market_id=101, group_id=None, event_id=None),
    ]
    # Overlapping vm_id g:kalshi:shared returned for Wave 1 seed 1 AND Wave 2 seed 101.
    roster = [
        SimpleNamespace(market_id=1, vm_id="g:kalshi:shared", is_grouped=True),
        SimpleNamespace(market_id=101, vm_id="g:kalshi:shared", is_grouped=True),
    ]
    rows = [_sample_row(1, 1001), _sample_row(101, 1002)]

    class _OverlapDB(_FakeCandidateDB):
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "LIMIT :candidate_limit" in sql:
                lim = (params or {}).get("candidate_limit")
                self.statements.append((sql, params))
                if "fm.settled_at IS NOT NULL" in sql:
                    return _Result(rows=wave1 if lim == fast_limit else wave2)
                return _Result(rows=[])
            if "SELECT market_id, vm_id, is_grouped" in sql:
                seed_ids = set((params or {}).get("seed_ids") or ())
                self.statements.append((sql, params))
                return _Result(rows=[r for r in roster if r.market_id in seed_ids])
            return await super().execute(stmt, params)

    owned = _OverlapDB(clock, settled_seeds=wave2, roster=roster, chunk_rows=rows)
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = _body(
        await cal.calibration_examples(
            db=_UntouchableRequestDB(owned),
            source="kalshi",
            bucket=7,
            well_traded=1,
            limit=5,
        )
    )
    chunk_execs = [p["vm_roster_market_ids"] for _s, p in owned.statements if p and "vm_roster_market_ids" in p]
    assert chunk_execs == [[1]]
    assert [e["outcome_id"] for e in res["examples"]] == [1001]


def test_prewarm_best_effort_hook_uses_skip_warm_true(monkeypatch) -> None:
    """#11527: scheduled calibration prewarm hook passes skip_warm=True (fill what is missing)."""
    from app import tasks
    from app.tasks import base as tasks_base

    class _FakeEngine:
        async def dispose(self):
            return None

    seen_calls: list[dict] = []

    async def _fake_prewarm(**kwargs):
        seen_calls.append(dict(kwargs))
        return {"warmed": 2, "skipped": 58, "failed": 0, "budget_exhausted": False}

    monkeypatch.setattr(tasks_base, "_get_task_engine", lambda: _FakeEngine())
    monkeypatch.setattr(cal, "prewarm_calibration_examples", _fake_prewarm)

    summary = tasks._prewarm_calibration_examples_best_effort()
    assert summary is not None and summary["skipped"] == 58
    assert len(seen_calls) == 1
    assert seen_calls[0]["skip_warm"] is True


@pytest.mark.asyncio
async def test_prewarm_budget_stop_is_completed_by_next_skip_warm_true_pass(
    monkeypatch,
) -> None:
    """#11527: when pass 1 stops on budget, pass 2 with skip_warm=True skips warm points and fills the rest."""
    from app.tasks import precompute_calibration as pc

    cal._PREWARM_LAST_FAILED.clear()
    monkeypatch.setattr(pc, "CALIBRATION_POPULATION_VERSION", "pop-resume-test")

    redis_store: dict[str, dict] = {}

    async def _fake_read(key: str):
        return redis_store.get(key)

    clock = {"now": 100.0}
    monkeypatch.setattr(cal.time, "monotonic", lambda: clock["now"])

    class _DummySessionCM:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    computed: list[tuple[str, int]] = []

    async def _fake_examples(*, db, source: str, bucket: int, well_traded: int = 1, limit: int = 5):
        computed.append((source, bucket))
        clock["now"] += 3.0
        redis_key = cal._examples_redis_key("pop-resume-test", source, bucket, bool(well_traded))
        payload = {"examples": [{"outcome_id": bucket}]}
        redis_store[redis_key] = payload
        return payload

    monkeypatch.setattr(cal, "_read_examples_redis", _fake_read)
    monkeypatch.setattr(cal, "calibration_examples", _fake_examples)

    # Pass 1 stops at budget=6.0s after filling sources s1/s2 bucket 0; s3/s4 remain unreached.
    pass1 = await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi", "polymarket", "odds_api_spreads", "odds_api_totals"),
        buckets=(0,),
        well_traded_values=(True,),
        skip_warm=True,
        budget_seconds=6.0,
    )
    assert pass1["warmed"] == 2
    assert pass1["skipped"] == 0
    assert pass1["failed"] == 0
    assert pass1["budget_exhausted"] is True
    assert computed == [("kalshi", 0), ("polymarket", 0)]

    # Pass 2 (skip_warm=True) skips already-warmed sources and reaches spreads/totals.
    computed.clear()
    pass2 = await cal.prewarm_calibration_examples(
        db_factory=lambda: _DummySessionCM(),
        sources=("kalshi", "polymarket", "odds_api_spreads", "odds_api_totals"),
        buckets=(0,),
        well_traded_values=(True,),
        skip_warm=True,
        budget_seconds=6.0,
    )
    assert pass2["warmed"] == 2
    assert pass2["skipped"] == 2
    assert pass2["failed"] == 0
    assert pass2["budget_exhausted"] is False
    assert computed == [("odds_api_spreads", 0), ("odds_api_totals", 0)]
