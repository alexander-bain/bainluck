"""Guard tests for #14540 Call 121 (off-request-path large/long-range chart responses)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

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
