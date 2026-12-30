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


@pytest.fixture(autouse=True)
def _no_hand_picked_first_cards(monkeypatch):
    """These tests write whatever day it is now, which may have a hand-picked first card.

    Its two markets would be read from the stand-in sessions here.
    """
    monkeypatch.setattr(guess_tasks, "load_daily_lead_questions", lambda: {})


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

    recovery = celery_app.conf.beat_schedule["write-guess-daily-cards-recovery"]
    rec_sched = recovery["schedule"]
    assert recovery["task"] == "app.tasks.write_guess_daily_cards"
    assert recovery["options"]["queue"] == "heavy"
    assert rec_sched.hour == {3, 5}
    assert rec_sched.minute == {42}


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


@pytest.mark.asyncio
async def test_load_candidate_markets_chunks_large_outcome_lookup_and_skips_disallowed_subjects(
    monkeypatch,
):
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    target = (now + timedelta(days=1)).date()
    res_future = now + timedelta(days=30)

    # 250 allowed rows + 5 disallowed rows (should never hit FuturesOutcome query).
    fake_rows = [
        SimpleNamespace(
            id=1000 + i,
            name=f"Will Team {i} win the championship?",
            llm_sport_category="basketball",
            category="championship",
            market_type="championship",
            resolution_date=res_future,
            volume_24h=10000.0 - i,
            description="",
            market_metadata={},
            _kind="basketball",
            _maturity_rank=0,
        )
        for i in range(250)
    ] + [
        SimpleNamespace(
            id=9000 + i,
            name=f"Disallowed market {i}",
            llm_sport_category="crypto",
            category="crypto",
            market_type="other",
            resolution_date=res_future,
            volume_24h=500.0,
            description="",
            market_metadata={},
            _kind="crypto",
            _maturity_rank=1,
        )
        for i in range(5)
    ]

    disallowed_ids = {9000 + i for i in range(5)}
    monkeypatch.setattr(
        writer,
        "is_disallowed_daily_subject",
        lambda name, **_kw: str(name).startswith("Disallowed "),
    )
    monkeypatch.setattr("app.utils.fun_flag.load_fun_flagged_market_ids", lambda _db: _async_val(set()))
    monkeypatch.setattr("app.utils.guess_daily.load_site_market_details", lambda _db, _ids: _async_val({}))

    outcome_chunks: list[list[int]] = []

    class _FakeDB:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_outcomes" in sql:
                # Extract IN-list market IDs from SQLAlchemy binary criteria.
                ids: list[int] = []
                for crit in getattr(stmt, "_where_criteria", ()):
                    rhs = getattr(crit, "right", None)
                    val = getattr(rhs, "value", None)
                    if isinstance(val, (list, tuple)):
                        ids = [int(x) for x in val]
                        break
                outcome_chunks.append(ids)
                return SimpleNamespace(all=lambda: [])
            if "SET LOCAL statement_timeout" in sql:
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: fake_rows)

    await writer.load_candidate_markets_for_writer(
        _FakeDB(), reference_time=now, target_day=target
    )

    assert writer.OUTCOME_LOAD_CHUNK_SIZE == 100
    assert [len(c) for c in outcome_chunks] == [100, 100, 50]
    flat_ids = {mid for c in outcome_chunks for mid in c}
    assert len(flat_ids) == 250
    assert flat_ids.isdisjoint(disallowed_ids)


async def _async_val(val):
    return val


@pytest.mark.asyncio
async def test_scheduled_writer_skips_when_valid_draft_already_staged_at_zero_llm_cost(
    monkeypatch,
):
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from app.utils.guess_daily import today_pt
    from app.utils.task_verdict import COMPLETE

    pt = ZoneInfo("America/Los_Angeles")
    today = today_pt(datetime.now(timezone.utc))
    # 7:07 PM PT tonight -> targets tomorrow PT.
    now = datetime(today.year, today.month, today.day, 19, 7, tzinfo=pt).astimezone(timezone.utc)
    target = today + timedelta(days=1)

    # Case 1: valid staged draft exists -> skips immediately at $0.00 / 0 LLM calls.
    valid_draft = SimpleNamespace(
        day_pt=target,
        pack_json={
            "status": "draft",
            "draft_day_entry": {"step_cards": {"easy": [{"id": "c1"}]}},
            "writer_metrics": {"cards_written": 15, "spares_written": 6},
        },
        source_snapshot=[{"_writer_meta": True, "status": "draft"}],
    )

    class _FakeReadDB:
        def __init__(self, row):
            self._row = row

        async def scalar(self, _stmt):
            return self._row

    current_row = {"row": valid_draft}

    @asynccontextmanager
    async def _fake_session():
        yield _FakeReadDB(current_row["row"])

    load_called = False

    async def _unexpected_load(_db, **_kw):
        nonlocal load_called
        load_called = True
        return [{"id": 1}], {1: {"id": 1}}

    write_called = False

    async def _fake_write(**_kw):
        nonlocal write_called
        write_called = True
        return {"step_cards": {}}, {"cards_written": 15, "spares_written": 4, "stopped_reason": None}

    staged_days: list[date] = []

    async def _fake_stage(_db, day, _entry, **_kw):
        staged_days.append(day)

    monkeypatch.setattr(guess_tasks, "get_task_session", _fake_session)
    monkeypatch.setattr(guess_tasks, "load_daily_schedule", lambda: {"days": {}})
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", lambda _db, _d: _async_val(set()))
    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _unexpected_load)
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _fake_write)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", _fake_stage)
    monkeypatch.setattr(guess_tasks, "_clear_evening_recovery_inflight", lambda _d: None)

    skipped_res = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now, client=object(), second_look_client=object()
    )
    assert skipped_res["terminal"] == "complete"
    assert skipped_res["reason"] == "draft_already_staged"
    assert skipped_res["skipped"] is True
    assert skipped_res["llm_calls"] == 0
    assert skipped_res["estimated_cost_usd"] == 0.0
    assert skipped_res["cards_written"] == 15
    assert skipped_res["spares_written"] == 6
    assert verdict_for("write_guess_daily_cards", skipped_res).verdict == COMPLETE
    assert not load_called and not write_called

    # Case 2: only a failed draft marker exists (draft_day_entry=None) -> proceeds to write!
    current_row["row"] = SimpleNamespace(
        day_pt=target,
        pack_json={
            "status": "draft",
            "draft_day_entry": None,
            "writer_failure_reason": "candidate_load_statement_timeout",
        },
        source_snapshot=[{"_writer_meta": True, "status": "draft_failed"}],
    )
    # Bypass optional DB lookups inside fake session.
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation",
        lambda *_a, **_kw: _async_val(None),
    )
    monkeypatch.setattr(guess_tasks, "load_owner_great_pairings", lambda _db: _async_val(None))

    run_res = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now, client=object(), second_look_client=object()
    )
    assert run_res["terminal"] == "complete"
    assert run_res["reason"] == "draft_staged"
    assert load_called and write_called
    assert staged_days == [target]


@pytest.mark.asyncio
async def test_evening_recovery_retries_in_process_with_cooldown_and_two_retry_cap(
    monkeypatch,
):
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from app.utils.guess_daily import today_pt

    pt = ZoneInfo("America/Los_Angeles")
    today = today_pt(datetime.now(timezone.utc))
    # 7:07 PM PT -> plenty of time before midnight PT freeze.
    now_707 = datetime(today.year, today.month, today.day, 19, 7, tzinfo=pt).astimezone(timezone.utc)
    # 11:40 PM PT -> inside 35-min freeze guard.
    now_late = datetime(today.year, today.month, today.day, 23, 40, tzinfo=pt).astimezone(timezone.utc)
    target = today + timedelta(days=1)

    store: dict[str, str] = {}

    class _FakeRedis:
        def get(self, k):
            return store.get(k)

        def set(self, k, v, nx=False, ex=None):
            if nx and k in store:
                return False
            store[k] = str(v)
            return True

        def incr(self, k):
            val = int(store.get(k, "0")) + 1
            store[k] = str(val)
            return val

        def decr(self, k):
            val = int(store.get(k, "0")) - 1
            store[k] = str(val)
            return val

        def expire(self, _k, _ttl):
            return True

        def delete(self, k):
            store.pop(k, None)

    fake_redis = _FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: fake_redis)

    @asynccontextmanager
    async def _fake_session():
        yield SimpleNamespace(scalar=lambda _s: _async_val(None))

    monkeypatch.setattr(guess_tasks, "get_task_session", _fake_session)
    monkeypatch.setattr(guess_tasks, "load_daily_schedule", lambda: {"days": {}})
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", lambda _db, _d: _async_val(set()))
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation",
        lambda *_a, **_kw: _async_val(None),
    )
    monkeypatch.setattr(guess_tasks, "load_owner_great_pairings", lambda _db: _async_val(None))
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", lambda *_a, **_kw: _async_val(None))
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", lambda *_a, **_kw: _async_val(None))

    # 1. Transient failure -> succeeds on in-process retry #1.
    load_calls = {"n": 0}

    async def _fail_once_load(_db, **_kw):
        load_calls["n"] += 1
        if load_calls["n"] <= 2:
            raise _make_statement_timeout_error()
        return [{"id": 10}], {10: {"id": 10}}

    async def _fake_write(**_kw):
        return {"step_cards": {}}, {"cards_written": 15, "spares_written": 2, "stopped_reason": None}

    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _fail_once_load)
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _fake_write)

    res_ok = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now_707,
        client=object(),
        second_look_client=object(),
        candidate_load_retry_delay_s=0.0,
        recovery_retry_delay_s=0.0,
    )
    assert res_ok["terminal"] == "complete"
    assert res_ok["recovery_attempts"] == 1
    assert load_calls["n"] == 3

    # 2. Persistent failure caps at 2 extra in-process retries (3 total attempts).
    store.clear()
    fail_attempts = {"n": 0}

    async def _always_timeout(_db, **_kw):
        fail_attempts["n"] += 1
        raise _make_statement_timeout_error()

    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _always_timeout)
    res_fail = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now_707,
        client=object(),
        second_look_client=object(),
        candidate_load_max_attempts=1,
        candidate_load_retry_delay_s=0.0,
        recovery_retry_delay_s=0.0,
    )
    assert res_fail["terminal"] == "failed"
    assert res_fail["recovery_attempts"] == 2
    assert fail_attempts["n"] == 3

    # 3. Inside 35-min freeze guard -> zero recovery retries even with fresh Redis counters.
    store.clear()
    late_attempts = {"n": 0}

    async def _late_timeout(_db, **_kw):
        late_attempts["n"] += 1
        raise _make_statement_timeout_error()

    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", _late_timeout)
    res_late = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now_late,
        client=object(),
        second_look_client=object(),
        candidate_load_max_attempts=1,
        candidate_load_retry_delay_s=0.0,
        recovery_retry_delay_s=0.0,
    )
    assert res_late["terminal"] == "failed"
    assert res_late["recovery_attempts"] == 0
    assert late_attempts["n"] == 1

    # 4. Duplicate reservation while inflight_key is set returns False.
    store.clear()
    assert (
        guess_tasks._reserve_evening_writer_recovery(
            target, now_utc=now_707, trigger="first", delay_s=0.0
        )
        is True
    )
    assert (
        guess_tasks._reserve_evening_writer_recovery(
            target, now_utc=now_707, trigger="dup", delay_s=0.0
        )
        is False
    )

    # 5. SoftTimeLimitExceeded during sleep still clears inflight_key via finally.
    store.clear()
    async def _raise_soft_limit(_delay):
        raise guess_tasks.SoftTimeLimitExceeded()

    monkeypatch.setattr(guess_tasks.asyncio, "sleep", _raise_soft_limit)
    _, inflight_key = guess_tasks._recovery_keys(target)
    with pytest.raises(guess_tasks.SoftTimeLimitExceeded):
        await guess_tasks.run_write_guess_daily_cards(
            now_utc=now_707,
            client=object(),
            second_look_client=object(),
            candidate_load_max_attempts=1,
            candidate_load_retry_delay_s=0.0,
            recovery_retry_delay_s=5.0,
        )
    assert inflight_key not in store
