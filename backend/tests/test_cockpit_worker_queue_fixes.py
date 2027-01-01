"""Regression tests for /admin Cockpit worker/queue fixes.

Covers:
1. Background beat expiry (sibling of #10983's apply_heavy_beat_expires) so
   superseded duplicate ticks do not pile up indefinitely on `background`.
2. `_autopilot_tile` reporting failure/incomplete/start evidence instead of
   "never fired" when a beat IS firing on schedule without succeeding.
3. `kalshi_cliff.run_cliff_drain` circuit-breaking pass 2 & pass 3 when pass 1
   halts on a batch or consecutive venue error (e.g. 429 / outage), and skipping
   pass 3 when pass 2 halts on the same.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from celery.schedules import crontab

from app.routes.admin_cockpit import _AUTOPILOT_BEATS, _autopilot_tile
from app.tasks import (
    BACKGROUND_BEAT_EXPIRES_FLOOR_S,
    _BACKGROUND_BEAT_EXPIRES_EXEMPT,
    _crontab_period_seconds,
    apply_background_beat_expires,
    celery_app,
)
from app.tasks import kalshi_cliff as drain


def _iso_hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _cal_beat() -> dict:
    return next(b for b in _AUTOPILOT_BEATS if b["label"] == "calibration_prices")


class TestBackgroundBeatExpires:
    def test_every_non_exempt_background_beat_carries_expires(self):
        missing = []
        for name, entry in celery_app.conf.beat_schedule.items():
            if name in _BACKGROUND_BEAT_EXPIRES_EXEMPT:
                continue
            opts = entry.get("options") or {}
            q = (
                opts.get("queue")
                or (celery_app.conf.task_routes.get(entry["task"]) or {}).get("queue")
                or "background"
            )
            if q == "background" and "expires" not in opts:
                missing.append(name)
        assert missing == [], f"background beats missing expires: {missing}"

    def test_high_frequency_and_drain_background_beats_are_bounded(self):
        sched = celery_app.conf.beat_schedule
        assert sched["sync-tennis-from-espn"]["options"]["expires"] == BACKGROUND_BEAT_EXPIRES_FLOOR_S
        assert sched["kalshi-cliff-drain"]["options"]["expires"] == 3600
        assert sched["clob-resolve-drain"]["options"]["expires"] == 6 * 3600
        assert sched["backfill-polymarket-winners"]["options"]["expires"] == 6 * 3600
        assert sched["assemble-containers-hourly"]["options"]["expires"] == 3600

    def test_exempt_beats_stay_without_expires(self):
        sched = celery_app.conf.beat_schedule
        assert "expires" not in sched["refresh-onboarding-team-membership"]["options"]
        for name in (
            "daily-digest",
            "morning-digest-daily",
            "export-engagement-nightly",
            "digest-external-feature-requests-weekly",
        ):
            if name in sched:
                assert "expires" not in (sched[name].get("options") or {})

    def test_apply_helper_respects_explicit_and_non_background_entries(self):
        schedule = {
            "explicit": {
                "task": "t.a",
                "schedule": crontab(minute=0),
                "options": {"queue": "background", "expires": 120},
            },
            "default_q": {
                "task": "t.b",
                "schedule": crontab(minute="*/5"),
            },
            "realtime": {
                "task": "t.c",
                "schedule": 30.0,
                "options": {"queue": "realtime"},
            },
            "exempt": {
                "task": "t.d",
                "schedule": crontab(minute=0, hour=11),
                "options": {"queue": "background"},
            },
        }
        orig_exempt = _BACKGROUND_BEAT_EXPIRES_EXEMPT
        assert "refresh-onboarding-team-membership" in orig_exempt
        apply_background_beat_expires(schedule, task_routes={"t.b": {"queue": "background"}})
        assert schedule["explicit"]["options"]["expires"] == 120
        assert schedule["default_q"]["options"]["expires"] == BACKGROUND_BEAT_EXPIRES_FLOOR_S
        assert "expires" not in schedule["realtime"]["options"]
        assert schedule["exempt"]["options"]["expires"] == 86400

    def test_expires_matches_period_or_floor_for_derived_entries(self):
        sched = celery_app.conf.beat_schedule
        for name in ("backfill-winners", "sync-polymarket-resolved-status", "run-freshness-watchdog"):
            entry = sched[name]
            period = _crontab_period_seconds(entry["schedule"])
            assert entry["options"]["expires"] == max(period, BACKGROUND_BEAT_EXPIRES_FLOOR_S)


class TestAutopilotTileFailingSignature:
    def test_failing_without_recent_success_never_claims_never_fired(self):
        tile = _autopilot_tile(
            _cal_beat(),
            {
                "last_success_at": None,
                "successes_24h": 0,
                "failures_24h": 4,
                "consecutive_failures": "207",
                "last_failure_at": _iso_hours_ago(2),
            },
        )
        assert tile["status"] == "red"
        assert tile["value"] == "failing ×207"
        assert "never fired" not in tile["value"]
        assert "no good run in the last day" in tile["detail"]
        assert "4 failed in the last day" in tile["detail"]
        assert "has failed 207 times in a row" in tile["detail"]

    def test_incomplete_only_reports_incomplete_not_never_fired(self):
        tile = _autopilot_tile(
            _cal_beat(),
            {
                "successes_24h": 0,
                "incompletes_24h": 4,
                "last_incomplete_at": _iso_hours_ago(1.5),
            },
        )
        assert tile["status"] == "red"
        assert tile["value"].startswith("incomplete (")
        assert "4 stopped early in the last day" in tile["detail"]

    def test_started_without_terminal_reports_started_not_never_fired(self):
        tile = _autopilot_tile(
            _cal_beat(),
            {
                "successes_24h": 0,
                "starts_24h": 3,
                "last_started_at": _iso_hours_ago(1),
            },
        )
        assert tile["status"] == "red"
        assert tile["value"].startswith("started (")

    def test_stale_success_with_failures_surfaces_failure_count(self):
        tile = _autopilot_tile(
            _cal_beat(),
            {
                "last_success_at": _iso_hours_ago(12),
                "successes_24h": 1,
                "failures_24h": 3,
                "consecutive_failures": "3",
            },
        )
        assert tile["status"] == "red"
        assert "3 failed in the last day" in tile["detail"]
        assert "has failed 3 times in a row" in tile["detail"]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)

    def scalar(self):
        return 0


class _FakeSession:
    def __init__(self, at_risk_rows, main_rows):
        self.at_risk_rows = at_risk_rows
        self.main_rows = main_rows
        self.main_queries = 0
        self.older_queries = 0

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "/* at_risk_pass */" in sql:
            return _FakeResult(self.at_risk_rows)
        if "/* older_pass */" in sql:
            self.older_queries += 1
            return _FakeResult([])
        if "FROM futures_outcomes fo" in sql and "/* at_risk_pass_count */" not in sql:
            self.main_queries += 1
            return _FakeResult(self.main_rows)
        return _FakeResult([])

    async def commit(self):
        return None

    async def rollback(self):
        return None


class _Ctx:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_args):
        return False


class TestKalshiCliffVenueCircuitBreaker:
    @pytest.mark.asyncio
    async def test_pass1_batch_error_skips_pass2_and_pass3(self, monkeypatch):
        now = datetime.now(timezone.utc)
        at_risk_rows = [
            SimpleNamespace(outcome_id=101, ticker="KX-1", resolution_date=now - timedelta(days=10)),
            SimpleNamespace(outcome_id=102, ticker="KX-2", resolution_date=now - timedelta(days=10)),
        ]
        main_rows = [
            SimpleNamespace(outcome_id=201, ticker="KX-3", resolution_date=now - timedelta(days=5)),
        ]
        session = _FakeSession(at_risk_rows, main_rows)
        state = drain._default_state()
        older_called = False

        class _RateLimitedService:
            async def get_historical_cutoff(self):
                return {"market_settled_ts": (now - timedelta(days=86)).isoformat()}

            async def get_market_candlesticks_batch(self, *_a, **_kw):
                raise RuntimeError("429 Too Many Requests")

            async def close(self):
                return None

        async def _fake_older(**_kw):
            nonlocal older_called
            older_called = True
            return {"outcomes_seen": 0, "stopped": None}

        monkeypatch.setattr("app.services.kalshi_api.KalshiAPIService", _RateLimitedService)
        monkeypatch.setattr(drain, "get_task_session", lambda **_kw: _Ctx(session))
        monkeypatch.setattr(drain, "load_state", lambda: state)
        monkeypatch.setattr(drain, "save_state", lambda _s: True)
        monkeypatch.setattr(drain, "_run_older_pass", _fake_older)
        monkeypatch.setattr(drain, "_count_at_risk", lambda *a, **kw: _async_val({"ahead": 2, "expiring_soon": 0, "historical_only": 0}))
        monkeypatch.setattr(drain, "_count_remaining", lambda *a, **kw: _async_val({"count": 3, "capped": False}))

        result = await drain.run_cliff_drain(limit=10)
        assert result["terminal"] == "partial"
        assert result["run"]["fetch_errors"] == 1
        assert result["run"]["outcomes_seen"] == 0
        assert session.main_queries == 0
        assert older_called is False
        assert result["older"]["stopped"] == "venue_halted"
        assert result["older"]["halted_pass"] == "at_risk_batch"
        assert any("VENUE HALTED" in note for note in result["notes"])

    @pytest.mark.asyncio
    async def test_pass2_consecutive_errors_skip_pass3(self, monkeypatch):
        now = datetime.now(timezone.utc)
        main_rows = [
            SimpleNamespace(outcome_id=201 + i, ticker=f"KX-M{i}", resolution_date=now - timedelta(days=5))
            for i in range(5)
        ]
        session = _FakeSession([], main_rows)
        state = drain._default_state()
        older_called = False

        class _FailingLiveService:
            async def get_historical_cutoff(self):
                return {"market_settled_ts": (now - timedelta(days=86)).isoformat()}

            async def get_market_candlesticks(self, *_a, **_kw):
                raise RuntimeError("503 Service Unavailable")

            async def close(self):
                return None

        async def _fake_older(**_kw):
            nonlocal older_called
            older_called = True
            return {"outcomes_seen": 0, "stopped": None}

        monkeypatch.setattr("app.services.kalshi_api.KalshiAPIService", _FailingLiveService)
        monkeypatch.setattr(drain, "get_task_session", lambda **_kw: _Ctx(session))
        monkeypatch.setattr(drain, "load_state", lambda: state)
        monkeypatch.setattr(drain, "save_state", lambda _s: True)
        monkeypatch.setattr(drain, "_run_older_pass", _fake_older)
        monkeypatch.setattr(drain, "LIVE_PACING_S", 0.0)
        monkeypatch.setattr(drain, "_count_at_risk", lambda *a, **kw: _async_val({"ahead": 0, "expiring_soon": 0, "historical_only": 0}))
        monkeypatch.setattr(drain, "_count_remaining", lambda *a, **kw: _async_val({"count": 5, "capped": False}))

        result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert result["terminal"] == "partial"
        assert result["run"]["fetch_errors"] == drain.CONSECUTIVE_FETCH_ERROR_STOP
        assert result["run"]["outcomes_seen"] == drain.CONSECUTIVE_FETCH_ERROR_STOP
        assert older_called is False
        assert result["older"]["stopped"] == "venue_halted"
        assert result["older"]["halted_pass"] == "main_consecutive"


async def _async_val(value):
    return value
