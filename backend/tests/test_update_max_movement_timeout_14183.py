"""Guards for #14183 row 1 Part 2A: bounded `update_max_movement` phases + verdict."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest


class _QueryCanceledError(Exception):
    pass


class _LockNotAvailableError(Exception):
    sqlstate = "55P03"


class _TimeoutRecordingSession:
    """Minimal async session stub that injects statement/lock timeouts per SQL."""

    def __init__(self, *, fail_substring: str | None = None, exc_factory=_QueryCanceledError):
        self.fail_substring = fail_substring
        self.exc_factory = exc_factory
        self.events: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.warm_snapshots: list[list[str]] = []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        bound = dict(params or {})
        self.calls.append((sql, bound))

        if sql.startswith("SELECT set_config("):
            return SimpleNamespace(rowcount=0, scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one=lambda: 0)
        if sql.startswith("SELECT current_setting("):
            return SimpleNamespace(scalar_one=lambda: "30min")

        self.events.append(sql)
        if self.fail_substring and self.fail_substring in sql:
            raise self.exc_factory("canceling statement due to statement timeout")

        if "transaction_timestamp()" in sql:
            return SimpleNamespace(scalar_one=lambda: datetime(2001, 10, 15, 18, 0, tzinfo=timezone.utc))
        if sql.startswith("/* movement prepare:"):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
        if "WHERE id > :unbank_cursor" in sql:
            return SimpleNamespace(rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: [0, 0, 1]), all=lambda: [])
        return SimpleNamespace(rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])

    async def commit(self):
        self.events.append("COMMIT")

    async def rollback(self):
        self.events.append("ROLLBACK")


class _SessionCtx:
    def __init__(self, session: _TimeoutRecordingSession) -> None:
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


def _run_with_session(monkeypatch, session: _TimeoutRecordingSession, *, heavy: bool = False):
    import app.tasks as tasks_mod
    import app.tasks.base as base_mod
    import app.tasks.futures_movers_warm as warm_mod
    import app.tasks.redis_state as redis_state_mod

    monkeypatch.setattr(tasks_mod, "_load_unbank_cursor", lambda: 0)
    monkeypatch.setattr(tasks_mod, "_save_unbank_cursor", lambda _c: True)

    recorded: dict[str, list] = {"started": [], "success": [], "incomplete": [], "failure": []}

    monkeypatch.setattr(base_mod, "get_task_session", lambda: _SessionCtx(session))

    async def _fake_warm(_session):
        session.warm_snapshots.append(list(session.events))
        return {"terminal": "ok", "completed": 1}

    monkeypatch.setattr(warm_mod, "warm_futures_movers", _fake_warm)
    monkeypatch.setattr(redis_state_mod, "touch_worker_liveness", lambda *a, **k: None)
    monkeypatch.setattr(redis_state_mod, "record_task_label", lambda *a, **k: None)
    monkeypatch.setattr(
        redis_state_mod, "record_task_started", lambda name: recorded["started"].append(name),
    )
    monkeypatch.setattr(
        redis_state_mod,
        "record_task_success",
        lambda name, dur, summary, **kw: recorded["success"].append((name, kw.get("verdict"))),
    )
    monkeypatch.setattr(
        redis_state_mod,
        "record_task_incomplete",
        lambda name, dur, **kw: recorded["incomplete"].append((name, kw.get("verdict"))),
    )
    monkeypatch.setattr(
        redis_state_mod,
        "record_task_failure",
        lambda *a, **k: recorded["failure"].append(k.get("verdict")),
    )

    result = tasks_mod.update_max_movement.run(heavy=heavy)
    return result, session, recorded


@pytest.mark.parametrize("exc_factory", [_QueryCanceledError, _LockNotAvailableError])
def test_a9_timeout_rolls_back_alone_keeps_a8_banks_and_marks_partial(monkeypatch, exc_factory):
    """A9 unbank timeout never rolls back A8 banks, warms committed state, and reports partial."""
    from app.utils.task_verdict import PARTIAL, verdict_for

    session = _TimeoutRecordingSession(fail_substring="fm_cand", exc_factory=exc_factory)
    result, session, recorded = _run_with_session(monkeypatch, session, heavy=False)

    assert result["terminal"] == "partial", result
    assert result["retire_deferred"].get("A9", "MISSING") is None, result
    assert result["dated_basis_banked"] == 1, result
    assert result["dated_basis_banked_datagolf"] == 1, result
    assert result["dated_basis_unbanked"] == 0, result

    events = session.events
    last_commit = max(i for i, ev in enumerate(events) if ev == "COMMIT")
    rollback_idx = events.index("ROLLBACK")
    assert last_commit < rollback_idx, events
    assert "jsonb_object_agg" in events[last_commit - 1], events
    assert "fm_cand" in events[rollback_idx - 1], events
    assert [p["unbank_page_size"] for s, p in session.calls if "fm_cand" in s] == [500, 125, 30]
    assert session.warm_snapshots == [events], session.warm_snapshots

    verdict = verdict_for("update_max_movement", result)
    assert verdict.verdict == PARTIAL and verdict.authoritative is True
    assert recorded["incomplete"] == [("update_max_movement", PARTIAL)]
    assert recorded["failure"] == []


def test_a10_timeout_defers_cleanly_without_aborting_run(monkeypatch):
    session = _TimeoutRecordingSession(fail_substring="unpriced_opening_ids")
    result, session, _ = _run_with_session(monkeypatch, session, heavy=False)

    assert result["terminal"] == "partial", result
    assert result["retire_deferred"].get("A10", "MISSING") is None, result
    assert result["dated_basis_banked"] == 1, result
    assert session.events[1] == "ROLLBACK", session.events
    assert session.warm_snapshots == [session.events]


def test_a3_timeout_defers_cleanly_without_premature_warm(monkeypatch):
    session = _TimeoutRecordingSession(
        fail_substring="current_probability - probability_change_24h < 0",
    )
    result, session, _ = _run_with_session(monkeypatch, session, heavy=False)

    assert result["terminal"] == "partial", result
    assert result["retire_deferred"].get("A3", "MISSING") is None, result
    assert result["impossible_retired"] == 0, result
    assert result["dated_basis_banked"] == 1, result
    assert session.events.count("ROLLBACK") == 1, session.events
    assert len(session.warm_snapshots) == 1


def test_a9_sql_uses_slice_batch_and_skip_locked(monkeypatch):
    from app.tasks import MOVEMENT_UNBANK_BATCH, MOVEMENT_UNBANK_PAGE_SIZE
    from app.utils.task_verdict import COMPLETE, verdict_for

    session = _TimeoutRecordingSession()
    result, session, recorded = _run_with_session(monkeypatch, session, heavy=False)

    a9_calls = [(sql, params) for sql, params in session.calls if "fm_cand" in sql]
    assert len(a9_calls) == 1, a9_calls
    sql, params = a9_calls[0]
    assert "WHERE id > :unbank_cursor" in sql
    assert "ORDER BY id ASC LIMIT :unbank_page_size" in sql
    assert "fm_cand.id % :unbank_slices" not in sql
    assert "LIMIT :unbank_batch" in sql
    assert "FOR NO KEY UPDATE OF fm_cand SKIP LOCKED" in sql
    expected_page_size = min(MOVEMENT_UNBANK_PAGE_SIZE, MOVEMENT_UNBANK_BATCH)
    assert params["unbank_page_size"] == expected_page_size
    assert params["unbank_batch"] == expected_page_size
    assert params["unbank_cursor"] >= 0

    assert result["terminal"] == "complete", result
    verdict = verdict_for("update_max_movement", result)
    assert verdict.verdict == COMPLETE and verdict.authoritative is True
    assert recorded["success"] == [("update_max_movement", COMPLETE)]


def test_update_max_movement_deadlines_ordered_under_soft_time_limit():
    """Owed on #14250 (#14183 row 1): keep all phase deadlines strictly ordered under soft_time_limit."""
    import app.tasks as tasks_mod

    soft_limit = tasks_mod.update_max_movement.soft_time_limit
    hard_limit = tasks_mod.update_max_movement.time_limit
    assert soft_limit is not None and hard_limit is not None
    assert (
        0
        < tasks_mod.MOVEMENT_RETIRE_BUDGET_SECONDS
        < tasks_mod.MOVEMENT_RECOMPUTE_DEADLINE_SECONDS
        < tasks_mod.MOVEMENT_BANK_DEADLINE_SECONDS
        < tasks_mod.MOVEMENT_TAIL_DEADLINE_SECONDS
        < soft_limit
        < hard_limit
    )
