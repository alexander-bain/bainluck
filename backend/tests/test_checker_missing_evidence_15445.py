"""Guard tests for #15445 items 2 & 3: 90% publication coverage alarm and missing-evidence task verdicts."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.utils.publication_coverage as cov
from app.models.models import (
    GuessDailyEdition,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
)
from app.utils.guess_return_forecast import run_morning_return_forecast_grade
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, UNKNOWN, verdict_for

START = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)


class _FakeSyncAsyncSession:
    def __init__(self, sync_session):
        self._s = sync_session

    def add(self, obj):
        self._s.add(obj)

    async def get(self, model, key):
        return self._s.get(model, key)

    async def scalars(self, stmt):
        return self._s.scalars(stmt)

    async def execute(self, stmt):
        return self._s.execute(stmt)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()


def test_publication_coverage_alarm_on_missed_90pct_target_and_enforced_verdict():
    # Empty cohort remains UNKNOWN/ok (never false alarm on 0 events).
    empty = cov.coverage_summary({"events_with_line": 0}, 1000, None)
    assert empty["status"] == "ok"
    assert empty["coverage_alarm"] is False
    assert empty["growth_alarm"] is False
    assert empty["alarm_reasons"] == []
    assert verdict_for("probability_publication_coverage", empty).verdict == COMPLETE

    # Measured cohort >= 90% at both cutoffs -> ok / COMPLETE.
    healthy = cov.coverage_summary(
        {"events_with_line": 20, "with_row_by_t_minus_1h": 18, "with_row_by_start": 19},
        1000,
        None,
    )
    assert healthy["status"] == "ok"
    assert healthy["coverage_alarm"] is False
    assert healthy["alarm_reasons"] == []
    assert verdict_for("probability_publication_coverage", healthy).verdict == COMPLETE

    # Measured cohort below 90% at T-1h (under growth limit) -> distinct coverage alarm + FAILED.
    below_t1h = cov.coverage_summary(
        {"events_with_line": 20, "with_row_by_t_minus_1h": 17, "with_row_by_start": 19},
        1000,
        None,
    )
    assert below_t1h["status"] == "alarm"
    assert below_t1h["coverage_alarm"] is True
    assert below_t1h["growth_alarm"] is False
    assert below_t1h["alarm_reasons"] == ["coverage_below_target"]
    v_below = verdict_for("probability_publication_coverage", below_t1h)
    assert v_below.verdict == FAILED and v_below.authoritative is True

    # Growth alone -> degraded / PARTIAL (never green, never failed, so coverage alarm stays visible).
    growth_only = cov.coverage_summary(
        {"events_with_line": 20, "with_row_by_t_minus_1h": 19, "with_row_by_start": 19},
        1000,
        cov.MONTHLY_ALARM_BYTES + 1,
    )
    assert growth_only["status"] == "degraded"
    assert growth_only["coverage_alarm"] is False
    assert growth_only["growth_alarm"] is True
    assert growth_only["alarm_reasons"] == ["monthly_growth_above_limit"]
    v_growth = verdict_for("probability_publication_coverage", growth_only)
    assert v_growth.verdict == PARTIAL and v_growth.is_green is False

    # Both missed 90% coverage AND storage growth above 2 GiB/month -> both distinct reasons + FAILED.
    both = cov.coverage_summary(
        {"events_with_line": 20, "with_row_by_t_minus_1h": 19, "with_row_by_start": 10},
        1000,
        cov.MONTHLY_ALARM_BYTES + 1,
    )
    assert both["status"] == "alarm"
    assert both["coverage_alarm"] is True
    assert both["growth_alarm"] is True
    assert both["alarm_reasons"] == [
        "coverage_below_target",
        "monthly_growth_above_limit",
    ]
    assert verdict_for("probability_publication_coverage", both).verdict == FAILED

    # Dark disabled -> non-green UNKNOWN.
    v_disabled = verdict_for("probability_publication_coverage", {"status": "disabled"})
    assert v_disabled.verdict == UNKNOWN and v_disabled.authoritative is True


@pytest.mark.asyncio
async def test_publication_coverage_task_logs_coverage_alarm(monkeypatch, caplog):
    monkeypatch.setenv("PROBABILITY_PUBLICATION_RECORDING", "true")

    class _Res:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def one(self):
            return self._row

        def scalar(self):
            return self._row

    class _DB:
        def __init__(self):
            self.rows = [
                _Res(
                    {
                        "events_with_line": 10,
                        "with_row_by_t_minus_1h": 5,
                        "with_row_by_start": 8,
                    }
                ),
                _Res(1000),
            ]

        async def execute(self, stmt, params=None):
            return self.rows.pop(0)

    class _NoRedis:
        def get(self, _k):
            return None

        def set(self, *a, **k):
            pass

    with caplog.at_level(logging.ERROR):
        out = await cov.publication_coverage(_DB(), now=START, redis=_NoRedis())

    assert out["status"] == "alarm"
    assert out["coverage_alarm"] is True
    assert any("coverage alarm" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_grade_guess_return_forecast_zero_comparisons_reports_missing_evidence():
    engine = create_engine("sqlite:///:memory:")
    for tbl in (
        GuessDailyEdition.__table__,
        GuessReturnModelRun.__table__,
        GuessReturnUserForecast.__table__,
        GuessReturnDailyGrade.__table__,
    ):
        tbl.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _FakeSyncAsyncSession(db_sess)

    try:
        res = await run_morning_return_forecast_grade(
            async_db,
            graded_day=date(2025, 6, 13),
            reference_time=START,
        )
        assert res["n_graded"] == 0
        assert res["reason"] == "no_forecasts"
        assert res["terminal"] == "no_work"

        verdict = verdict_for("grade_guess_return_forecast", res)
        assert verdict.verdict == UNKNOWN
        assert verdict.authoritative is True
        assert verdict.is_green is False
    finally:
        db_sess.close()
        engine.dispose()


def test_discover_label_eval_snapshot_zero_rows_reports_missing_evidence(monkeypatch):
    import app.tasks as tasks
    import app.utils.discover_label_eval_runs as eval_mod

    monkeypatch.setattr(tasks, "_tracked_run", lambda _name, coro: asyncio.run(coro))

    class _FakeSessionCM:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(
        "app.services.database.async_session_maker", lambda: _FakeSessionCM()
    )

    async def _fake_zero_run(*_a, **_kw):
        return SimpleNamespace(status="ok", run_id="r-0", row_count=0, top_k=20)

    monkeypatch.setattr(eval_mod, "snapshot_discover_label_eval_run", _fake_zero_run)
    zero_summary = tasks.snapshot_discover_label_eval_run.run()
    assert zero_summary["row_count"] == 0
    assert zero_summary["terminal"] == "no_work"
    assert zero_summary["reason"] == "no_judgments"
    v_zero = verdict_for("discover_label_eval_snapshot", zero_summary)
    assert v_zero.verdict == UNKNOWN and v_zero.authoritative is True

    async def _fake_nonzero_run(*_a, **_kw):
        return SimpleNamespace(status="ok", run_id="r-12", row_count=12, top_k=20)

    monkeypatch.setattr(eval_mod, "snapshot_discover_label_eval_run", _fake_nonzero_run)
    ok_summary = tasks.snapshot_discover_label_eval_run.run()
    assert ok_summary["terminal"] == "complete"
    assert ok_summary["reason"] == "evaluated"
    v_ok = verdict_for("discover_label_eval_snapshot", ok_summary)
    assert v_ok.verdict == COMPLETE and v_ok.authoritative is True
