"""Tests for write_guess_daily_cards candidate load statement-timeout retry, loud failure, and off-:00 schedule."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily_writer as writer
from app.utils.task_verdict import FAILED, verdict_for


class QueryCanceledError(Exception):
    pgcode = "57014"


def _make_statement_timeout_error() -> Exception:
    orig = QueryCanceledError("canceling statement due to statement timeout")
    wrapper = RuntimeError("sqlalchemy wrapping timeout")
    wrapper.orig = orig  # type: ignore[attr-defined]
    return wrapper


@pytest.mark.asyncio
async def test_candidate_load_timeout_retries_once_and_succeeds(monkeypatch, caplog):
    calls: list[int] = []
    staged: list[date] = []

    @asynccontextmanager
    async def _fake_session():
        yield object()

    async def _fake_fps(_db, _day):
        return set()

    async def _flaky_load(_db, **_kwargs):
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            raise _make_statement_timeout_error()
        return [{"id": 10}], {10: {"id": 10}}

    async def _fake_write(**_kwargs):
        return {"cards": [{"id": "c1"}]}, {"stopped_reason": None, "cards_written": 1}

    async def _fake_stage(_db, day, _entry, **_kwargs):
        staged.append(day)

    monkeypatch.setattr(guess_tasks, "get_task_session", _fake_session)
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", _fake_fps)
    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _flaky_load)
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _fake_write)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", _fake_stage)

    now = datetime(2024, 6, 15, 3, 7, tzinfo=timezone.utc)
    target = date(2024, 6, 15)
    with caplog.at_level(logging.WARNING, logger="app.tasks.guess_daily"):
        result = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=target,
            client=object(),
            second_look_client=object(),
            candidate_load_retry_delay_s=0.0,
        )

    assert len(calls) == 2
    assert staged == [target]
    assert result["terminal"] == "complete"
    assert result["cards_written"] == 1
    assert any("retrying" in r.getMessage().lower() for r in caplog.records)


@pytest.mark.asyncio
async def test_persistent_candidate_load_timeout_logs_error_and_returns_failed(monkeypatch, caplog):
    attempts: list[int] = []
    failures_staged: list[tuple[date, str]] = []

    @asynccontextmanager
    async def _fake_session():
        yield object()

    async def _fake_fps(_db, _day):
        return set()

    async def _always_timeout(_db, **_kwargs):
        attempts.append(len(attempts) + 1)
        raise _make_statement_timeout_error()

    async def _fake_stage_failure(_db, day, *, reason, **_kwargs):
        failures_staged.append((day, reason))

    monkeypatch.setattr(guess_tasks, "get_task_session", _fake_session)
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", _fake_fps)
    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _always_timeout)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", _fake_stage_failure)

    now = datetime(2024, 6, 15, 3, 7, tzinfo=timezone.utc)
    target = date(2024, 6, 15)
    with caplog.at_level(logging.ERROR, logger="app.tasks.guess_daily"):
        result = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=target,
            client=object(),
            second_look_client=object(),
            candidate_load_retry_delay_s=0.0,
        )

    assert len(attempts) == 2
    assert failures_staged == [(target, "candidate_load_statement_timeout")]
    assert result["terminal"] == "failed"
    assert result["reason"] == "candidate_load_statement_timeout"
    assert result["cards_written"] == 0
    assert verdict_for("write_guess_daily_cards", result).verdict == FAILED
    error_msgs = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert any(
        "write_guess_daily_cards FAILED" in msg and "candidate_load_statement_timeout" in msg
        for msg in error_msgs
    )


@pytest.mark.asyncio
async def test_load_candidate_markets_bounds_postgres_statement_timeout():
    executed_sql: list[str] = []

    class _FakeDB:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, stmt):
            executed_sql.append(str(stmt))
            return SimpleNamespace(all=lambda: [])

    cands, details = await writer.load_candidate_markets_for_writer(
        _FakeDB(),
        reference_time=datetime(2024, 6, 15, 3, 7, tzinfo=timezone.utc),
        target_day=date(2024, 6, 15),
    )

    assert cands == []
    assert details == {}
    assert any(
        f"SET LOCAL statement_timeout = '{writer.CANDIDATE_LOAD_STATEMENT_TIMEOUT_MS}'" in sql
        for sql in executed_sql
    )
    assert writer.CANDIDATE_LOAD_STATEMENT_TIMEOUT_MS == 15_000


def test_write_guess_daily_cards_scheduled_off_top_of_hour():
    from app.tasks import celery_app

    entry = celery_app.conf.beat_schedule["write-guess-daily-cards"]
    sched = entry["schedule"]
    assert sched.hour == {3}
    assert sched.minute != {0}
    assert sched.minute == {7}


def test_write_guess_daily_cards_routed_to_heavy_queue_call341():
    from app.tasks import HEAVY_TASKS, _HEAVY_KEEP_ON_BACKGROUND, celery_app

    task_name = "app.tasks.write_guess_daily_cards"
    assert task_name in HEAVY_TASKS
    assert task_name not in _HEAVY_KEEP_ON_BACKGROUND
    assert celery_app.conf.task_routes[task_name] == {"queue": "heavy"}
    assert (
        celery_app.conf.beat_schedule["write-guess-daily-cards"]["options"]["queue"]
        == "heavy"
    )
