"""Regression tests for /api/futures/{id}/history latency & cache warmup (#14074)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as _SASession

from app.models.models import Base, FuturesChartCache, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.routes import futures as futures_route
from app.services import futures_chart_cache as fcc
from app.utils import futures_chart_budget as chart_budget
from app.utils import futures_page_cache as fpc
from app.utils.folded_futures_snapshots import FoldedSnapshotPoint
from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028

UTC = timezone.utc
NOW = datetime(2025, 1, 15, 12, 0, tzinfo=UTC)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # noqa: ANN001
    return "JSON"


class _AsyncSqliteShim:
    def __init__(self, sync_session: _SASession):
        self._sync = sync_session

    def get_bind(self):
        return self._sync.get_bind()

    def add(self, obj):
        self._sync.add(obj)

    def add_all(self, objs):
        self._sync.add_all(objs)

    async def execute(self, stmt, params=None):
        return self._sync.execute(stmt, params or {})

    async def scalar(self, stmt, params=None):
        return self._sync.scalar(stmt, params or {})

    async def scalars(self, stmt, params=None):
        return self._sync.scalars(stmt, params or {})

    async def commit(self):
        self._sync.commit()

    async def rollback(self):
        self._sync.rollback()

    async def flush(self):
        self._sync.flush()

    def begin_nested(self):
        class _Nested:
            def __init__(self, s):
                self._s = s

            async def __aenter__(self):
                return self._s.begin_nested()

            async def __aexit__(self, exc_type, *_args):
                if exc_type is not None:
                    self._s.rollback()

        return _Nested(self._sync)


def test_prewarm_specs_include_default_h168():
    assert ("hist", 168, False, 10) in fcc.PREWARM_RESPONSE_SPECS
    assert ("hist", 168, False, 10) in fcc.PREWARM_EXTRA_RESPONSE_SPECS


@pytest.mark.asyncio
async def test_read_cached_market_rows_h168_reuses_h4320_prefix(monkeypatch):
    engine = create_engine("sqlite://")
    tables = [
        Base.metadata.tables[n]
        for n in ("futures_markets", "futures_outcomes", "futures_odds_snapshots", "futures_chart_cache")
    ]
    Base.metadata.create_all(engine, tables=tables)
    sync_db = _SASession(engine)
    db = _AsyncSqliteShim(sync_db)
    class _FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.replace(tzinfo=None) if tz is None else NOW.astimezone(tz)

    monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
    monkeypatch.setattr(fcc, "record_chart_cache_read", lambda *_a, **_kw: None)
    monkeypatch.setattr(fcc, "datetime", _FrozenDT)
    monkeypatch.setattr(fcc, "enqueue_futures_chart_cache_fill", lambda *_a, **_kw: False)

    try:
        mkt = FuturesMarket(id=501, external_id="EXT-501", name="Market 501", status="open", source="odds_api", mutually_exclusive=True)
        out = FuturesOutcome(id=5011, market_id=501, external_id="EXT-5011", name="Team A", current_probability=0.4)
        sync_db.add_all([mkt, out])
        tail_from = fcc.bin_start_utc(NOW - timedelta(hours=1), 3600)
        in_window_ts = NOW - timedelta(hours=24)
        older_ts = NOW - timedelta(hours=400)
        tail_ts = NOW - timedelta(minutes=10)
        sync_db.add(FuturesOddsSnapshot(id=1, outcome_id=5011, bookmaker="dk", probability=0.42, captured_at=tail_ts))

        fp = fcc.compute_market_fingerprint([5011], mutually_exclusive=True, source="odds_api")
        prefix_blob = fcc.encode_cached_rows_payload(
            [
                FoldedSnapshotPoint(id=2, outcome_id=5011, bookmaker="dk", probability=0.30, captured_at=older_ts),
                FoldedSnapshotPoint(id=3, outcome_id=5011, bookmaker="dk", probability=0.39, captured_at=in_window_ts),
            ]
        )
        sync_db.add(
            FuturesChartCache(
                market_id=501,
                scope_key="market:h4320",
                schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
                market_fingerprint=fp,
                window_cutoff=NOW - timedelta(hours=4320),
                fill_status="ready",
                fill_cursor_at=tail_from,
                watermark_captured_at=NOW,
                tail_from=tail_from,
                row_count=2,
                rows_zlib=prefix_blob,
                built_at=NOW,
                last_read_at=NOW,
                dirty=False,
            )
        )
        sync_db.commit()

        res = await fcc.read_cached_market_rows(
            db,  # type: ignore[arg-type]
            market=mkt,
            all_outcome_ids=[5011],
            cutoff=NOW - timedelta(hours=168),
            hours=168,
            full_range=False,
            enqueue_on_miss=True,
        )
        assert res.hit is True
        ts_set = {fcc.ensure_utc(r.captured_at) for r in res.rows}
        assert in_window_ts in ts_set
        assert tail_ts in ts_set
        assert older_ts not in ts_set
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_maintain_chart_cache_bounds_jobs_inside_beat_budget(monkeypatch):
    monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
    monkeypatch.setattr(fcc, "_should_run_daily_prune", lambda *_a, **_kw: False)
    monkeypatch.setattr(fcc, "flush_recorded_chart_cache_reads", AsyncMock(return_value=0))
    monkeypatch.setattr(fcc, "_should_run_daily_fold_check", lambda *_a, **_kw: False)
    monkeypatch.setattr(fcc, "_scopes_marked_out_of_step", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        fcc,
        "select_futures_chart_cache_candidates",
        AsyncMock(return_value=[(101, "resp:hist:full:t10"), (102, "resp:hist:h168:t10")]),
    )

    clock = {"now": 1000.0}
    monkeypatch.setattr(fcc.time, "monotonic", lambda: clock["now"])
    seen_caps: list[float | None] = []

    async def _fake_fill(_db, mid, _skey, *, max_elapsed_seconds=None, **_kw):
        seen_caps.append(max_elapsed_seconds)
        # First job consumes almost all budget, so loop stops cleanly before starting second.
        clock["now"] += 15.0
        return {
            "terminal": "partial",
            "status": "partial",
            "slices_completed": 1,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 1.0,
        }

    monkeypatch.setattr(fcc, "fill_futures_chart_cache_scope_async", _fake_fill)
    fake_db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(first=lambda: (0, 0)),
                SimpleNamespace(scalar_one=lambda: 0),
            ]
        )
    )
    summary = await fcc.maintain_futures_chart_cache_async(
        fake_db,  # type: ignore[arg-type]
        now=NOW,
        soft_deadline_seconds=20.0,
    )
    assert len(seen_caps) == 1
    assert seen_caps[0] == pytest.approx(18.0)
    assert summary["terminal"] == "partial"
    assert summary["fills_started"] == 1


@pytest.mark.asyncio
async def test_fill_scope_exits_partial_when_max_elapsed_seconds_reached(monkeypatch):
    engine = create_engine("sqlite://")
    tables = [
        Base.metadata.tables[n]
        for n in ("futures_markets", "futures_outcomes", "futures_odds_snapshots", "futures_chart_cache")
    ]
    Base.metadata.create_all(engine, tables=tables)
    sync_db = _SASession(engine)
    db = _AsyncSqliteShim(sync_db)
    monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
    try:
        sync_db.add(
            FuturesMarket(
                id=601,
                external_id="EXT-601",
                name="Huge",
                status="open",
                source="kalshi",
                mutually_exclusive=True,
                created_at=NOW - timedelta(days=5),
            )
        )
        sync_db.add(FuturesOutcome(id=6011, market_id=601, external_id="EXT-6011", name="Yes", current_probability=0.5))
        sync_db.add(
            FuturesOddsSnapshot(
                id=60101,
                outcome_id=6011,
                bookmaker="kalshi",
                probability=0.5,
                captured_at=NOW - timedelta(days=3),
            )
        )
        sync_db.commit()

        clock = {"now": 10.0}

        def _advancing_monotonic():
            clock["now"] += 5.0
            return clock["now"]

        monkeypatch.setattr(fcc.time, "monotonic", _advancing_monotonic)
        res = await fcc.fill_futures_chart_cache_scope_async(
            db,  # type: ignore[arg-type]
            601,
            "market:h4320",
            now=NOW,
            max_elapsed_seconds=1.0,
        )
        assert res["terminal"] == "partial"
        assert res["reason"] == "beat_budget_exhausted"
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.anyio
async def test_registered_history_uses_off_path_cache_and_shares_one_budget(monkeypatch):
    fpc._reset_for_tests()
    pair = PRESIDENTIAL_RACE_2028
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: pair)

    # 1. Pre-built chart response hit short-circuits both sides.
    body_bytes = json.dumps({"market_id": 112897, "outcomes": [], "total_data_points": 42}).encode()
    monkeypatch.setattr(
        futures_route,
        "_serve_or_prepare_off_path_chart_response",
        AsyncMock(
            return_value=futures_route.Response(
                content=body_bytes,
                media_type="application/json",
                headers={"X-Feed-Cache": "chart-store"},
            )
        ),
    )
    resp = await futures_route.get_futures_history_cached(
        112897,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "chart-store"
    assert json.loads(resp.body)["total_data_points"] == 42

    # 2. On inline miss, _registered_history_response shares one deadline and fallback handles 504.
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "_serve_or_prepare_off_path_chart_response", AsyncMock(return_value=None))
    observed_bypass: list[bool] = []

    async def _timeout_reg(*_args, **_kwargs):
        observed_bypass.append(chart_budget.BYPASS_OFF_PATH_CHART_GATE.get())
        raise HTTPException(status_code=504, detail="Chart history timed out")

    fallback_mock = AsyncMock(
        return_value=futures_route.Response(
            content=json.dumps({"preparing": True, "served_hours": 24}).encode(),
            media_type="application/json",
            headers={"X-Feed-Cache": "shorter-fallback"},
        )
    )
    monkeypatch.setattr(futures_route, "_registered_history_response", _timeout_reg)
    monkeypatch.setattr(futures_route, "_handle_chart_budget_fallback", fallback_mock)

    fallback_resp = await futures_route.get_futures_history_cached(
        112897,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    assert fallback_resp.headers["X-Feed-Cache"] == "shorter-fallback"
    assert fallback_mock.await_count == 1
    assert fallback_mock.await_args.kwargs["market_id"] == 112897
    assert fallback_mock.await_args.kwargs["cacheable_resp"] is True


@pytest.mark.anyio
async def test_long_range_history_passes_refresh_build_while_168_stays_unrelaxed(monkeypatch):
    captured: list[dict] = []

    async def _fake_serve(**kwargs):
        captured.append(kwargs)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)
    monkeypatch.setattr(futures_route, "_serve_or_prepare_off_path_chart_response", AsyncMock(return_value=None))
    monkeypatch.setattr(futures_route._futures_page_cache, "serve_cached_or_build", _fake_serve)

    await futures_route.get_futures_history_cached(
        40533, outcome_id=None, hours=168, top_n=10, champion=None, db=AsyncMock(), history_range=None, fresh=False
    )
    assert captured[-1]["allow_stale"] is False
    assert captured[-1]["refresh_build"] is None

    await futures_route.get_futures_history_cached(
        40533, outcome_id=None, hours=720, top_n=10, champion=None, db=AsyncMock(), history_range=None, fresh=False
    )
    assert captured[-1]["allow_stale"] is True
    assert captured[-1]["refresh_build"] is not None


@pytest.mark.asyncio
async def test_registered_history_response_shares_single_deadline_across_both_sides(monkeypatch):
    from app.utils.futures_verified_title import Composition

    pair = PRESIDENTIAL_RACE_2028
    cand_id = pair.outcomes[0][0]
    verdict = Composition(
        question_identity={"kind": "title", "key": "test-race"},
        overlay={cand_id: SimpleNamespace(probability=0.5, contributing_sources=["polymarket", "kalshi"])},
        contributing_sources=["polymarket", "kalshi"],
        registered_outcomes=({"id": cand_id, "name": "Candidate A"},),
        canonical_card_fields={"status": "open"},
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                unique=lambda: SimpleNamespace(scalar_one_or_none=lambda: object())
            )
        )
    )
    monkeypatch.setattr(futures_route, "_resolve_verified_title", AsyncMock(return_value=verdict))

    seen: list[tuple[int, float | None, bool]] = []

    async def _fake_get_hist(**kwargs):
        seen.append(
            (
                int(kwargs["market_id"]),
                chart_budget.CURRENT_CHART_DEADLINE.get(),
                chart_budget.BYPASS_OFF_PATH_CHART_GATE.get(),
            )
        )
        oid = next(iter(kwargs["selected_outcome_ids"]))
        return {
            "outcomes": [{"outcome_id": oid, "history": [{"timestamp": NOW.isoformat(), "probability": 0.5}]}],
            "actual_hours": 168,
        }

    monkeypatch.setattr(futures_route, "get_futures_history", _fake_get_hist)
    res = await futures_route._registered_history_response(db, pair, None, 168, 10, None)  # type: ignore[arg-type]
    assert len(seen) == 2
    assert seen[0][1] is not None and seen[0][1] == seen[1][1]
    assert seen[0][2] is True and seen[1][2] is True
    assert chart_budget.BYPASS_OFF_PATH_CHART_GATE.get() is False
    assert res["market_id"] == 112897


@pytest.mark.anyio
async def test_registered_pair_and_source_use_separate_resp_scopes(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: PRESIDENTIAL_RACE_2028)

    seen_scopes: list[tuple[int, str]] = []

    async def _fake_read_resp(_db, *, market_id, scope_key, **_kw):
        seen_scopes.append((int(market_id), str(scope_key)))
        body = json.dumps(
            {
                "market_id": int(market_id),
                "representation": "merged" if scope_key.startswith("resp:reghist:") else "source",
                "outcomes": [],
            }
        ).encode()
        return fcc.CachedResponseReadResult(hit=True, reason="hit", stale=False, body_bytes=body)

    monkeypatch.setattr(futures_route, "read_cached_chart_response", _fake_read_resp)
    monkeypatch.setattr(
        futures_route,
        "_is_large_chart_off_path_candidate",
        AsyncMock(return_value=(True, SimpleNamespace(id=112897, created_at=NOW), "fp")),
    )

    resp_default = await futures_route.get_futures_history_cached(
        112897,
        outcome_id=None,
        hours=4320,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range="full",
        fresh=False,
    )
    resp_source = await futures_route.get_futures_history_cached(
        112897,
        outcome_id=None,
        hours=4320,
        top_n=10,
        champion=None,
        representation="source",
        db=AsyncMock(),
        history_range="full",
        fresh=False,
    )
    assert seen_scopes[0] == (112897, "resp:reghist:full:t10")
    assert seen_scopes[1] == (112897, "resp:hist:full:t10")
    assert json.loads(resp_default.body)["representation"] == "merged"
    assert json.loads(resp_source.body)["representation"] == "source"

    parsed_reg = fcc.parse_scope_key("resp:reghist:full:t10")
    assert parsed_reg.scope_type == "response"
    assert parsed_reg.route_kind == "reghist"
    assert parsed_reg.full_range is True


@pytest.mark.anyio
async def test_non_fresh_h168_serves_prewarmed_resp_scope_without_inline_build(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)

    seen_calls: list[tuple[int, str, bool]] = []

    async def _fake_read_resp(_db, *, market_id, scope_key, enqueue_if_stale=False, **_kw):
        seen_calls.append((int(market_id), str(scope_key), bool(enqueue_if_stale)))
        return fcc.CachedResponseReadResult(
            hit=True,
            reason="hit",
            stale=False,
            built_at=datetime.now(UTC) - timedelta(seconds=15),
            body_bytes=json.dumps({"market_id": int(market_id), "actual_hours": 168, "outcomes": []}).encode(),
        )

    monkeypatch.setattr(futures_route, "read_cached_chart_response", _fake_read_resp)
    monkeypatch.setattr(
        futures_route,
        "get_futures_history",
        AsyncMock(side_effect=AssertionError("non-fresh prewarmed h168 should not build inline")),
    )

    resp = await futures_route.get_futures_history_cached(
        40533,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "chart-store"
    assert seen_calls == [(40533, "resp:hist:h168:t10", False)]


@pytest.mark.anyio
async def test_h168_built_ahead_five_minutes_old_is_not_served_and_live_build_carries_newest_reading(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)

    newest_point = {"t": "2025-01-15T12:00:00Z", "p": 0.67}
    monkeypatch.setattr(
        futures_route,
        "read_cached_chart_response",
        AsyncMock(
            return_value=fcc.CachedResponseReadResult(
                hit=True,
                reason="hit",
                stale=False,
                built_at=datetime.now(UTC) - timedelta(minutes=5),
                body_bytes=json.dumps(
                    {
                        "market_id": 40534,
                        "actual_hours": 168,
                        "outcomes": [{"id": 1, "history": [{"t": "2025-01-15T11:55:00Z", "p": 0.51}]}],
                    }
                ).encode(),
            )
        ),
    )
    monkeypatch.setattr(
        futures_route,
        "get_futures_history",
        AsyncMock(
            return_value={
                "market_id": 40534,
                "actual_hours": 168,
                "outcomes": [{"id": 1, "history": [newest_point]}],
            }
        ),
    )

    resp = await futures_route.get_futures_history_cached(
        40534,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "miss"
    body = json.loads(resp.body)
    assert body["outcomes"][0]["history"][-1] == newest_point


@pytest.mark.anyio
async def test_h168_fresh_true_five_minute_old_built_ahead_runs_live_build_with_newest_reading(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)

    newest_point = {"t": "2025-01-15T12:00:00Z", "p": 0.72}
    monkeypatch.setattr(
        futures_route,
        "read_cached_chart_response",
        AsyncMock(
            return_value=fcc.CachedResponseReadResult(
                hit=True,
                reason="hit",
                stale=False,
                built_at=datetime.now(UTC) - timedelta(minutes=5),
                body_bytes=json.dumps(
                    {
                        "market_id": 40536,
                        "actual_hours": 168,
                        "outcomes": [{"id": 1, "history": [{"t": "2025-01-15T11:55:00Z", "p": 0.48}]}],
                    }
                ).encode(),
            )
        ),
    )
    monkeypatch.setattr(
        futures_route,
        "get_futures_history",
        AsyncMock(
            return_value={
                "market_id": 40536,
                "actual_hours": 168,
                "outcomes": [{"id": 1, "history": [newest_point]}],
            }
        ),
    )

    resp = await futures_route.get_futures_history_cached(
        40536,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=True,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "bypass"
    body = json.loads(resp.body)
    assert body["outcomes"][0]["history"][-1] == newest_point


@pytest.mark.anyio
async def test_h168_timeout_falls_back_to_built_ahead_copy_instead_of_504(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: None)

    monkeypatch.setattr(
        futures_route,
        "read_cached_chart_response",
        AsyncMock(
            return_value=fcc.CachedResponseReadResult(
                hit=True,
                reason="hit",
                stale=False,
                built_at=datetime.now(UTC) - timedelta(minutes=5),
                body_bytes=json.dumps(
                    {
                        "market_id": 40535,
                        "actual_hours": 168,
                        "outcomes": [{"id": 1, "history": [{"t": "2025-01-15T11:55:00Z", "p": 0.51}]}],
                    }
                ).encode(),
            )
        ),
    )
    monkeypatch.setattr(
        futures_route,
        "get_futures_history",
        AsyncMock(side_effect=HTTPException(status_code=504, detail="Chart history timed out")),
    )

    resp = await futures_route.get_futures_history_cached(
        40535,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "chart-store"
    body = json.loads(resp.body)
    assert body["outcomes"][0]["history"][-1]["p"] == 0.51


@pytest.mark.anyio
async def test_registered_pair_h168_disables_stale_l1_while_full_range_keeps_stale(monkeypatch):
    fpc._reset_for_tests()
    monkeypatch.setattr(futures_route, "get_registered_futures_pair", lambda _mid: PRESIDENTIAL_RACE_2028)
    monkeypatch.setattr(
        futures_route,
        "_serve_or_prepare_off_path_chart_response",
        AsyncMock(return_value=None),
    )

    recorded_calls: list[dict[str, object]] = []

    async def _fake_serve_or_build(
        *,
        key,
        fresh,
        build,
        ttl_for,
        market_lock_key=None,
        allow_stale=True,
        refresh_build=None,
    ):
        recorded_calls.append(
            {
                "key": key,
                "fresh": fresh,
                "market_lock_key": market_lock_key,
                "allow_stale": allow_stale,
                "has_refresh_build": refresh_build is not None,
            }
        )
        return await build()

    monkeypatch.setattr(fpc, "serve_cached_or_build", _fake_serve_or_build)
    monkeypatch.setattr(
        futures_route,
        "_registered_history_response",
        AsyncMock(return_value={"market_id": PRESIDENTIAL_RACE_2028.canonical.market_id, "outcomes": []}),
    )

    canonical_id = int(PRESIDENTIAL_RACE_2028.canonical.market_id)
    await futures_route.get_futures_history_cached(
        canonical_id,
        outcome_id=None,
        hours=168,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range=None,
        fresh=False,
    )
    await futures_route.get_futures_history_cached(
        canonical_id,
        outcome_id=None,
        hours=4320,
        top_n=10,
        champion=None,
        db=AsyncMock(),
        history_range="full",
        fresh=False,
    )

    assert len(recorded_calls) == 2
    assert recorded_calls[0]["allow_stale"] is False
    assert recorded_calls[0]["has_refresh_build"] is False
    assert recorded_calls[0]["market_lock_key"] is None
    assert recorded_calls[1]["allow_stale"] is True
    assert recorded_calls[1]["has_refresh_build"] is True
    assert recorded_calls[1]["market_lock_key"] == ("history_market", canonical_id)


@pytest.mark.asyncio
async def test_history_snapshot_queries_avoid_join_and_sql_order_and_dedup_extend_enqueue(monkeypatch):
    """Class guard (#14074): snapshot reads target outcome_id.in_(...), sort in Python, and don't re-enqueue in extend tiers."""
    from unittest.mock import patch

    monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: True)
    t_base = NOW
    outcomes = [
        FuturesOutcome(
            id=8011,
            market_id=801,
            external_id="EXT-8011",
            name="Runner A",
            current_probability=0.55,
            last_updated=t_base,
        ),
        FuturesOutcome(
            id=8012,
            market_id=801,
            external_id="EXT-8012",
            name="Runner B",
            current_probability=0.45,
            last_updated=t_base,
        ),
    ]
    market = FuturesMarket(
        id=801,
        external_id="EXT-801",
        name="Direct Outcome Read Guard",
        status="open",
        source="draftkings",
        mutually_exclusive=True,
    )
    market.outcomes = outcomes

    # Return rows intentionally out of order so Python sort is exercised.
    initial_rows = [
        FuturesOddsSnapshot(id=2, outcome_id=8011, bookmaker="draftkings", probability=0.56, captured_at=t_base - timedelta(hours=2)),
        FuturesOddsSnapshot(id=1, outcome_id=8011, bookmaker="draftkings", probability=0.55, captured_at=t_base - timedelta(hours=6)),
    ]
    extended_rows = [
        FuturesOddsSnapshot(id=4, outcome_id=8011, bookmaker="draftkings", probability=0.56, captured_at=t_base - timedelta(hours=2)),
        FuturesOddsSnapshot(id=3, outcome_id=8011, bookmaker="draftkings", probability=0.50, captured_at=t_base - timedelta(hours=500)),
        FuturesOddsSnapshot(id=5, outcome_id=8012, bookmaker="draftkings", probability=0.44, captured_at=t_base - timedelta(hours=2)),
    ]

    compiled_snapshot_sqls: list[str] = []
    cache_enqueue_flags: list[bool] = []
    window_call = {"n": 0}

    async def _fake_cache_read(_db, **kwargs):
        cache_enqueue_flags.append(bool(kwargs.get("enqueue_on_miss", True)))
        return fcc.MarketRowsCacheReadResult(hit=False, reason="miss", rows=[])

    class _RecordingDb:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def begin_nested(self):
            class _N:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_a):
                    return False

            return _N()

        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            res = SimpleNamespace(scalar_one_or_none=lambda: market, scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])
            if "FROM futures_markets" in sql:
                return res
            if "FROM futures_odds_snapshots" in sql:
                compiled_snapshot_sqls.append(sql)
                window_call["n"] += 1
                rows = initial_rows if window_call["n"] == 1 else extended_rows
                return SimpleNamespace(
                    all=lambda r=rows: [
                        (
                            x.id,
                            x.outcome_id,
                            x.bookmaker,
                            float(x.probability) if x.probability is not None else None,
                            x.captured_at,
                            x.american_odds,
                            x.yes_bid,
                            x.yes_ask,
                            x.last_price,
                            x.valid_until,
                            getattr(x, "reading_count", 1) or 1,
                        )
                        for x in r
                    ],
                    scalars=lambda r=rows: SimpleNamespace(all=lambda: list(r)),
                )
            return res

    from app.utils.kalshi_archive_reader import ArchiveHistory

    with (
        patch.object(futures_route, "_read_cached_market_rows", side_effect=_fake_cache_read),
        patch.object(futures_route, "_fetch_straddling_folded_rows", AsyncMock(return_value=[])),
        patch.object(futures_route, "_trade_supported_market_prices", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "_load_generic_venue_history", AsyncMock(return_value=futures_route._GenericVenueHistory())),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(futures_route, "_game_container_leg_sides", AsyncMock(return_value={})),
    ):
        payload = await futures_route.get_futures_history(
            801, outcome_id=None, hours=168, top_n=10, champion=None, db=_RecordingDb()
        )

    assert len(compiled_snapshot_sqls) >= 2
    for sql in compiled_snapshot_sqls:
        assert "futures_outcomes" not in sql
        assert "ORDER BY" not in sql.upper()
        assert (
            "outcome_id = ANY(" in sql
            or "futures_odds_snapshots.outcome_id IN" in sql
        )
    assert cache_enqueue_flags[0] is True
    assert all(flag is False for flag in cache_enqueue_flags[1:])
    hist_a = next(o["history"] for o in payload["outcomes"] if o["outcome_id"] == 8011)
    assert [pt["timestamp"] for pt in hist_a] == sorted(pt["timestamp"] for pt in hist_a)


def test_drop_unsupported_snapshot_points_parity_and_quote_less_fast_path():
    """Class guard (#14074): quote-less rows short-circuit identically and memoization matches uncached predicate."""
    outcomes = [
        SimpleNamespace(id=1, resolution_source=None, is_winner=None),
        SimpleNamespace(id=2, resolution_source="api_settlement", is_winner=False),
    ]
    rows = [
        # Sportsbook quote-less rows (yes_bid=yes_ask=last_price=None) -> always kept
        SimpleNamespace(id=1, outcome_id=1, bookmaker="draftkings", probability=0.40, yes_bid=None, yes_ask=None, last_price=None, captured_at=NOW),
        # Repeat identical Kalshi refuted ask-only rows -> memoized drop
        SimpleNamespace(id=2, outcome_id=1, bookmaker="kalshi", probability=0.70, yes_bid=0.0, yes_ask=0.70, last_price=0.0, captured_at=NOW),
        SimpleNamespace(id=3, outcome_id=1, bookmaker="kalshi", probability=0.70, yes_bid=0.0, yes_ask=0.70, last_price=0.0, captured_at=NOW + timedelta(minutes=2)),
        # Supported Polymarket row -> kept
        SimpleNamespace(id=4, outcome_id=2, bookmaker="polymarket", probability=0.05, yes_bid=0.04, yes_ask=0.06, last_price=0.05, captured_at=NOW),
    ]
    kept = futures_route._drop_unsupported_snapshot_points(rows, outcomes, {1, 2})
    assert [r.id for r in kept] == [1, 4]
