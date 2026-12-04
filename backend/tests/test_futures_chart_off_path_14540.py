"""Guard tests for #14540 Call 121 (off-request-path large/long-range chart responses)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as _SASession

from app.models.models import Base, FuturesChartCache, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome, UserPin
from app.routes import futures as futures_route
from app.services import futures_chart_cache as fcc
from app.utils import futures_chart_budget as chart_budget
from app.utils import futures_page_cache as _futures_page_cache
from app.utils.futures_verified_title import SOURCE as REPRESENTATION_SOURCE

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _clean_page_cache():
    _futures_page_cache._reset_for_tests()
    yield
    _futures_page_cache._reset_for_tests()


@compiles(JSONB, "sqlite")
def _jsonb_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


class _AsyncSqliteShim:
    """AsyncSession-compatible shim wrapping sync SQLite Session (matches test_futures_chart_cache_14002)."""

    def __init__(self, maker):
        self._maker = maker
        self._s = None

    async def __aenter__(self):
        self._s = self._maker()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._s is not None:
            self._s.close()

    def __getattr__(self, name):
        return getattr(self._s, name)

    async def execute(self, statement, params=None):
        if params is None:
            return self._s.execute(statement)
        return self._s.execute(statement, params)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()

    @asynccontextmanager
    async def begin_nested(self):
        tx = self._s.begin_nested()
        try:
            yield tx
        except Exception:
            tx.rollback()
            raise
        else:
            tx.commit()


async def _sqlite_session_factory():
    engine = create_engine("sqlite://")
    tables = [
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        FuturesOddsSnapshot.__table__,
        FuturesChartCache.__table__,
        UserPin.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)

    def _maker():
        return _SASession(engine, expire_on_commit=False)

    return engine, lambda: _AsyncSqliteShim(_maker)


async def _seed_market(
    db,
    *,
    market_id: int,
    outcome_count: int,
    created_at: datetime | None = None,
    with_snapshots: bool = True,
) -> tuple[FuturesMarket, list[FuturesOutcome]]:
    now = datetime.now(UTC)
    market = FuturesMarket(
        id=market_id,
        name=f"Large Futures {market_id}",
        source="kalshi",
        external_id=f"KX-{market_id}",
        canonical_market_key=f"cand-{market_id}",
        status="open",
        mutually_exclusive=True,
        volume=100_000.0,
        volume_24h=10_000.0,
        created_at=created_at or (now - timedelta(days=30)),
    )
    db.add(market)
    outcomes: list[FuturesOutcome] = []
    for idx in range(outcome_count):
        oid = market_id * 100 + idx + 1
        prob = round(max(0.01, (outcome_count - idx) / (outcome_count * (outcome_count + 1) / 2)), 4)
        out = FuturesOutcome(
            id=oid,
            market_id=market_id,
            name=f"Contender {idx + 1}",
            external_id=f"ext-{oid}",
            current_probability=prob,
            opening_probability=prob,
            rank=idx + 1,
            last_updated=now,
            volume_24h=500.0,
        )
        db.add(out)
        outcomes.append(out)
        if with_snapshots:
            for h_back in (1, 12, 240, 600):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid,
                        bookmaker="kalshi",
                        probability=prob,
                        yes_bid=prob,
                        yes_ask=prob,
                        last_price=prob,
                        volume=100.0,
                        captured_at=now - timedelta(hours=h_back),
                    )
                )
    await db.commit()
    return market, outcomes


def test_web_chart_budget_stays_strictly_under_supervisor_ping_timeout():
    assert chart_budget.FUTURES_CHART_TIMEOUT_MS < 5_000


def test_response_scope_key_roundtrip_and_length():
    for args in (
        ("hist", {"full_range": True, "top_n": 10}),
        ("tl", {"full_range": True, "top_n": 10}),
        ("hist", {"hours": 4320, "top_n": 10}),
        ("tl", {"hours": 8760, "top_n": 50}),
    ):
        skey = fcc.response_scope_key(args[0], **args[1])
        assert len(skey) <= 48
        parsed = fcc.parse_scope_key(skey)
        assert parsed.scope_type == "response"
        assert parsed.route_kind == args[0]


@pytest.mark.anyio
async def test_large_long_range_history_miss_serves_shorter_window_enqueues_and_logs(
    monkeypatch, caplog
):
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        calls: list[tuple[int, str | None]] = []

        async def _guarded_get_history(*, market_id, hours, history_range=None, **_kwargs):
            calls.append((int(hours), history_range))
            if history_range == "full" or int(hours) > 168:
                raise AssertionError("web worker attempted inline full/long-range build!")
            return {
                "market_id": market_id,
                "market_name": "Large Futures 86832",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [{"outcome_id": 8683201, "name": "Contender 1", "history": []}],
                "total_data_points": 42,
            }

        enqueue_mock = []
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueue_mock.append((mid, skey)) or True,
        )
        monkeypatch.setattr(
            futures_route,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueue_mock.append((mid, skey)) or True,
        )
        monkeypatch.setattr(futures_route, "get_futures_history", _guarded_get_history)

        async with maker() as db:
            await _seed_market(db, market_id=86832, outcome_count=16, with_snapshots=False)
            with caplog.at_level(logging.INFO, logger=futures_route.__name__):
                resp = await futures_route.get_futures_history_cached(
                    86832,
                    outcome_id=None,
                    hours=168,
                    top_n=10,
                    champion=None,
                    db=db,
                    history_range="full",
                    fresh=False,
                )

        assert resp.status_code == 200
        assert resp.headers.get("X-Feed-Cache") == "shorter-fallback"
        body = json.loads(resp.body)
        assert body["preparing"] is True
        assert body["preparing_full_range"] is True
        assert body["preparing_scope"] == "resp:hist:full:t10"
        assert body["served_hours"] == 168
        assert body["outcomes"]  # non-empty real chart (Call 121 #2)
        assert body["venue_history"]["fill"] == "requested"
        assert calls == [(168, None)]
        assert enqueue_mock == [(86832, "resp:hist:full:t10")]
        assert any("futures_chart_shorter_fallback" in rec.message for rec in caplog.records)
        # Never poisoned L1 page cache with fallback.
        assert (
            _futures_page_cache.read(
                _futures_page_cache.history_key(86832, None, 168, 10, None, "full")
            )
            is None
        )
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_large_long_range_history_and_timeline_serve_kept_copy_and_block_fresh_inline(
    monkeypatch,
):
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )
        monkeypatch.setattr(
            futures_route,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )

        async def _forbid_inline(*_args, **_kwargs):
            raise AssertionError("kept chart must be served without invoking inline builder")

        monkeypatch.setattr(futures_route, "get_futures_history", _forbid_inline)
        monkeypatch.setattr(futures_route, "get_probability_timeline", _forbid_inline)

        async with maker() as db:
            market, outcomes = await _seed_market(db, market_id=90012, outcome_count=14, with_snapshots=False)
            fp = fcc.compute_market_fingerprint(
                [o.id for o in outcomes], mutually_exclusive=True, source="kalshi"
            )
            now = datetime.now(UTC)
            stale_built = now - timedelta(hours=4)

            hist_payload = {
                "market_id": 90012,
                "market_name": market.name,
                "hours": 168,
                "actual_hours": 720,
                "built_at": stale_built.isoformat(),
                "outcomes": [{"outcome_id": outcomes[0].id, "name": "Contender 1", "history": []}],
                "total_data_points": 500,
            }
            tl_payload = {
                "market_id": 90012,
                "market_name": market.name,
                "sport_category": None,
                "source": "kalshi",
                "hours": 168,
                "actual_hours": 720,
                "top": 10,
                "bucket_seconds": 3600,
                "built_at": now.isoformat(),
                "timeline": [{"timestamp": now.isoformat(), "outcomes": {"Contender 1": 0.5}}],
                "outcomes": [{"id": outcomes[0].id, "name": "Contender 1", "current_probability": 0.5, "rank": 1}],
            }
            db.add(
                FuturesChartCache(
                    market_id=90012,
                    scope_key="resp:hist:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=stale_built,
                    watermark_captured_at=stale_built,
                    tail_from=None,
                    row_count=500,
                    rows_zlib=fcc.encode_cached_response_bytes(hist_payload),
                    last_read_at=now,
                    dirty=False,
                )
            )
            db.add(
                FuturesChartCache(
                    market_id=90012,
                    scope_key="resp:tl:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=now,
                    watermark_captured_at=now,
                    tail_from=None,
                    row_count=100,
                    rows_zlib=fcc.encode_cached_response_bytes(tl_payload),
                    last_read_at=now,
                    dirty=False,
                )
            )
            await db.commit()

            # Even stale kept copy (> 30m) is served cleanly and queues background refresh.
            hist_resp = await futures_route.get_futures_history_cached(
                90012,
                outcome_id=None,
                hours=168,
                top_n=10,
                champion=None,
                db=db,
                history_range="full",
                fresh=False,
            )
            assert hist_resp.status_code == 200
            assert hist_resp.headers.get("X-Feed-Cache") == "chart-store-stale"
            assert json.loads(hist_resp.body)["built_at"] == stale_built.isoformat()

            # `?fresh=true` still serves kept copy + enqueues refresh without running inline.
            fresh_resp = await futures_route.get_futures_history_cached(
                90012,
                outcome_id=None,
                hours=168,
                top_n=10,
                champion=None,
                db=db,
                history_range="full",
                fresh=True,
            )
            assert fresh_resp.status_code == 200
            assert fresh_resp.headers.get("X-Feed-Cache") == "chart-store-stale"

            # Fresh kept timeline serves directly with X-Feed-Cache: chart-store.
            tl_resp = await futures_route.get_probability_timeline_cached(
                90012,
                top=10,
                hours=168,
                db=db,
                representation=REPRESENTATION_SOURCE,
                history_range="full",
                fresh=False,
            )
            assert tl_resp.status_code == 200
            assert tl_resp.headers.get("X-Feed-Cache") == "chart-store"
            assert json.loads(tl_resp.body)["bucket_seconds"] == 3600
            assert (90012, "resp:hist:full:t10") in enqueued
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_probability_timeline_miss_preserves_non_optional_ios_fields_on_shorter_fallback(
    monkeypatch,
):
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        monkeypatch.setattr(fcc, "enqueue_futures_chart_cache_fill", lambda *_a: True)
        monkeypatch.setattr(futures_route, "enqueue_futures_chart_cache_fill", lambda *_a: True)

        async def _guarded_tl(*, market_id, hours, history_range=None, **_kwargs):
            assert history_range is None
            assert int(hours) == 168
            return {
                "market_id": market_id,
                "market_name": "Large Futures 90015",
                "sport_category": None,
                "source": "kalshi",
                "hours": hours,
                "actual_hours": hours,
                "top": 10,
                "bucket_seconds": 3600,
                "timeline": [{"timestamp": datetime.now(UTC).isoformat(), "outcomes": {"Contender 1": 0.5}}],
                "outcomes": [{"id": 9001501, "name": "Contender 1", "current_probability": 0.5, "rank": 1}],
            }

        monkeypatch.setattr(futures_route, "get_probability_timeline", _guarded_tl)

        async with maker() as db:
            await _seed_market(db, market_id=90015, outcome_count=12, with_snapshots=False)
            resp = await futures_route.get_probability_timeline_cached(
                90015,
                top=10,
                hours=4320,
                db=db,
                representation=REPRESENTATION_SOURCE,
                history_range="full",
                fresh=False,
            )

        assert resp.status_code == 200
        assert resp.headers.get("X-Feed-Cache") == "shorter-fallback"
        body = json.loads(resp.body)
        assert body["bucket_seconds"] == 3600
        assert body["timeline"]
        assert body["outcomes"]
        assert body["preparing"] is True
        assert body["requested_hours"] == 4320
        assert body["served_hours"] == 168
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_short_7d_and_small_markets_stay_on_normal_inline_path(monkeypatch):
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda *_a: (_ for _ in ()).throw(AssertionError("should not enqueue")),
        )
        seen: list[tuple[int, int, str | None]] = []

        async def _ok_history(*, market_id, hours, history_range=None, **_kwargs):
            seen.append((int(market_id), int(hours), history_range))
            return {
                "market_id": market_id,
                "market_name": f"M-{market_id}",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [],
                "total_data_points": 0,
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _ok_history)

        async with maker() as db:
            await _seed_market(db, market_id=90020, outcome_count=16, with_snapshots=False)
            await _seed_market(db, market_id=90021, outcome_count=3, with_snapshots=False)

            # 1) Large market, short 7d (`hours=168`, `range=None`): normal inline path.
            r1 = await futures_route.get_futures_history_cached(
                90020, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert r1.status_code == 200
            assert r1.headers.get("X-Feed-Cache") == "miss"

            # 2) Small market (3 outcomes), `range=full`: normal inline path.
            r2 = await futures_route.get_futures_history_cached(
                90021, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range="full", fresh=False
            )
            assert r2.status_code == 200
            assert r2.headers.get("X-Feed-Cache") == "miss"

        assert seen == [(90020, 168, None), (90021, 168, "full")]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_worker_fill_persists_resp_scope_and_candidates_prewarm_recent_and_pinned(monkeypatch):
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        now = datetime.now(UTC)

        async def _worker_build_hist(*, market_id, hours, history_range=None, **_kwargs):
            assert chart_budget.BYPASS_OFF_PATH_CHART_GATE.get() is True
            assert chart_budget.CURRENT_CHART_DEADLINE.get() is not None
            return {
                "market_id": market_id,
                "market_name": f"Large Futures {market_id}",
                "hours": hours,
                "actual_hours": 900,
                "outcomes": [{"outcome_id": market_id * 100 + 1, "name": "Contender 1", "history": []}],
                "total_data_points": 123,
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _worker_build_hist)

        async with maker() as db:
            # Top market (already old) + recently opened large market + pinned large market.
            await _seed_market(db, market_id=90030, outcome_count=8, created_at=now - timedelta(days=2), with_snapshots=False)
            await _seed_market(db, market_id=90031, outcome_count=8, created_at=now - timedelta(days=90), with_snapshots=False)
            # Adjust volume on 90031 low so it enters solely via UserPin!
            m_pin = (await db.execute(select(FuturesMarket).where(FuturesMarket.id == 90031))).scalar_one()
            m_pin.volume = 1.0
            m_pin.volume_24h = 0.0
            db.add(UserPin(user_id=1, pin_type="future", target_id=90031))
            await db.commit()

            # Fill response scope via worker helper.
            res = await fcc.fill_futures_chart_cache_scope_async(db, 90030, "resp:hist:full:t10", now=now)
            assert res["terminal"] == "complete"
            row = (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 90030,
                        FuturesChartCache.scope_key == "resp:hist:full:t10",
                    )
                )
            ).scalar_one()
            assert row.fill_status == "ready"
            assert row.tail_from is None
            stored_json = json.loads(fcc.decode_cached_response_bytes(row.rows_zlib))
            assert stored_json["total_data_points"] == 123
            assert "built_at" in stored_json

            # Drift check must safely ignore resp:* rows.
            drifted = await fcc._select_out_of_step_cache_scopes(db)
            assert (90030, "resp:hist:full:t10") not in drifted

            # Candidates prewarm recent 7d large markets and pinned large markets.
            cands = await fcc.select_futures_chart_cache_candidates(db, now=now, limit=50)
            assert (90031, "resp:hist:full:t10") in cands
            assert (90031, "resp:tl:full:t10") in cands
            assert (90030, "resp:tl:full:t10") in cands
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_midsize_168h_and_verified_title_timeouts_serve_shorter_fallback_and_dedup_enqueue(
    monkeypatch, caplog
):
    """Fable Items 1, 4, 12: 168h mid-size and verified_title timeouts return 200 shorter chart + 1 enqueue."""
    from fastapi import HTTPException

    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        dispatched: list[tuple[int, str]] = []
        redis_locks: dict[str, str] = {}

        class _FakeRedis:
            def set(self, key, val, ex=None, nx=False):
                if nx and key in redis_locks:
                    return False
                redis_locks[key] = str(val)
                return True

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: _FakeRedis())
        monkeypatch.setattr(
            "app.tasks.fill_futures_chart_cache_scope",
            type("_Delay", (), {"delay": staticmethod(lambda mid, skey: dispatched.append((mid, skey)))})(),
        )

        async def _slow_168_hist(*, market_id, hours, history_range=None, **_kwargs):
            if int(hours) >= 168:
                raise HTTPException(status_code=504, detail="Chart history timed out")
            return {
                "market_id": market_id,
                "market_name": f"Midsize {market_id}",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [{"outcome_id": 900401, "name": "Leader", "history": []}],
                "total_data_points": 12,
            }

        async def _slow_full_tl(*, market_id, top, hours, representation="source", history_range=None, **_kwargs):
            if history_range == "full" or int(hours) > 168:
                raise HTTPException(status_code=504, detail="Chart history timed out")
            return {
                "market_id": market_id,
                "market_name": f"Midsize {market_id}",
                "hours": hours,
                "actual_hours": hours,
                "top": top,
                "timeline": [{"timestamp": datetime.now(UTC).isoformat(), "outcomes": {"Leader": 0.6}}],
                "outcomes": [
                    {
                        "id": 900401,
                        "name": "Leader",
                        "current_probability": 0.6,
                        "contributing_sources": ["kalshi"],
                        "rank": 1,
                    }
                ],
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _slow_168_hist)
        monkeypatch.setattr(futures_route, "get_probability_timeline", _slow_full_tl)
        monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)

        async with maker() as db:
            # Mid-size market (4 outcomes < 12 threshold) hits inline 3.5s budget on 168h.
            await _seed_market(db, market_id=90040, outcome_count=4, with_snapshots=False)

            caplog.clear()
            with caplog.at_level(logging.INFO):
                resp1 = await futures_route.get_futures_history_cached(
                    90040, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range=None, fresh=False
                )
            assert resp1.status_code == 200
            assert resp1.headers.get("X-Feed-Cache") == "shorter-fallback"
            body1 = json.loads(resp1.body)
            assert body1["preparing"] is True
            assert body1["requested_hours"] == 168
            assert body1["served_hours"] == 24
            assert body1["preparing_scope"] == "resp:hist:h168:t10"
            assert any(
                "futures_chart_shorter_fallback" in rec.message and "route=hist" in rec.message
                for rec in caplog.records
            )
            assert dispatched == [(90040, "resp:hist:h168:t10")]

            # Second identical 168h request while build is queued must NOT enqueue a second task.
            resp2 = await futures_route.get_futures_history_cached(
                90040, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert resp2.status_code == 200
            assert json.loads(resp2.body)["served_hours"] == 24
            assert dispatched == [(90040, "resp:hist:h168:t10")]

            # Item 12: verified_title timeline hitting timeout also returns 200 shorter fallback.
            tl_resp = await futures_route.get_probability_timeline_cached(
                90040, top=10, hours=168, db=db, representation="verified_title", history_range="full", fresh=False
            )
            assert tl_resp.status_code == 200
            assert tl_resp.headers.get("X-Feed-Cache") == "shorter-fallback"
            tl_body = json.loads(tl_resp.body)
            assert tl_body["preparing"] is True
            assert tl_body["served_hours"] == 168
            assert tl_body["timeline"]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_shortest_window_timeout_still_returns_504(monkeypatch):
    """Fable Item 1: 504 remains only when even the shortest fallback window cannot be built."""
    from fastapi import HTTPException

    engine, maker = await _sqlite_session_factory()
    try:
        async def _always_timeout(**_kwargs):
            raise HTTPException(status_code=504, detail="Chart history timed out")

        monkeypatch.setattr(futures_route, "get_futures_history", _always_timeout)
        async with maker() as db:
            await _seed_market(db, market_id=90041, outcome_count=3, with_snapshots=False)
            with pytest.raises(HTTPException) as exc_info:
                await futures_route.get_futures_history_cached(
                    90041, outcome_id=None, hours=6, top_n=10, champion=None, db=db, history_range=None, fresh=False
                )
            assert exc_info.value.status_code == 504
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_candidates_with_40k_recent_small_markets_runs_in_db_without_id_list():
    """Fable Item 5: 40,000 recent small open markets stay inside SQL and never blow driver params."""
    from sqlalchemy import event, insert

    engine, maker = await _sqlite_session_factory()
    max_params_seen = 0

    def _on_before_cursor(_conn, _cursor, _stmt, parameters, _context, _executemany):
        nonlocal max_params_seen
        if isinstance(parameters, (list, tuple)):
            if parameters and isinstance(parameters[0], (list, tuple, dict)):
                for item in parameters:
                    max_params_seen = max(max_params_seen, len(item))
            else:
                max_params_seen = max(max_params_seen, len(parameters))
        elif isinstance(parameters, dict):
            max_params_seen = max(max_params_seen, len(parameters))

    try:
        now = datetime.now(UTC)
        with engine.begin() as conn:
            batch_markets = []
            batch_outcomes = []
            for idx in range(1, 40_001):
                mid = 200_000 + idx
                batch_markets.append(
                    {
                        "id": mid,
                        "name": f"Small {mid}",
                        "source": "polymarket",
                        "external_id": f"pm-{mid}",
                        "canonical_market_key": f"ck-{mid}",
                        "status": "open",
                        "mutually_exclusive": False,
                        "volume": 10.0,
                        "volume_24h": 1.0,
                        "created_at": now - timedelta(days=1),
                    }
                )
                batch_outcomes.append(
                    {
                        "id": mid * 10,
                        "market_id": mid,
                        "name": "Yes",
                        "external_id": f"yes-{mid}",
                        "current_probability": 0.5,
                        "rank": 1,
                    }
                )
                if len(batch_markets) >= 1000:
                    conn.execute(insert(FuturesMarket), batch_markets)
                    conn.execute(insert(FuturesOutcome), batch_outcomes)
                    batch_markets.clear()
                    batch_outcomes.clear()

        async with maker() as db:
            # 1 recent large open market that SHOULD be discovered alongside the 40k small ones.
            await _seed_market(db, market_id=299_999, outcome_count=8, created_at=now - timedelta(days=1), with_snapshots=False)
            m_recent = (await db.execute(select(FuturesMarket).where(FuturesMarket.id == 299_999))).scalar_one()
            m_recent.volume = 1.0
            m_recent.volume_24h = 0.0
            await db.commit()

            event.listen(engine, "before_cursor_execute", _on_before_cursor)
            try:
                cands = await fcc.select_futures_chart_cache_candidates(db, now=now, limit=250)
            finally:
                event.remove(engine, "before_cursor_execute", _on_before_cursor)

            assert max_params_seen <= 200, f"unexpected huge SQL parameter list: {max_params_seen}"
            assert (299_999, "resp:hist:full:t10") in cands
            assert (299_999, "resp:tl:full:t10") in cands
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_oversized_response_rebuild_preserves_existing_kept_answer(monkeypatch):
    """Fable Item 6: response_payload_too_large keeps previous ready rows_zlib and built_at."""
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        now = datetime.now(UTC)
        good_built_at = now - timedelta(hours=1)
        good_blob = fcc.encode_cached_response_bytes(
            {"market_id": 90050, "market_name": "Good", "outcomes": [], "total_data_points": 5}
        )

        async with maker() as db:
            await _seed_market(db, market_id=90050, outcome_count=8, with_snapshots=False)
            outcomes = (await db.execute(select(FuturesOutcome).where(FuturesOutcome.market_id == 90050))).scalars().all()
            fp = fcc.compute_market_fingerprint([o.id for o in outcomes], mutually_exclusive=True, source="kalshi")
            db.add(
                FuturesChartCache(
                    market_id=90050,
                    scope_key="resp:hist:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    fill_fail_streak=0,
                    watermark_captured_at=good_built_at,
                    row_count=5,
                    rows_zlib=good_blob,
                    built_at=good_built_at,
                    dirty=True,
                )
            )
            await db.commit()

            async def _huge_hist(*, market_id, **_kwargs):
                return {
                    "market_id": market_id,
                    "market_name": "Huge",
                    "outcomes": [{"outcome_id": 1, "name": "X" * 5000, "history": []}],
                    "total_data_points": 1,
                }

            monkeypatch.setattr(futures_route, "get_futures_history", _huge_hist)
            monkeypatch.setattr(fcc, "MAX_RESPONSE_ZLIB_BYTES", 32)
            res = await fcc.fill_futures_chart_cache_scope_async(db, 90050, "resp:hist:full:t10", now=now)
            assert res["terminal"] == "failed"
            assert res["reason"] == "response_payload_too_large"

            row = (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 90050,
                        FuturesChartCache.scope_key == "resp:hist:full:t10",
                    )
                )
            ).scalar_one()
            assert row.fill_status == "ready"
            assert row.rows_zlib == good_blob
            assert row.row_count == 5
            assert row.built_at is not None
    finally:
        engine.dispose()


def test_no_market_id_86832_hardcode_in_route_or_cache_service():
    """Fable Items 3 & 7: 86832 must not be special-cased by ID in code paths."""
    import inspect

    assert "86832" not in inspect.getsource(futures_route._is_large_chart_off_path_candidate)
    assert "86832" not in inspect.getsource(fcc.select_futures_chart_cache_candidates)


@pytest.mark.anyio
async def test_candidates_prewarm_client_windows_and_web_all_canonicalizes_to_full(monkeypatch):
    """Fable Item 8: prewarm app/web windows & top counts + map web dynamic All onto full."""
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        now = datetime.now(UTC)

        async def _forbid_inline(*_a, **_kw):
            raise AssertionError("canonicalized web All hit must not build inline")

        monkeypatch.setattr(futures_route, "get_futures_history", _forbid_inline)

        async with maker() as db:
            market_top, outcomes = await _seed_market(
                db,
                market_id=90060,
                outcome_count=10,
                created_at=now - timedelta(days=130),
                with_snapshots=False,
            )
            fp = fcc.compute_market_fingerprint(
                [o.id for o in outcomes], mutually_exclusive=True, source="kalshi"
            )
            # Dynamic web "All" (130d -> ceil(130*24 + 24) = 3144h) and fallback 8760h map to full.
            assert (
                fcc.resolve_response_scope_key(
                    "hist", hours=3144, full_range=False, top_n=10, market=market_top, now=now
                )
                == "resp:hist:full:t10"
            )
            assert (
                fcc.resolve_response_scope_key(
                    "hist", hours=8760, full_range=False, top_n=10, market=market_top, now=now
                )
                == "resp:hist:full:t10"
            )
            # Fixed windows keep their exact scope keys.
            assert (
                fcc.resolve_response_scope_key(
                    "hist", hours=720, full_range=False, top_n=10, market=market_top, now=now
                )
                == "resp:hist:h720:t10"
            )
            assert (
                fcc.resolve_response_scope_key(
                    "hist", hours=4320, full_range=False, top_n=50, market=market_top, now=now
                )
                == "resp:hist:h4320:t50"
            )

            # Seed a recent pinned market too for PREWARM_EXTRA_RESPONSE_SPECS.
            await _seed_market(
                db,
                market_id=90069,
                outcome_count=8,
                created_at=now - timedelta(days=2),
                with_snapshots=False,
            )
            cands = await fcc.select_futures_chart_cache_candidates(db, now=now, limit=50)
            for expected_scope in (
                "resp:hist:full:t10",
                "resp:hist:full:t50",
                "resp:hist:h4320:t50",
                "resp:hist:h720:t10",
                "resp:tl:h4320:t50",
                "resp:tl:full:t10",
                "resp:tl:full:t50",
            ):
                assert (90060, expected_scope) in cands
            for extra_scope in (
                "resp:hist:full:t10",
                "resp:hist:h4320:t50",
                "resp:tl:h4320:t50",
                "resp:tl:full:t10",
            ):
                assert (90069, extra_scope) in cands

            # Web dynamic All hits kept `resp:hist:full:t10` directly without falling back.
            full_payload = {
                "market_id": 90060,
                "market_name": market_top.name,
                "hours": 8760,
                "actual_hours": 3120,
                "built_at": now.isoformat(),
                "outcomes": [{"outcome_id": outcomes[0].id, "name": "Contender 1", "history": []}],
                "total_data_points": 312,
            }
            db.add(
                FuturesChartCache(
                    market_id=90060,
                    scope_key="resp:hist:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=now,
                    watermark_captured_at=now,
                    tail_from=None,
                    row_count=312,
                    rows_zlib=fcc.encode_cached_response_bytes(full_payload),
                    last_read_at=now,
                    dirty=False,
                )
            )
            await db.commit()

            resp = await futures_route.get_futures_history_cached(
                90060, outcome_id=None, hours=3144, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert resp.status_code == 200
            assert resp.headers.get("X-Feed-Cache") == "chart-store"
            assert json.loads(resp.body)["total_data_points"] == 312
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_fresh_true_respects_min_age_floor_and_midsize_serves_kept_answer_first(monkeypatch):
    """Fable Item 9 + mid-size kept-first: fresh=true skips rebuild under 5m & skips 3.5s inline work."""
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )
        monkeypatch.setattr(
            futures_route,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )

        async def _forbid_inline(*_a, **_kw):
            raise AssertionError("kept response must serve before inline 3.5s build")

        monkeypatch.setattr(futures_route, "get_futures_history", _forbid_inline)

        async with maker() as db:
            now = datetime.now(UTC)
            recent_built = now - timedelta(seconds=60)
            m_large, outs_large = await _seed_market(db, market_id=90061, outcome_count=14, with_snapshots=False)
            fp_large = fcc.compute_market_fingerprint(
                [o.id for o in outs_large], mutually_exclusive=True, source="kalshi"
            )
            m_mid, outs_mid = await _seed_market(db, market_id=90062, outcome_count=4, with_snapshots=False)
            fp_mid = fcc.compute_market_fingerprint(
                [o.id for o in outs_mid], mutually_exclusive=True, source="kalshi"
            )

            def _make_row(mid: int, skey: str, fp: str, built_at: datetime, pts: int):
                return FuturesChartCache(
                    market_id=mid,
                    scope_key=skey,
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=built_at,
                    watermark_captured_at=built_at,
                    tail_from=None,
                    row_count=pts,
                    rows_zlib=fcc.encode_cached_response_bytes(
                        {
                            "market_id": mid,
                            "market_name": f"M-{mid}",
                            "hours": 168,
                            "actual_hours": 168,
                            "built_at": built_at.isoformat(),
                            "outcomes": [],
                            "total_data_points": pts,
                        }
                    ),
                    last_read_at=built_at,
                    dirty=False,
                )

            large_row = _make_row(90061, "resp:hist:full:t10", fp_large, recent_built, 777)
            mid_168_row = _make_row(90062, "resp:hist:h168:t10", fp_mid, recent_built, 168)
            mid_720_row = _make_row(90062, "resp:hist:h720:t10", fp_mid, recent_built, 720)
            db.add_all([large_row, mid_168_row, mid_720_row])
            await db.commit()

            # Under 5-minute floor: fresh=True serves kept copy with ZERO enqueued rebuilds.
            r_under = await futures_route.get_futures_history_cached(
                90061, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range="full", fresh=True
            )
            assert r_under.status_code == 200
            assert r_under.headers.get("X-Feed-Cache") == "chart-store"
            assert enqueued == []

            # Mid-size market with kept answers at 168h and 720h: fresh=True serves kept copy immediately.
            r_mid_168 = await futures_route.get_futures_history_cached(
                90062, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range=None, fresh=True
            )
            r_mid_720 = await futures_route.get_futures_history_cached(
                90062, outcome_id=None, hours=720, top_n=10, champion=None, db=db, history_range=None, fresh=True
            )
            assert r_mid_168.status_code == 200
            assert json.loads(r_mid_168.body)["total_data_points"] == 168
            assert r_mid_720.status_code == 200
            assert json.loads(r_mid_720.body)["total_data_points"] == 720
            assert enqueued == []

            # Past 5-minute floor: fresh=True triggers one background rebuild.
            large_row.built_at = now - timedelta(seconds=fcc.RESPONSE_CACHE_FRESH_MIN_AGE_SECONDS + 15)
            await db.commit()
            r_over = await futures_route.get_futures_history_cached(
                90061, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range="full", fresh=True
            )
            assert r_over.status_code == 200
            assert enqueued == [(90061, "resp:hist:full:t10")]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_midsize_stale_kept_defers_to_inline_build_and_falls_back_on_timeout(monkeypatch):
    """Fable PR #14647 #1: non-large markets never serve stale kept copies ahead of inline builds."""
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        redis_locks: set[tuple[int, str]] = set()
        enqueued: list[tuple[int, str]] = []

        def _fake_enqueue(mid: int, skey: str) -> bool:
            pair = (int(mid), str(skey))
            if pair in redis_locks:
                return False
            redis_locks.add(pair)
            enqueued.append(pair)
            return True

        monkeypatch.setattr(fcc, "enqueue_futures_chart_cache_fill", _fake_enqueue)
        monkeypatch.setattr(futures_route, "enqueue_futures_chart_cache_fill", _fake_enqueue)

        inline_calls: list[int] = []
        should_timeout = False

        async def _inline_or_timeout(*, market_id, hours, **_kwargs):
            inline_calls.append(int(hours))
            if should_timeout:
                raise chart_budget.ChartBudgetExceeded("inline timed out")
            return {
                "market_id": market_id,
                "market_name": f"M-{market_id}",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [{"outcome_id": 900641, "name": "Contender 1", "history": []}],
                "total_data_points": 999,
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _inline_or_timeout)

        async with maker() as db:
            now = datetime.now(UTC)
            stale_built = now - timedelta(hours=72)
            _, outs_mid = await _seed_market(db, market_id=90064, outcome_count=4, with_snapshots=False)
            fp_mid = fcc.compute_market_fingerprint(
                [o.id for o in outs_mid], mutually_exclusive=True, source="kalshi"
            )
            _, outs_large = await _seed_market(db, market_id=90065, outcome_count=14, with_snapshots=False)
            fp_large = fcc.compute_market_fingerprint(
                [o.id for o in outs_large], mutually_exclusive=True, source="kalshi"
            )

            def _kept_row(mid: int, skey: str, fp: str, built_at: datetime, pts: int):
                return FuturesChartCache(
                    market_id=mid,
                    scope_key=skey,
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=built_at,
                    watermark_captured_at=built_at,
                    tail_from=None,
                    row_count=pts,
                    rows_zlib=fcc.encode_cached_response_bytes(
                        {
                            "market_id": mid,
                            "market_name": f"M-{mid}",
                            "hours": 168,
                            "actual_hours": 168,
                            "built_at": built_at.isoformat(),
                            "outcomes": [],
                            "total_data_points": pts,
                        }
                    ),
                    last_read_at=built_at,
                    dirty=False,
                )

            db.add_all(
                [
                    _kept_row(90064, "resp:hist:h168:t10", fp_mid, stale_built, 168),
                    _kept_row(90064, "resp:hist:h720:t10", fp_mid, stale_built, 720),
                    _kept_row(90065, "resp:hist:h720:t10", fp_large, stale_built, 555),
                ]
            )
            await db.commit()

            # 1) Non-large + 72h stale kept + inline answers: all 3 cases run inline build & queue 1 rebuild.
            for hrs, is_fresh, expected_scope in (
                (168, True, "resp:hist:h168:t10"),
                (720, True, "resp:hist:h720:t10"),
                (720, False, "resp:hist:h720:t10"),
            ):
                redis_locks.clear()
                enqueued.clear()
                inline_calls.clear()
                _futures_page_cache._reset_for_tests()
                resp = await futures_route.get_futures_history_cached(
                    90064, outcome_id=None, hours=hrs, top_n=10, champion=None, db=db, history_range=None, fresh=is_fresh
                )
                assert resp.status_code == 200
                assert inline_calls == [hrs]
                assert json.loads(resp.body)["total_data_points"] == 999
                assert enqueued == [(90064, expected_scope)]

            # 2) Non-large + 72h stale kept + inline times out: fallback serves stale kept & lock keeps 1 enqueue.
            should_timeout = True
            for hrs, is_fresh, expected_pts, expected_scope in (
                (168, True, 168, "resp:hist:h168:t10"),
                (720, False, 720, "resp:hist:h720:t10"),
            ):
                redis_locks.clear()
                enqueued.clear()
                inline_calls.clear()
                _futures_page_cache._reset_for_tests()
                resp = await futures_route.get_futures_history_cached(
                    90064, outcome_id=None, hours=hrs, top_n=10, champion=None, db=db, history_range=None, fresh=is_fresh
                )
                assert resp.status_code == 200
                assert inline_calls == [hrs]
                assert resp.headers.get("X-Feed-Cache") == "chart-store-stale"
                assert json.loads(resp.body)["total_data_points"] == expected_pts
                assert enqueued == [(90064, expected_scope)]

            # 3) Large market still serves 72h stale kept copy immediately without touching inline build.
            inline_calls.clear()
            redis_locks.clear()
            enqueued.clear()
            r_large = await futures_route.get_futures_history_cached(
                90065, outcome_id=None, hours=720, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert r_large.status_code == 200
            assert r_large.headers.get("X-Feed-Cache") == "chart-store-stale"
            assert json.loads(r_large.body)["total_data_points"] == 555
            assert inline_calls == []
            assert enqueued == [(90065, "resp:hist:h720:t10")]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_failed_scope_stops_reader_reenqueue_and_surfaced_loud_in_task_verdict(monkeypatch):
    """Fable Item 10 + PR #14647 #2/#3: failed scopes report preparing=False and surface top 5 in verdict."""
    from app.utils.task_verdict import PARTIAL, verdict_for

    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )
        monkeypatch.setattr(
            futures_route,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )

        async def _short_or_timeout(*, market_id, hours, **_kwargs):
            if market_id == 90066 and hours == 720:
                raise chart_budget.ChartBudgetExceeded("inline timed out")
            return {
                "market_id": market_id,
                "market_name": f"M-{market_id}",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [{"outcome_id": 900631, "name": "Contender 1", "history": []}],
                "total_data_points": 10,
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _short_or_timeout)

        async with maker() as db:
            now = datetime.now(UTC)
            _, outs = await _seed_market(db, market_id=90063, outcome_count=14, with_snapshots=False)
            fp = fcc.compute_market_fingerprint(
                [o.id for o in outs], mutually_exclusive=True, source="kalshi"
            )
            _, outs_mid = await _seed_market(db, market_id=90066, outcome_count=4, with_snapshots=False)
            fp_mid = fcc.compute_market_fingerprint(
                [o.id for o in outs_mid], mutually_exclusive=True, source="kalshi"
            )
            long_err = "RuntimeError: " + ("x" * 120)
            failed_rows = [
                FuturesChartCache(
                    market_id=90063,
                    scope_key="resp:hist:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="failed",
                    fill_fail_streak=fcc.MAX_FAIL_STREAK,
                    last_fill_error=long_err,
                    rows_zlib=b"",
                    last_read_at=now,
                    dirty=False,
                ),
                FuturesChartCache(
                    market_id=90066,
                    scope_key="resp:hist:h720:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp_mid,
                    fill_status="failed",
                    fill_fail_streak=fcc.MAX_FAIL_STREAK,
                    last_fill_error="RuntimeError: exceeded 3 tries",
                    rows_zlib=b"",
                    last_read_at=now,
                    dirty=False,
                ),
            ]
            # Seed 4 more failed scopes (6 total) to verify top-5 sample ordering and truncation.
            for idx, mid_extra in enumerate((90067, 90068, 90069, 90070)):
                await _seed_market(db, market_id=mid_extra, outcome_count=2, with_snapshots=False)
                failed_rows.append(
                    FuturesChartCache(
                        market_id=mid_extra,
                        scope_key=f"resp:tl:full:t{10 + idx}",
                        schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                        market_fingerprint="fp-extra",
                        fill_status="failed",
                        fill_fail_streak=fcc.MAX_FAIL_STREAK,
                        last_fill_error=f"TimeoutError: slice {idx} timed out",
                        rows_zlib=b"",
                        last_read_at=now,
                        dirty=False,
                    )
                )
            db.add_all(failed_rows)
            await db.commit()

            # Reader miss on failed scope must NOT enqueue another build and must report preparing=False.
            resp = await futures_route.get_futures_history_cached(
                90063, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range="full", fresh=False
            )
            assert resp.status_code == 200
            assert resp.headers.get("X-Feed-Cache") == "shorter-fallback"
            assert "Retry-After" not in resp.headers
            body = json.loads(resp.body)
            assert body["preparing"] is False
            assert body["served_hours"] == 168
            assert "retry_after_seconds" not in body
            assert enqueued == []

            # Mid-size budget fallback on failed scope also reports preparing=False and skips re-enqueue.
            resp_mid = await futures_route.get_futures_history_cached(
                90066, outcome_id=None, hours=720, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert resp_mid.status_code == 200
            assert resp_mid.headers.get("X-Feed-Cache") == "shorter-fallback"
            assert "Retry-After" not in resp_mid.headers
            body_mid = json.loads(resp_mid.body)
            assert body_mid["preparing"] is False
            assert body_mid["served_hours"] == 168
            assert "retry_after_seconds" not in body_mid
            assert enqueued == []

            # Standing failed scopes must surface top 5 samples + non-green verdict.
            summary = await fcc.maintain_futures_chart_cache_async(db, now=now, max_fills=0)
            assert summary["standing_failed_scopes"] == 6
            assert summary["terminal"] == "partial"
            samples = summary["standing_failed_samples"]
            assert len(samples) == 5
            assert [s["market_id"] for s in samples] == [90063, 90066, 90067, 90068, 90069]
            assert samples[0]["scope_key"] == "resp:hist:full:t10"
            assert len(samples[0]["last_error"]) == 80
            assert samples[0]["last_error"] == long_err[:80]
            verdict = verdict_for("maintain_futures_chart_cache", summary)
            assert verdict.authoritative is True
            assert verdict.verdict == PARTIAL

            # Once marked dirty, reader re-enqueues once and reports preparing=True again.
            failed_rows[0].dirty = True
            await db.commit()
            resp2 = await futures_route.get_futures_history_cached(
                90063, outcome_id=None, hours=168, top_n=10, champion=None, db=db, history_range="full", fresh=False
            )
            assert resp2.status_code == 200
            assert json.loads(resp2.body)["preparing"] is True
            assert enqueued == [(90063, "resp:hist:full:t10")]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_budget_fallback_names_same_full_scope_for_bare_derived_window(monkeypatch):
    """Fable PR #14647 #4: bare derived All window resolves same scope on both paths."""
    engine, maker = await _sqlite_session_factory()
    try:
        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(
            fcc,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )
        monkeypatch.setattr(
            futures_route,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )

        async def _timeout_long(*, market_id, hours, **_kwargs):
            if hours == 2200:
                raise chart_budget.ChartBudgetExceeded("inline timed out")
            return {
                "market_id": market_id,
                "market_name": f"M-{market_id}",
                "hours": hours,
                "actual_hours": hours,
                "outcomes": [{"outcome_id": 900711, "name": "Contender 1", "history": []}],
                "total_data_points": 50,
            }

        monkeypatch.setattr(futures_route, "get_futures_history", _timeout_long)

        async with maker() as db:
            now = datetime.now(UTC)
            m, outs = await _seed_market(db, market_id=90071, outcome_count=4, with_snapshots=False)
            m.created_at = now - timedelta(days=90)
            await db.commit()

            fp = fcc.compute_market_fingerprint(
                [o.id for o in outs], mutually_exclusive=True, source="kalshi"
            )
            stale_built = now - timedelta(hours=4)
            # Stored under `resp:hist:full:t10`; non-large market + stale means off-path defers to inline,
            # inline times out at 2200h without `range=full`, and fallback MUST resolve the same `resp:hist:full:t10`.
            db.add(
                FuturesChartCache(
                    market_id=90071,
                    scope_key="resp:hist:full:t10",
                    schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint=fp,
                    fill_status="ready",
                    built_at=stale_built,
                    watermark_captured_at=stale_built,
                    tail_from=None,
                    row_count=77,
                    rows_zlib=fcc.encode_cached_response_bytes(
                        {
                            "market_id": 90071,
                            "market_name": m.name,
                            "hours": 2200,
                            "actual_hours": 2160,
                            "built_at": stale_built.isoformat(),
                            "outcomes": [],
                            "total_data_points": 77,
                        }
                    ),
                    last_read_at=stale_built,
                    dirty=False,
                )
            )
            await db.commit()

            resp = await futures_route.get_futures_history_cached(
                90071, outcome_id=None, hours=2200, top_n=10, champion=None, db=db, history_range=None, fresh=False
            )
            assert resp.status_code == 200
            assert resp.headers.get("X-Feed-Cache") == "chart-store-stale"
            assert json.loads(resp.body)["total_data_points"] == 77
            assert enqueued == [(90071, "resp:hist:full:t10"), (90071, "resp:hist:full:t10")]
    finally:
        engine.dispose()
