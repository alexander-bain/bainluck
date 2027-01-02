"""Synthetic tests for quiet-hours staged futures restage catch-up.

Proves:
1. A fresh, zero-drift served bank (or one awaiting promotion) exits idle with
   zero DB session opened, zero lock acquired, and zero 2M-row roster read.
2. An unreadable cursor fails closed (never overwrites cursor).
3. An in-flight drifted bank (mirroring live 32/544 banked, 542 drifted, 18d old)
   runs ``_run_staged_futures(..., rebuild_only=True)`` under ``MAIN_BUILD_TASK``'s
   advisory lock without writing ``phase_ledger`` or ``checkpoint``.
4. Contended overlap lock stands down cleanly.
5. Beat schedule wiring pins ``queue="heavy"``, avoids backup/sentinel/publish
   collisions, and respects ``CALIBRATION_BEAT_DISABLED=1``.
6. Truthfulness/staleness disclosure stays strictly ``stale`` while drifted.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tasks import (
    CALIBRATION_BEAT_DISABLED_ENV,
    CALIBRATION_BEAT_ENTRY,
    CALIBRATION_RESTAGE_BEAT_ENTRY,
    HEAVY_TASKS,
    apply_calibration_beat_switch,
    celery_app,
)
from app.tasks import calibration_main_build as cmb
from app.tasks import precompute_calibration as pc
from app.utils import calibration_staged_disclosure as csd

NOW = 1_798_000_000.0  # Fixed historical/synthetic epoch (wall-clock safe).


def test_classify_restage_catchup_idle_when_fresh_and_zero_drift():
    payload = {
        "served_units": [f"u-{i}" for i in range(128)],
        "committed_units": [],
        "roster_drift_units": 0,
        "served_at": NOW - 600,
    }
    assert cmb.classify_futures_restage_catchup("ok", payload, now_epoch=NOW) == (
        False,
        "bank_complete",
    )


def test_classify_restage_catchup_idle_when_rebuild_ready_to_promote():
    payload = {
        "served_units": [f"u-{i}" for i in range(544)],
        "planned_units": [f"u-{i}" for i in range(544)],
        "committed_units": [f"u-{i}" for i in range(544)],
        "roster_drift_units": 542,
        "served_at": NOW - 18 * 86400,
    }
    assert cmb.classify_futures_restage_catchup("ok", payload, now_epoch=NOW) == (
        False,
        "rebuild_ready_to_promote",
    )


def test_classify_restage_catchup_runs_on_live_drifted_32_of_544_shape():
    payload = {
        "served_units": [f"u-{i}" for i in range(544)],
        "committed_units": [f"u-{i}" for i in range(32)],
        "roster_drift_units": 542,
        "served_at": NOW - 18 * 86400,
    }
    assert cmb.classify_futures_restage_catchup("ok", payload, now_epoch=NOW) == (
        True,
        "restage_in_flight",
    )


def test_classify_restage_catchup_fails_closed_when_unreadable():
    assert cmb.classify_futures_restage_catchup(
        "unavailable", None, unavailable=True, now_epoch=NOW
    ) == (False, "cursor_unreadable")


def test_classify_restage_catchup_runs_when_served_drift_positive_with_zero_committed():
    """Recover after timeout cancellation saves (0 committed, served_drift_units >= 1)."""
    served = [f"u-{i}" for i in range(128)]
    for age_s in (600, 86_400, 86_401):
        for served_drift in (1, 128):
            payload = {
                "served_units": served,
                "committed_units": [],
                "roster_drift_units": 0,
                "served_drift_units": served_drift,
                "served_at": NOW - age_s,
            }
            assert cmb.classify_futures_restage_catchup(
                "ok", payload, now_epoch=NOW
            ) == (True, "served_stale_or_drifted")

    # Fresh bank with both drift counters at 0 remains idle.
    clean_payload = {
        "served_units": served,
        "committed_units": [],
        "roster_drift_units": 0,
        "served_drift_units": 0,
        "served_at": NOW - 600,
    }
    assert cmb.classify_futures_restage_catchup("ok", clean_payload, now_epoch=NOW) == (
        False,
        "bank_complete",
    )


def test_classify_restage_catchup_refinement_continues_past_old_served_count():
    """128 served units refined to 131 planned units must keep running at 128-130."""
    served = [f"u-{i}" for i in range(128)]
    planned = [f"u-{i}" for i in range(131)]
    for banked in (126, 127, 128, 129, 130):
        payload = {
            "served_units": served,
            "planned_units": planned,
            "committed_units": planned[:banked],
            "roster_drift_units": 0,
            "served_at": NOW - 600,
        }
        assert cmb.classify_futures_restage_catchup("ok", payload, now_epoch=NOW) == (
            True,
            "restage_in_flight",
        )

    ready_payload = {
        "served_units": served,
        "planned_units": planned,
        "committed_units": planned,
        "roster_drift_units": 0,
        "served_at": NOW - 600,
    }
    assert cmb.classify_futures_restage_catchup("ok", ready_payload, now_epoch=NOW) == (
        False,
        "rebuild_ready_to_promote",
    )

    # Same cardinality (128) with one mismatched unit ID outside planned_units stays in flight.
    mismatched_payload = {
        "served_units": served,
        "planned_units": served,
        "committed_units": served[:-1] + ["u-foreign"],
        "roster_drift_units": 0,
        "served_at": NOW - 600,
    }
    assert cmb.classify_futures_restage_catchup(
        "ok", mismatched_payload, now_epoch=NOW
    ) == (True, "restage_in_flight")


def test_classify_restage_catchup_runs_when_missing_or_empty_served():
    assert cmb.classify_futures_restage_catchup("missing", None, now_epoch=NOW) == (
        True,
        "cursor_missing",
    )
    assert cmb.classify_futures_restage_catchup(
        "ok", {"served_units": [], "committed_units": []}, now_epoch=NOW
    ) == (True, "no_served_bank")


@pytest.mark.asyncio
async def test_rebuild_futures_exits_idle_without_opening_session(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(return_value=(False, "bank_complete", {"served_units": 544})),
    )
    session_called = {"n": 0}

    @contextlib.asynccontextmanager
    async def _no_session():
        session_called["n"] += 1
        yield None

    import app.tasks.base as base_mod

    monkeypatch.setattr(base_mod, "get_task_session", _no_session)
    res = await pc._rebuild_futures_calibration_bank()
    assert res["status"] == "idle"
    assert res["reason"] == "bank_complete"
    assert session_called["n"] == 0


@pytest.mark.asyncio
async def test_rebuild_futures_skips_when_cursor_unreadable(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(return_value=(False, "cursor_unreadable", {})),
    )
    res = await pc._rebuild_futures_calibration_bank()
    assert res == {"status": "skipped", "reason": "cursor_unreadable"}


@pytest.mark.asyncio
async def test_rebuild_futures_runs_rebuild_only_under_advisory_lock(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(
            return_value=(
                True,
                "restage_in_flight",
                {"served_units": 544, "committed_units": 32, "roster_drift_units": 542},
            )
        ),
    )
    runner = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(
            stages={"staged:rebuild_units_this_beat": 6, "staged:units_done": 38, "staged:units_planned": 544}
        ),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner, "fresh")))

    fake_db = SimpleNamespace(execute=AsyncMock())

    @contextlib.asynccontextmanager
    async def _session():
        yield fake_db

    import app.tasks.base as base_mod
    import app.tasks.task_checkpoint as tc_mod

    monkeypatch.setattr(base_mod, "get_task_session", _session)
    acquire = AsyncMock(return_value=True)
    release = AsyncMock()
    monkeypatch.setattr(tc_mod, "try_acquire_overlap_lock", acquire)
    monkeypatch.setattr(tc_mod, "release_overlap_lock", release)

    staged_calls = []

    async def _fake_staged(db, r, sql_builder, *, rebuild_only=False):
        staged_calls.append({"db": db, "runner": r, "rebuild_only": rebuild_only})
        return None

    monkeypatch.setattr(pc, "_run_staged_futures", _fake_staged)
    save_ledger = AsyncMock()
    save_ckpt = AsyncMock()
    monkeypatch.setattr(cmb, "save_phase_ledger", save_ledger)
    monkeypatch.setattr(cmb, "save_main_checkpoint", save_ckpt)

    res = await pc._rebuild_futures_calibration_bank()
    assert res["status"] == "ok"
    assert res["rebuild_units_this_beat"] == 6
    assert res["units_done"] == 38
    assert res["units_planned"] == 544
    assert len(staged_calls) == 1
    assert staged_calls[0]["rebuild_only"] is True
    assert acquire.await_count == 1
    assert release.await_count == 1
    assert save_ledger.await_count == 0
    assert save_ckpt.await_count == 0


@pytest.mark.asyncio
async def test_rebuild_futures_stands_down_when_overlap_lock_held(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(return_value=(True, "restage_in_flight", {"served_units": 544})),
    )
    runner = SimpleNamespace(checkpoint_reason="fresh", ledger=SimpleNamespace(stages={}))
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner, "fresh")))

    @contextlib.asynccontextmanager
    async def _session():
        yield SimpleNamespace(execute=AsyncMock())

    import app.tasks.base as base_mod
    import app.tasks.task_checkpoint as tc_mod

    monkeypatch.setattr(base_mod, "get_task_session", _session)
    monkeypatch.setattr(tc_mod, "try_acquire_overlap_lock", AsyncMock(return_value=False))
    staged = AsyncMock()
    monkeypatch.setattr(pc, "_run_staged_futures", staged)

    res = await pc._rebuild_futures_calibration_bank()
    assert res["status"] == "skipped"
    assert res["reason"] == "overlap_lock_not_acquired"
    assert staged.await_count == 0


@pytest.mark.asyncio
async def test_rebuild_futures_skips_on_locked_reread_refusal(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(return_value=(True, "restage_in_flight", {"served_units": 544})),
    )
    runner = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(
            stages={
                "staged:cursor_refuse": 0,
                "staged:cursor_reason:version_mismatch": 0,
            }
        ),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner, "fresh")))

    @contextlib.asynccontextmanager
    async def _session():
        yield SimpleNamespace(execute=AsyncMock())

    import app.tasks.base as base_mod
    import app.tasks.task_checkpoint as tc_mod

    monkeypatch.setattr(base_mod, "get_task_session", _session)
    monkeypatch.setattr(tc_mod, "try_acquire_overlap_lock", AsyncMock(return_value=True))
    monkeypatch.setattr(tc_mod, "release_overlap_lock", AsyncMock())
    monkeypatch.setattr(pc, "_run_staged_futures", AsyncMock(return_value=None))

    res = await pc._rebuild_futures_calibration_bank()
    assert res["status"] == "skipped"
    assert res["reason"] == "cursor_refused:version_mismatch"


@pytest.mark.asyncio
async def test_rebuild_futures_fails_on_unbanked_or_missing_beat_gauge(monkeypatch):
    monkeypatch.setattr(
        cmb,
        "read_futures_restage_catchup_decision",
        AsyncMock(return_value=(True, "restage_in_flight", {"served_units": 544})),
    )
    import app.tasks.base as base_mod
    import app.tasks.task_checkpoint as tc_mod

    @contextlib.asynccontextmanager
    async def _session():
        yield SimpleNamespace(execute=AsyncMock())

    monkeypatch.setattr(base_mod, "get_task_session", _session)
    monkeypatch.setattr(tc_mod, "try_acquire_overlap_lock", AsyncMock(return_value=True))
    monkeypatch.setattr(tc_mod, "release_overlap_lock", AsyncMock())
    monkeypatch.setattr(pc, "_run_staged_futures", AsyncMock(return_value=None))

    # Case 1: unbanked completions > 0 even if gauge is present.
    runner_unbanked = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(
            stages={"staged:rebuild_units_this_beat": 2, "staged:units_done": 34}
        ),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner_unbanked, "fresh")))
    monkeypatch.setattr(cmb, "unbanked_unit_completions", lambda: 1)
    res1 = await pc._rebuild_futures_calibration_bank()
    assert res1["status"] == "failed"
    assert res1["reason"] == "cursor_save_failed"
    assert res1["unbanked_completions"] == 1

    # Case 2: missing staged:rebuild_units_this_beat gauge.
    runner_missing_gauge = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(stages={}),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner_missing_gauge, "fresh")))
    monkeypatch.setattr(cmb, "unbanked_unit_completions", lambda: 0)
    res2 = await pc._rebuild_futures_calibration_bank()
    assert res2["status"] == "failed"
    assert res2["reason"] == "cursor_save_failed"

    # Case 3: cancellation saves lost (unbanked == 0 kept separate from cancel losses).
    runner_cancel_lost = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(
            stages={
                "staged:unit_cancel_not_persisted": 2,
                "staged:rebuild_units_this_beat": 0,
                "staged:units_done": 127,
                "staged:units_planned": 131,
            }
        ),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner_cancel_lost, "fresh")))
    monkeypatch.setattr(cmb, "unbanked_unit_completions", lambda: 0)
    res3 = await pc._rebuild_futures_calibration_bank()
    assert res3["status"] == "failed"
    assert res3["reason"] == "unit_cancel_not_persisted"
    assert res3["unbanked_completions"] == 0
    assert res3["unit_cancel_not_persisted"] == 2
    assert res3["units_done"] == 127
    assert res3["units_planned"] == 131

    # Case 4: rejected 2nd completed-unit save reports durable 128/131 progress (1 saved).
    runner_partial_fail = SimpleNamespace(
        checkpoint_reason="fresh",
        ledger=SimpleNamespace(
            stages={
                "staged:rebuild_units_this_beat": 1,
                "staged:units_done": 128,
                "staged:units_planned": 131,
            }
        ),
        tag_rebuild_session=AsyncMock(),
    )
    monkeypatch.setattr(cmb, "build_runner", AsyncMock(return_value=(runner_partial_fail, "fresh")))
    monkeypatch.setattr(cmb, "unbanked_unit_completions", lambda: 1)
    res4 = await pc._rebuild_futures_calibration_bank()
    assert res4["status"] == "failed"
    assert res4["reason"] == "cursor_save_failed"
    assert res4["unbanked_completions"] == 1
    assert res4["unit_cancel_not_persisted"] == 0
    assert res4["rebuild_units_this_beat"] == 1
    assert res4["units_done"] == 128
    assert res4["units_planned"] == 131


def test_tracked_run_records_failed_cursor_save_as_failure_not_success(monkeypatch):
    """Enforced verdict keeps failed/skipped/idle out of task success counts."""
    import app.tasks as tasks_mod
    from app.utils.task_verdict import COMPLETE, ENFORCED_TASKS, FAILED, UNKNOWN, verdict_for

    assert "rebuild_futures_calibration_bank" in ENFORCED_TASKS

    v_fail = verdict_for(
        "rebuild_futures_calibration_bank",
        {"status": "failed", "reason": "cursor_save_failed", "unbanked_completions": 1},
    )
    assert v_fail.verdict == FAILED
    assert v_fail.authoritative is True

    v_skip = verdict_for(
        "rebuild_futures_calibration_bank",
        {"status": "skipped", "reason": "cursor_refused:version_mismatch"},
    )
    assert v_skip.verdict == UNKNOWN
    assert v_skip.authoritative is True

    v_idle = verdict_for(
        "rebuild_futures_calibration_bank",
        {"status": "idle", "reason": "bank_complete"},
    )
    assert v_idle.verdict == UNKNOWN
    assert v_idle.authoritative is True

    v_ok = verdict_for(
        "rebuild_futures_calibration_bank",
        {"status": "ok", "reason": "restage_in_flight", "rebuild_units_this_beat": 2},
    )
    assert v_ok.verdict == COMPLETE
    assert v_ok.authoritative is True

    import app.tasks.redis_state as rs_mod

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(rs_mod, "record_task_started", lambda *_a, **_kw: None)
    monkeypatch.setattr(rs_mod, "record_task_label", lambda *_a, **_kw: None)
    monkeypatch.setattr(rs_mod, "touch_worker_liveness", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        rs_mod,
        "record_task_success",
        lambda name, *_a, **_kw: calls.append(("success", name)),
    )
    monkeypatch.setattr(
        rs_mod,
        "record_task_failure",
        lambda name, *_a, **_kw: calls.append(("failure", name)),
    )
    monkeypatch.setattr(
        rs_mod,
        "record_task_incomplete",
        lambda name, *_a, **_kw: calls.append(("incomplete", name)),
    )

    async def _fail_coro():
        return {"status": "failed", "reason": "cursor_save_failed", "unbanked_completions": 1}

    async def _idle_coro():
        return {"status": "idle", "reason": "bank_complete"}

    tasks_mod._tracked_run("rebuild_futures_calibration_bank", _fail_coro())
    tasks_mod._tracked_run("rebuild_futures_calibration_bank", _idle_coro())
    assert calls == [
        ("failure", "rebuild_futures_calibration_bank"),
        ("incomplete", "rebuild_futures_calibration_bank"),
    ]


def test_beat_schedule_wiring_and_disable_switch():
    assert "app.tasks.rebuild_futures_calibration_bank" in HEAVY_TASKS
    entry = celery_app.conf.beat_schedule[CALIBRATION_RESTAGE_BEAT_ENTRY]
    assert entry["task"] == "app.tasks.rebuild_futures_calibration_bank"
    assert entry["options"]["queue"] == "heavy"
    assert entry["schedule"].minute == {15}
    # Clear of 03:07-05:42 Daily card writes, 06:40-08:00 sentinels,
    # 10:05-10:58 backup, 11:00/11:30 precomputes, 12:15 main publish, and 01/07/13/19.
    assert entry["schedule"].hour == {2, 8, 9, 14, 15, 16, 17, 18}
    assert entry["schedule"].hour.isdisjoint({3, 4, 5, 6, 7, 10, 11, 12, 13, 19})

    sched = {
        CALIBRATION_BEAT_ENTRY: {"task": "app.tasks.precompute_calibration_main"},
        CALIBRATION_RESTAGE_BEAT_ENTRY: {"task": "app.tasks.rebuild_futures_calibration_bank"},
        "unrelated-beat": {"task": "app.tasks.other"},
    }
    apply_calibration_beat_switch(sched, env={CALIBRATION_BEAT_DISABLED_ENV: "1"})
    assert CALIBRATION_BEAT_ENTRY not in sched
    assert CALIBRATION_RESTAGE_BEAT_ENTRY not in sched
    assert "unrelated-beat" in sched


def test_staleness_disclosure_stays_stale_over_542_of_544_drift():
    now_dt = datetime(2024, 6, 18, 12, 0, tzinfo=timezone.utc)
    served_dt = now_dt - timedelta(days=18)
    disclosure = csd.build_disclosure(
        ledger_stages={
            csd.GAUGE_SERVED_UNITS: 544,
            csd.GAUGE_SERVED_AT: int(served_dt.timestamp()),
            csd.GAUGE_SERVED_DRIFTED: 542,
            csd.GAUGE_SERVED_DRIFT_UNCHECKABLE: 2,
            csd.GAUGE_UNITS_BANKED: 32,
            csd.GAUGE_UNITS_THIS_BEAT: 4,
        },
        staged_generated_at=served_dt,
        now=now_dt,
    )
    assert disclosure["measured"] is True
    assert disclosure["frozen_over_drift"] is True
    assert csd.availability_floor(disclosure) == csd.AVAILABILITY_STALE
