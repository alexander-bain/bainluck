"""Tests for public cached read-only GET /api/evals/live-summary.

Uses invented historical 2024 timestamps (wall-clock safe under #12252).
Verifies:
1. All 12 site watchers map cleanly with live terminal timestamps, failure/incomplete
   timestamps advance ``run_at`` past older successes, error/no_data stay ``None``
   for failure counts (distinct from ``0``), and zero secrets/URLs leak.
2. Latency explicitly labels retained samples across HTTP methods and fails closed
   on 24h/7d (``window_not_retained``), keeping ``speed: None``.
3. Source coverage returns live DB game & open-market counts by status/venue while
   keeping ``coverage: None`` (not NBA pre-tip-off PRA audit).
4. Card quality reads Daily ``GuessCardRating`` + ``GuessDailyEdition`` across the
   exact 14-day Pacific edition window (ignoring Discover ``label_triage`` and
   Rodeo ``srv-`` rows), computing writer vs scheduled ``thumbs_up_pct``.
5. Per-section fail-closed behavior (unavailable never fabricates zeros) under Redis/DB errors.
6. Cache preserves remaining Redis TTL across workers, returns ``Cache-Control: no-store``
   when all sections are unavailable, and never caches an all-unavailable payload.
7. Actual serialized HTTP JSON matches the `#17039` frontend reader contract key-for-key.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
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
from app.models.models import (
    Event,
    FuturesMarket,
    GuessCardRating,
    GuessDailyEdition,
    RankingGrade,
)
from app.routes import evals as evals_route
from app.services import evals_live_summary as svc
from app.services import get_db
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE

NOW = datetime(2024, 1, 20, 12, 0, 0, tzinfo=timezone.utc)  # 2024-01-20 04:00 PT
EXPECTED_12_WATCHER_IDS = {
    "data-quality-watchdog",
    "matching-reconciliation",
    "anchor-schedule-sentinel-daily",
    "flow-sentinel-daily",
    "grid-sentinel-daily",
    "grid-register-sentinel-daily",
    "tournament-register-sentinel-daily",
    "horizon-sentinel-daily",
    "settled-concept-sentinel-daily",
    "typeahead-index-sentinel",
    "board-sentinel-daily",
    "schedule-sentinel-daily",
}


class _AsyncScalarResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class _AsyncResultWrapper:
    def __init__(self, result):
        self._r = result

    def all(self):
        return self._r.all()

    def scalars(self):
        return _AsyncScalarResult(self._r.scalars().all())


class _AsyncAdapter:
    def __init__(self, session: Session):
        self._s = session

    async def execute(self, stmt, params=None):
        return _AsyncResultWrapper(self._s.execute(stmt, params or {}))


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
    GuessCardRating.__table__.create(eng)
    GuessDailyEdition.__table__.create(eng)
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
    # Daily editions across the exact 14-day PT window: 2024-01-07 .. 2024-01-20.
    s.add_all(
        [
            GuessDailyEdition(
                day_pt=date(2024, 1, 19),
                edition_code="WRITER",
                frozen_at=NOW - timedelta(days=1),
                pack_json={"status": "frozen", "cards": []},
                source_snapshot=[{"_writer_meta": True, "draft_used": True, "fallback_used": False}],
            ),
            GuessDailyEdition(
                day_pt=date(2024, 1, 7),
                edition_code="SCHED1",
                frozen_at=NOW - timedelta(days=13),
                pack_json={"status": "frozen", "cards": []},
                source_snapshot=[],
            ),
        ]
    )
    # Player card votes: writer = 2 up / 1 down (66.7%), scheduled = 1 up / 0 down (100.0%).
    s.add_all(
        [
            GuessCardRating(
                day_pt=date(2024, 1, 19),
                card_id="card-a",
                card_up=2,
                card_down=1,
                updated_at=NOW - timedelta(hours=2),
            ),
            GuessCardRating(
                day_pt=date(2024, 1, 7),
                card_id="card-b",
                card_up=1,
                card_down=0,
                updated_at=NOW - timedelta(days=13),
            ),
            # Rodeo row must be excluded from Daily card quality.
            GuessCardRating(
                day_pt=date(2024, 1, 19),
                card_id="srv-rodeo-1",
                card_up=5,
                card_down=5,
                updated_at=NOW - timedelta(hours=1),
            ),
            # Outside exact 14-day PT window (15th UTC/PT day back) -> must be excluded.
            GuessCardRating(
                day_pt=date(2024, 1, 6),
                card_id="card-old",
                card_up=10,
                card_down=0,
                updated_at=NOW - timedelta(days=14),
            ),
        ]
    )
    # Unrelated Discover label_triage row -> must be completely ignored.
    s.add(
        RankingGrade(
            id=100,
            slate_id="d1",
            surface=SURFACE_LABEL_TRIAGE,
            grader="secret-user@example.com",
            expert=True,
            position=1,
            item_key="k1",
            grade="great",
            graded_at=NOW - timedelta(days=1),
        )
    )
    s.commit()


def test_watchers_failure_advances_run_at_and_preserves_unknown_vs_zero():
    t_success = (NOW - timedelta(hours=3)).isoformat()
    t_fail_1 = (NOW - timedelta(hours=2)).isoformat()
    t_fail_2 = (NOW - timedelta(hours=1)).isoformat()
    t_incomplete = (NOW - timedelta(minutes=30)).isoformat()
    metrics = {
        "data_quality_watchdog": {
            "status": "ok",
            "health": "healthy",
            "last_success_at": (NOW - timedelta(minutes=15)).isoformat(),
            "last_failure_at": "https://secret.internal/leak",
            "consecutive_failures": 0,
            "failures_24h": 0,
        },
        # Failure after older success must advance run_at to t_fail_2, never t_success.
        "flow_sentinel": {
            "status": "ok",
            "health": "degraded",
            "last_success_at": t_success,
            "last_failure_at": t_fail_2,
            "consecutive_failures": 2,
            "failures_24h": 2,
        },
        # Critical watcher maps to red_stopped and stopped count.
        "horizon_sentinel": {
            "status": "ok",
            "health": "critical",
            "last_success_at": t_success,
            "last_failure_at": t_fail_1,
            "consecutive_failures": 5,
            "failures_24h": 5,
        },
        # Incomplete-only no_data watcher keeps None failure counts (never 0).
        "board_sentinel": {
            "status": "no_data",
            "health": "no_data",
            "last_incomplete_at": t_incomplete,
        },
        # Error return keeps unavailable health and None failure counts (never 0).
        "schedule_sentinel": {
            "status": "error",
            "error": "redis timeout",
        },
    }
    rc = _FakeRedis(
        sentinels={"bainluck:grid_sentinel:last": json.dumps({"generated_at": (NOW - timedelta(hours=4)).isoformat()})}
    )
    section = svc.build_watchers_section(
        now=NOW,
        get_task_metrics_fn=lambda name: metrics.get(name, {"status": "no_data", "health": "no_data"}),
        redis_client=rc,
        use_default_redis=False,
    )
    assert section["total"] == 12
    assert section["status"] == "partial"
    assert section["working"] == 1
    assert section["overdue"] == 1
    assert section["stopped"] == 1
    assert section["unknown"] == 9
    assert section["working"] + section["overdue"] + section["stopped"] + section["unknown"] == 12

    by_id = {e["id"]: e for e in section["entries"]}
    assert by_id["data-quality-watchdog"]["last_failure_at"] is None
    assert "secret.internal" not in json.dumps(section)
    assert by_id["flow-sentinel-daily"]["run_at"] == t_fail_2
    assert by_id["flow-sentinel-daily"]["execution_health"] == "overdue"
    assert by_id["flow-sentinel-daily"]["issue_verdict"] is None
    assert by_id["flow-sentinel-daily"]["has_issue_evidence"] is False
    assert by_id["horizon-sentinel-daily"]["run_at"] == t_fail_1
    assert by_id["horizon-sentinel-daily"]["execution_health"] == "stopped"
    assert by_id["board-sentinel-daily"]["run_at"] == t_incomplete
    assert by_id["board-sentinel-daily"]["last_success_at"] is None
    assert by_id["board-sentinel-daily"]["consecutive_failures"] is None
    assert by_id["board-sentinel-daily"]["failures_24h"] is None
    assert by_id["schedule-sentinel-daily"]["health"] == "unavailable"
    assert by_id["schedule-sentinel-daily"]["consecutive_failures"] is None
    assert by_id["schedule-sentinel-daily"]["failures_24h"] is None
    assert by_id["grid-sentinel-daily"]["sentinel_last_run_at"] == (NOW - timedelta(hours=4)).isoformat()

    # Never fabricate closed_fixed / red_reporting / red_stopped without issue/closure/receipt evidence.
    assert section["execution_health"] == {
        "working": 1,
        "overdue": 1,
        "stopped": 1,
        "unknown": 9,
    }
    assert section["items"] == []
    for entry in section["entries"]:
        assert entry["issue_verdict"] is None
        assert entry["has_issue_evidence"] is False


def test_watchers_recovered_after_historical_failure_counts_as_working():
    """Checker case: fail at 1:55 AM, recover at 3:55 AM (now 4:00 AM, cadence+grace 3h)."""
    t_fail_old = (NOW - timedelta(minutes=125)).isoformat()
    t_ok_fresh = (NOW - timedelta(minutes=5)).isoformat()
    t_ok_stale = (NOW - timedelta(minutes=181)).isoformat()
    t_fail_new = (NOW - timedelta(minutes=2)).isoformat()

    def _healthy_all(_name):
        return {
            "status": "ok",
            "health": "healthy",
            "last_success_at": t_ok_fresh,
            "consecutive_failures": 0,
            "failures_24h": 0,
        }

    # 1. Recovered watchdog: 1 historical failure in 24h, newer success, healthy -> 12 working.
    def _recovered(name):
        if name == "data_quality_watchdog":
            return {
                "status": "ok",
                "health": "healthy",
                "last_failure_at": t_fail_old,
                "last_success_at": t_ok_fresh,
                "consecutive_failures": 0,
                "failures_24h": 1,
            }
        return _healthy_all(name)

    sec_rec = svc.build_watchers_section(
        now=NOW, get_task_metrics_fn=_recovered, use_default_redis=False
    )
    assert (sec_rec["reporting"], sec_rec["working"], sec_rec["overdue"]) == (12, 12, 0)
    rec_dqw = {e["id"]: e for e in sec_rec["entries"]}["data-quality-watchdog"]
    assert rec_dqw["execution_health"] == "working"
    assert rec_dqw["failures_24h"] == 1
    assert rec_dqw["consecutive_failures"] == 0
    assert rec_dqw["run_at"] == t_ok_fresh

    # 2. Control: omit earlier failure -> still 12 working.
    sec_clean = svc.build_watchers_section(
        now=NOW, get_task_metrics_fn=_healthy_all, use_default_redis=False
    )
    assert (sec_clean["reporting"], sec_clean["working"], sec_clean["overdue"]) == (12, 12, 0)

    # 3. Control: 181-minute-old success on 3h cadence+grace -> overdue.
    def _stale_ok(name):
        if name == "data_quality_watchdog":
            return {
                "status": "ok",
                "health": "healthy",
                "last_success_at": t_ok_stale,
                "consecutive_failures": 0,
                "failures_24h": 0,
            }
        return _healthy_all(name)

    sec_stale = svc.build_watchers_section(
        now=NOW, get_task_metrics_fn=_stale_ok, use_default_redis=False
    )
    assert (sec_stale["reporting"], sec_stale["working"], sec_stale["overdue"]) == (12, 11, 1)

    # 4. Control: failure newer than success even if consecutive_failures == 0 -> overdue.
    def _newer_fail(name):
        if name == "data_quality_watchdog":
            return {
                "status": "ok",
                "health": "healthy",
                "last_success_at": t_ok_fresh,
                "last_failure_at": t_fail_new,
                "consecutive_failures": 0,
                "failures_24h": 1,
            }
        return _healthy_all(name)

    sec_new_fail = svc.build_watchers_section(
        now=NOW, get_task_metrics_fn=_newer_fail, use_default_redis=False
    )
    assert (sec_new_fail["reporting"], sec_new_fail["working"], sec_new_fail["overdue"]) == (12, 11, 1)


def test_latency_labels_retained_samples_across_methods():
    ts = NOW.timestamp()
    # 25 samples so both p50 and p95 are meaningful; 5 strictly over 2000ms => 20.0%.
    members = [f"{ts - i}:{100.0 + i * 10}:miss" for i in range(20)] + [
        f"{ts - i}:{2500.0 + i * 100}:miss" for i in range(5)
    ]
    rc = _FakeRedis(endpoints=["/api/feed"], samples={"latency:/api/feed": members})
    section = svc.build_latency_section(redis_client=rc, use_default_redis=False, now_epoch=ts)
    assert section["status"] == "partial"
    assert section["scope"] == "retained_samples_across_methods"
    assert "across HTTP methods" in section["sampling_note"]
    r1 = section["rolling_1h"]
    assert r1["status"] == "ok"
    assert r1["scope"] == "retained_samples_across_methods"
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
async def test_card_quality_uses_exact_14_pt_days_and_ignores_label_triage():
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
            get_task_metrics_fn=lambda _name: {"status": "no_data", "health": "no_data"},
            redis_client=rc,
            use_default_redis=False,
        )
        # 2024-01-20 12:00 UTC is 2024-01-20 04:00 PT -> exact 14 PT days: 2024-01-07..2024-01-20.
        ratings = payload["daily_card_ratings"]
        assert ratings["status"] == "ok"
        assert ratings["window_days"] == 14
        assert ratings["start_day_pt"] == "2024-01-07"
        assert ratings["end_day_pt"] == "2024-01-20"
        assert ratings["total"] == 4  # 3 writer + 1 scheduled; excludes srv- and 2024-01-06
        assert ratings["writer"] == {"thumbs_up_pct": 66.7, "thumbs_up": 2, "ratings": 3}
        assert ratings["scheduled"] == {"thumbs_up_pct": 100.0, "thumbs_up": 1, "ratings": 1}
        assert ratings["nights_with_ratings"] == 2
        assert payload["card_quality"] == {
            "as_of": (NOW - timedelta(hours=2)).isoformat(),
            "window_days": 14,
            "start_day_pt": "2024-01-07",
            "end_day_pt": "2024-01-20",
            "writer": {"thumbs_up_pct": 66.7, "thumbs_up": 2, "ratings": 3},
            "scheduled": {"thumbs_up_pct": 100.0, "thumbs_up": 1, "ratings": 1},
        }
        assert payload["source_coverage"] == {
            "status": "ok",
            "games": {"total": 3, "by_status": {"final": 1, "live": 1, "scheduled": 1}},
            "open_markets": {"total": 3, "by_venue": {"kalshi": 2, "polymarket": 1}},
            "reason": None,
        }
        # Honest fail-closed reader keys when population/retention does not match #17039 cards.
        assert payload["watchers"] is None
        assert payload["speed"] is None
        assert payload["coverage"] is None
        assert "secret-user@example.com" not in json.dumps(payload)
    finally:
        s.close()


@pytest.mark.asyncio
async def test_card_quality_returns_none_independently_for_empty_groups():
    """Checker case: 15 consecutive editions (writer-only, scheduled-only, alternating)."""
    for mode in ("writer_only", "scheduled_only", "alternating"):
        s = _make_sqlite_session()
        try:
            for offset in range(15):
                day = date(2024, 1, 20) - timedelta(days=offset)
                is_writer = (
                    True
                    if mode == "writer_only"
                    else False
                    if mode == "scheduled_only"
                    else (offset % 2 == 0)
                )
                s.add(
                    GuessDailyEdition(
                        day_pt=day,
                        edition_code=f"ED{offset:02d}{mode[0].upper()}",
                        frozen_at=NOW - timedelta(days=offset),
                        pack_json={"status": "frozen", "cards": []},
                        source_snapshot=(
                            [{"_writer_meta": True, "draft_used": True, "fallback_used": False}]
                            if is_writer
                            else []
                        ),
                    )
                )
                s.add(
                    GuessCardRating(
                        day_pt=day,
                        card_id=f"c-{offset}",
                        card_up=2,
                        card_down=1,
                        updated_at=NOW - timedelta(days=offset),
                    )
                )
            s.commit()

            payload = await svc.build_evals_live_summary(
                _AsyncAdapter(s),
                now=NOW,
                get_task_metrics_fn=lambda _name: {"status": "no_data", "health": "no_data"},
                use_default_redis=False,
            )
            cq = payload["card_quality"]
            assert cq is not None
            assert cq["start_day_pt"] == "2024-01-07"
            assert cq["end_day_pt"] == "2024-01-20"
            if mode == "writer_only":
                assert cq["writer"] == {"thumbs_up_pct": 66.7, "thumbs_up": 28, "ratings": 42}
                assert cq["scheduled"] is None
            elif mode == "scheduled_only":
                assert cq["writer"] is None
                assert cq["scheduled"] == {"thumbs_up_pct": 66.7, "thumbs_up": 28, "ratings": 42}
            else:
                assert cq["writer"] == {"thumbs_up_pct": 66.7, "thumbs_up": 14, "ratings": 21}
                assert cq["scheduled"] == {"thumbs_up_pct": 66.7, "thumbs_up": 14, "ratings": 21}
        finally:
            s.close()


@pytest.mark.asyncio
async def test_card_quality_returns_none_when_only_triage_rows_exist():
    s = _make_sqlite_session()
    try:
        s.add(
            RankingGrade(
                id=200,
                slate_id="d1",
                surface=SURFACE_LABEL_TRIAGE,
                grader="grader@example.com",
                expert=True,
                position=1,
                item_key="k1",
                grade="great",
                graded_at=NOW - timedelta(days=1),
            )
        )
        s.commit()
        payload = await svc.build_evals_live_summary(
            _AsyncAdapter(s),
            now=NOW,
            get_task_metrics_fn=lambda _name: {"status": "no_data", "health": "no_data"},
            use_default_redis=False,
        )
        assert payload["daily_card_ratings"]["status"] == "no_data"
        assert payload["daily_card_ratings"]["total"] == 0
        assert payload["card_quality"] is None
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
    assert payload["watchers"] is None
    assert payload["speed"] is None
    assert payload["coverage"] is None
    assert payload["card_quality"] is None
    assert payload["watchers_detail"]["status"] == "unavailable"
    assert payload["latency"]["status"] == "unavailable"
    assert payload["latency"]["rolling_1h"]["p50_ms"] is None
    assert payload["source_coverage"]["status"] == "unavailable"
    assert payload["source_coverage"]["games"] is None
    assert payload["source_coverage"]["open_markets"] is None
    assert payload["daily_card_ratings"]["status"] == "unavailable"
    assert payload["daily_card_ratings"]["total"] is None


def test_route_preserves_redis_ttl_and_no_store_when_unavailable(monkeypatch):
    evals_route._clear_evals_live_summary_cache()
    s = _make_sqlite_session()
    try:
        _seed_db(s)
        clock = {"t": 1000.0}
        monkeypatch.setattr(evals_route.time, "monotonic", lambda: clock["t"])

        cached_payload = {
            "as_of": NOW.isoformat(),
            "watchers": None,
            "speed": None,
            "coverage": None,
            "card_quality": None,
            "watchers_detail": {"status": "unavailable"},
            "latency": {"status": "unavailable"},
            "source_coverage": {"status": "ok", "games": {"total": 3}},
            "daily_card_ratings": {"status": "ok", "total": 4},
        }

        class _AgingAsyncRedis:
            async def get(self, _key):
                return json.dumps(cached_payload)

            async def ttl(self, _key):
                # 1s remaining out of 300s (second worker reading at t=299s).
                return 1

            async def set(self, *_args, **_kwargs):
                return True

        calls = {"n": 0}
        real_build = svc.build_evals_live_summary

        async def _counting_build(db, **kw):
            calls["n"] += 1
            return await real_build(
                db,
                now=NOW,
                get_task_metrics_fn=lambda _name: {"status": "no_data", "health": "no_data"},
                use_default_redis=False,
                **kw,
            )

        monkeypatch.setattr(svc, "build_evals_live_summary", _counting_build)
        monkeypatch.setattr(
            evals_route._rc,
            "get_shared_async_redis",
            AsyncMock(return_value=_AgingAsyncRedis()),
        )
        app.dependency_overrides[get_db] = lambda: _AsyncAdapter(s)

        client = TestClient(app)
        # Worker 2 reads Redis at t=1000.0 with ttl=1s remaining.
        r1 = client.get("/api/evals/live-summary")
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "public, max-age=60"
        assert calls["n"] == 0

        # Still inside remaining 1s window -> served from local cache.
        clock["t"] = 1000.5
        r2 = client.get("/api/evals/live-summary")
        assert r2.status_code == 200
        assert calls["n"] == 0

        # Past remaining 1s window (t=1001.5) -> must NOT keep a fresh 300s local cache!
        clock["t"] = 1001.5
        monkeypatch.setattr(
            evals_route._rc, "get_shared_async_redis", AsyncMock(return_value=None)
        )
        r3 = client.get("/api/evals/live-summary")
        assert r3.status_code == 200
        assert calls["n"] == 1

        # All-unavailable response must emit Cache-Control: no-store and never be cached.
        evals_route._clear_evals_live_summary_cache()
        unavail_calls = {"n": 0}

        async def _all_unavailable(_db, **_kw):
            unavail_calls["n"] += 1
            return {
                "as_of": NOW.isoformat(),
                "watchers": None,
                "speed": None,
                "coverage": None,
                "card_quality": None,
                "watchers_detail": {"status": "unavailable"},
                "latency": {"status": "unavailable"},
                "source_coverage": {"status": "unavailable"},
                "daily_card_ratings": {"status": "unavailable"},
            }

        monkeypatch.setattr(svc, "build_evals_live_summary", _all_unavailable)
        u1 = client.get("/api/evals/live-summary")
        assert u1.status_code == 200
        assert u1.headers["cache-control"] == "no-store"
        u2 = client.get("/api/evals/live-summary")
        assert u2.status_code == 200
        assert u2.headers["cache-control"] == "no-store"
        assert unavail_calls["n"] == 2
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_live_summary_cache()
        s.close()


def test_http_json_matches_17039_reader_contract(monkeypatch):
    """Prove the serialized JSON satisfies #17039's fetchEvalsLiveSummary/TopScreen contract."""
    evals_route._clear_evals_live_summary_cache()
    s = _make_sqlite_session()
    try:
        _seed_db(s)
        t_ok = (NOW - timedelta(minutes=10)).isoformat()
        t_fail = (NOW - timedelta(minutes=5)).isoformat()
        metrics = {
            "data_quality_watchdog": {
                "status": "ok",
                "health": "healthy",
                "last_success_at": t_ok,
                "consecutive_failures": 0,
                "failures_24h": 0,
            },
            "flow_sentinel": {
                "status": "ok",
                "health": "degraded",
                "last_success_at": (NOW - timedelta(hours=3)).isoformat(),
                "last_failure_at": t_fail,
                "consecutive_failures": 1,
                "failures_24h": 1,
            },
        }
        real_build = svc.build_evals_live_summary

        async def _patched_build(db, **kw):
            return await real_build(
                db,
                now=NOW,
                get_task_metrics_fn=lambda name: metrics.get(name, {"status": "no_data", "health": "no_data"}),
                use_default_redis=False,
                **kw,
            )

        monkeypatch.setattr(svc, "build_evals_live_summary", _patched_build)
        monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", AsyncMock(return_value=None))
        app.dependency_overrides[get_db] = lambda: _AsyncAdapter(s)

        client = TestClient(app)
        resp = client.get("/api/evals/live-summary")
        assert resp.status_code == 200
        body = resp.json()

        # Required by fetchEvalsLiveSummary / useEvalsLiveSummary:
        assert isinstance(body["as_of"], str) and len(body["as_of"]) > 0
        datetime.fromisoformat(body["as_of"].replace("Z", "+00:00"))

        # TopScreen watchers selectors: live execution-health counts, NO fabricated issue verdicts.
        w = body["watchers"]
        assert isinstance(w, dict)
        for key in ("total", "working", "overdue", "stopped", "unknown"):
            assert isinstance(w[key], int) and not isinstance(w[key], bool)
        assert w["total"] == 12
        assert w["working"] + w["overdue"] + w["stopped"] + w["unknown"] == 12
        assert w["execution_health"] == {
            "working": w["working"],
            "overdue": w["overdue"],
            "stopped": w["stopped"],
            "unknown": w["unknown"],
        }
        assert w["items"] == []

        # TopScreen card_quality selectors:
        cq = body["card_quality"]
        assert isinstance(cq, dict)
        assert isinstance(cq["as_of"], str)
        for bucket in ("writer", "scheduled"):
            assert isinstance(cq[bucket]["thumbs_up_pct"], (int, float))
            assert isinstance(cq[bucket]["thumbs_up"], int)
            assert isinstance(cq[bucket]["ratings"], int)
        assert cq["writer"] == {"thumbs_up_pct": 66.7, "thumbs_up": 2, "ratings": 3}
        assert cq["scheduled"] == {"thumbs_up_pct": 100.0, "thumbs_up": 1, "ratings": 1}

        # Honest fail-closed keys so TopScreen never mislabels static speed/coverage as live:
        assert body["speed"] is None
        assert body["coverage"] is None
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_live_summary_cache()
        s.close()
