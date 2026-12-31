"""Tests for public cached read-only GET /api/evals/live-summary.

Uses invented historical 2024 timestamps (wall-clock safe under #12252).
Verifies:
1. All 12 site watchers map cleanly with live terminal timestamps, zero secrets/URLs.
2. Latency summarizes real rolling 1h samples and fails closed on 24h/7d (window_not_retained).
3. Source coverage returns live DB game & open-market counts by status/venue.
4. Daily card ratings returns trailing 14-night aggregate counts only (zero user data).
5. Per-section fail-closed behavior (unavailable never fabricates zeros) under Redis/DB errors.
6. Caching avoids re-querying DB/Redis within TTL and never caches an all-unavailable payload.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


from app.main import app
from app.models.models import Event, FuturesMarket, RankingGrade
from app.routes import evals as evals_route
from app.services import evals_live_summary as svc
from app.services import get_db
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE

NOW = datetime(2024, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


class _AsyncAdapter:
    def __init__(self, session: Session):
        self._s = session

    async def execute(self, stmt, params=None):
        return self._s.execute(stmt, params or {})


class _FakeRedis:
    def __init__(self, *, endpoints=(), samples=None, sentinels=None, fail=False):
        self._endpoints = list(endpoints)
        self._samples = dict(samples or {})
        self._sentinels = dict(sentinels or {})
        self._fail = fail

    def smembers(self, _key):
        if self._fail:
            raise RuntimeError("redis down")
        return set(self._endpoints)

    def zrangebyscore(self, key, _min_s, _max_s):
        if self._fail:
            raise RuntimeError("redis down")
        return list(self._samples.get(key, ()))

    def get(self, key):
        if self._fail:
            raise RuntimeError("redis down")
        return self._sentinels.get(key)


def _make_sqlite_session() -> Session:
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Event.__table__.create(eng)
    FuturesMarket.__table__.create(eng)
    RankingGrade.__table__.create(eng)
    return Session(eng)


def _seed_db(s: Session) -> None:
    s.add_all(
        [
            Event(id=1, sport_id=1, home_team_name="Ashfern", away_team_name="Pinecrest", status="scheduled", commence_time=NOW + timedelta(hours=2)),
            Event(id=2, sport_id=1, home_team_name="Lakeside", away_team_name="Hillside", status="live", commence_time=NOW - timedelta(minutes=30)),
            Event(id=3, sport_id=1, home_team_name="Riverton", away_team_name="Harbor", status="final", commence_time=NOW - timedelta(hours=5)),
        ]
    )
    s.add_all(
        [
            FuturesMarket(id=10, source="kalshi", external_id="KX-1", name="M1", status="open"),
            FuturesMarket(id=11, source="kalshi", external_id="KX-2", name="M2", status="open"),
            FuturesMarket(id=12, source="polymarket", external_id="PM-1", name="M3", status="open"),
            FuturesMarket(id=13, source="kalshi", external_id="KX-3", name="M4", status="resolved"),
        ]
    )
    s.add_all(
        [
            RankingGrade(id=100, slate_id="d1", surface=SURFACE_LABEL_TRIAGE, grader="secret-user@example.com", expert=True, position=1, item_key="k1", grade="great", graded_at=NOW - timedelta(days=1)),
            RankingGrade(id=101, slate_id="d1", surface=SURFACE_LABEL_TRIAGE, grader="secret-user@example.com", expert=True, position=2, item_key="k2", grade="interesting", graded_at=NOW - timedelta(days=1)),
            RankingGrade(id=102, slate_id="d2", surface=SURFACE_LABEL_TRIAGE, grader="secret-user@example.com", expert=True, position=1, item_key="k3", grade="dull", graded_at=NOW - timedelta(days=5)),
            # Outside trailing 14-night window -> must be excluded.
            RankingGrade(id=103, slate_id="d-old", surface=SURFACE_LABEL_TRIAGE, grader="secret-user@example.com", expert=True, position=1, item_key="k4", grade="great", graded_at=NOW - timedelta(days=20)),
            # Different surface -> must be excluded.
            RankingGrade(id=104, slate_id="other", surface="other_surface", grader="secret-user@example.com", expert=True, position=1, item_key="k5", grade="great", graded_at=NOW - timedelta(days=1)),
        ]
    )
    s.commit()


def test_watchers_reports_all_12_and_strips_urls():
    metrics = {
        "data_quality_watchdog": {
            "health": "healthy",
            "last_success_at": (NOW - timedelta(minutes=15)).isoformat(),
            "last_failure_at": "https://secret.internal/leak",
            "consecutive_failures": 0,
            "failures_24h": 0,
        },
        "flow_sentinel": {
            "health": "degraded",
            "last_success_at": (NOW - timedelta(hours=3)).isoformat(),
            "consecutive_failures": 1,
            "failures_24h": 1,
        },
    }
    rc = _FakeRedis(
        sentinels={"bainluck:grid_sentinel:last": json.dumps({"generated_at": (NOW - timedelta(hours=4)).isoformat()})}
    )
    section = svc.build_watchers_section(
        get_task_metrics_fn=lambda name: metrics.get(name, {"health": "no_data"}),
        redis_client=rc,
        use_default_redis=False,
    )
    assert section["total"] == 12
    assert section["status"] == "partial"
    assert section["reporting"] == 3
    by_id = {e["id"]: e for e in section["entries"]}
    assert by_id["data-quality-watchdog"]["last_failure_at"] is None
    assert "secret.internal" not in json.dumps(section)
    assert by_id["grid-sentinel-daily"]["sentinel_last_run_at"] == (NOW - timedelta(hours=4)).isoformat()


def test_latency_summarizes_1h_and_fails_closed_for_24h_and_7d():
    ts = NOW.timestamp()
    # 25 samples so both p50 and p95 are meaningful; 5 strictly over 2000ms => 20.0%.
    members = [f"{ts - i}:{100.0 + i * 10}:miss" for i in range(20)] + [
        f"{ts - i}:{2500.0 + i * 100}:miss" for i in range(5)
    ]
    rc = _FakeRedis(endpoints=["/api/feed"], samples={"latency:/api/feed": members})
    section = svc.build_latency_section(redis_client=rc, use_default_redis=False, now_epoch=ts)
    assert section["status"] == "partial"
    r1 = section["rolling_1h"]
    assert r1["status"] == "ok"
    assert r1["samples"] == 25
    assert r1["over_2s_count"] == 5
    assert r1["share_over_2s_pct"] == 20.0
    assert r1["p50_ms"] is not None and r1["p95_ms"] is not None and r1["p95_ms"] > 2000.0
    assert section["trailing_24h"]["status"] == "unavailable"
    assert section["trailing_24h"]["reason"] == "window_not_retained"
    assert section["trailing_24h"]["p50_ms"] is None
    assert section["trailing_7d"]["status"] == "unavailable"
    assert section["trailing_7d"]["reason"] == "window_not_retained"


@pytest.mark.asyncio
async def test_build_evals_live_summary_end_to_end_zero_user_data():
    s = _make_sqlite_session()
    try:
        _seed_db(s)
        ts = NOW.timestamp()
        rc = _FakeRedis(
            endpoints=["/api/events"],
            samples={"latency:/api/events": [f"{ts - 5}:120.0:hit", f"{ts - 10}:3200.0:miss"]},
        )
        payload = await svc.build_evals_live_summary(
            _AsyncAdapter(s),
            now=NOW,
            get_task_metrics_fn=lambda _name: {"health": "no_data"},
            redis_client=rc,
            use_default_redis=False,
        )
        assert payload["source_coverage"] == {
            "status": "ok",
            "games": {"total": 3, "by_status": {"final": 1, "live": 1, "scheduled": 1}},
            "open_markets": {"total": 3, "by_venue": {"kalshi": 2, "polymarket": 1}},
            "reason": None,
        }
        ratings = payload["daily_card_ratings"]
        assert ratings["status"] == "ok"
        assert ratings["total"] == 3
        assert ratings["by_grade"] == {"dull": 1, "great": 1, "interesting": 1}
        assert ratings["nights_with_ratings"] == 2
        assert "secret-user@example.com" not in json.dumps(payload)
    finally:
        s.close()


@pytest.mark.asyncio
async def test_per_section_fail_closed_on_db_and_redis_failures():
    broken_db = AsyncMock()
    broken_db.execute.side_effect = RuntimeError("db offline")

    def _boom(_name):
        raise RuntimeError("redis offline")

    payload = await svc.build_evals_live_summary(
        broken_db,
        now=NOW,
        get_task_metrics_fn=_boom,
        redis_client=_FakeRedis(fail=True),
        use_default_redis=False,
    )
    assert payload["watchers"]["status"] == "unavailable"
    assert payload["latency"]["status"] == "unavailable"
    assert payload["latency"]["rolling_1h"]["p50_ms"] is None
    assert payload["source_coverage"]["status"] == "unavailable"
    assert payload["source_coverage"]["games"] is None
    assert payload["source_coverage"]["open_markets"] is None
    assert payload["daily_card_ratings"]["status"] == "unavailable"
    assert payload["daily_card_ratings"]["total"] is None


def test_route_public_cached_and_skips_caching_all_unavailable(monkeypatch):
    evals_route._clear_evals_live_summary_cache()
    s = _make_sqlite_session()
    try:
        _seed_db(s)
        calls = {"n": 0}
        real_build = svc.build_evals_live_summary

        async def _counting_build(db, **kw):
            calls["n"] += 1
            return await real_build(
                db,
                now=NOW,
                get_task_metrics_fn=lambda _name: {"health": "no_data"},
                use_default_redis=False,
                **kw,
            )

        monkeypatch.setattr(svc, "build_evals_live_summary", _counting_build)
        monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", AsyncMock(return_value=None))
        app.dependency_overrides[get_db] = lambda: _AsyncAdapter(s)

        client = TestClient(app)
        r1 = client.get("/api/evals/live-summary")
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "public, max-age=60"
        assert r1.json()["source_coverage"]["games"]["total"] == 3
        r2 = client.get("/api/evals/live-summary")
        assert r2.status_code == 200
        assert calls["n"] == 1  # served from in-process cache

        # Verify an all-unavailable payload is never cached.
        evals_route._clear_evals_live_summary_cache()
        unavail_calls = {"n": 0}

        async def _all_unavailable(_db, **_kw):
            unavail_calls["n"] += 1
            return {
                "watchers": {"status": "unavailable"},
                "latency": {"status": "unavailable"},
                "source_coverage": {"status": "unavailable"},
                "daily_card_ratings": {"status": "unavailable"},
            }

        monkeypatch.setattr(svc, "build_evals_live_summary", _all_unavailable)
        assert client.get("/api/evals/live-summary").status_code == 200
        assert client.get("/api/evals/live-summary").status_code == 200
        assert unavail_calls["n"] == 2
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_live_summary_cache()
        s.close()
