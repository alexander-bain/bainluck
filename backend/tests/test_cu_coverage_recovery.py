"""#1809 charges for an unfinished retry only and preserves all-in limits."""

import hashlib
import json
from collections import Counter
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import APITimeoutError
from sqlalchemy.exc import DBAPIError

from app.services.llm_models import LEGACY_MODEL, MODELS, REPLACEMENT_MODEL, resolve_model
from scripts.cu_coverage import budget, frozen, store, worker

MODEL_VARIABLE = f"LLM_MODEL_{worker.TASK.upper()}"
LAST_SERVED_DAY = MODELS[LEGACY_MODEL].shutdown - timedelta(days=1)


@pytest.fixture(autouse=True)
def approved_launch(monkeypatch):
    """The one-off was approved on one model at one pair of rates. Its task is held on
    that model (#11042, Decision 922 C) until the model's shutdown date, when the
    registry resolves the task to the replacement and the worker stops by design. So
    the worker runs on a day before that date, with no variable moving its task. Both
    are fixed here; with the real clock these tests went red on the shutdown date."""
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv(MODEL_VARIABLE, raising=False)
    clock = SimpleNamespace(day=LAST_SERVED_DAY - timedelta(days=30))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(clock.day, time(12), tzinfo=tz)

    monkeypatch.setattr(worker, "datetime", Clock)
    return clock


def test_paid_run_limits():
    assert budget.RUN_LIMIT_MICROS + budget.PRIOR_SPEND_MICROS == 50_000_000
    assert budget.daily_coverage_micros(10_000_000, use_elevated_cap=False) == 4_000_000
    assert budget.daily_coverage_micros(10_000_000, use_elevated_cap=True) == 4_000_000
    assert budget.daily_coverage_micros(40_000_000, use_elevated_cap=False) == 4_000_000
    assert budget.daily_coverage_micros(40_000_000, use_elevated_cap=True) == 25_000_000


def test_frozen_roster_checks_later_blocks(monkeypatch):
    ids = list(range(1001, 2001))
    digest = hashlib.sha256("".join(f"{mid}\n" for mid in ids).encode()).hexdigest()
    monkeypatch.setattr(frozen, "BLOCK_SHA256", (frozen.PILOT_SHA256, digest))
    assert frozen.approved_block(1000, 1834, ids)
    assert not frozen.approved_block(1000, 2001, ids)
    assert not frozen.approved_block(1000, 1834, ids[::-1])


@pytest.fixture
def journal(monkeypatch):
    entries = {}
    undo = {}

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield

    async def load(_db, identity):
        return deepcopy(entries.get(identity))

    async def locked(db, manifest_sha256):
        record = await load(db, budget.BUDGET_ID)
        if record is not None:
            assert record.payload["manifest_sha256"] == manifest_sha256
        return record

    async def stage(_db, identity, payload, generation):
        old = entries.get(identity)
        assert (None if old is None else old.generation) == generation
        entries[identity] = SimpleNamespace(
            identity=identity,
            generation=(generation or 0) + 1,
            payload=deepcopy(payload),
        )

    async def read_undo(_db, market_id):
        return undo.get(market_id)

    @asynccontextmanager
    async def session_scope(**kwargs):
        yield Session()

    monkeypatch.setattr(budget, "_locked_budget", locked)
    monkeypatch.setattr(budget, "_load", load)
    monkeypatch.setattr(budget, "_stage", stage)
    monkeypatch.setattr(budget, "_read_undo", read_undo)
    monkeypatch.setattr(worker, "get_task_session", session_scope)
    return SimpleNamespace(entries=entries, undo=undo, session=Session())


def _today():
    return worker.datetime.now(timezone.utc).date().isoformat()


async def test_recover_567_and_retry_settlement_without_buying_twice(
    journal, monkeypatch
):
    failed_market = budget.LOCK_TIMEOUT_MARKET
    previous_ids = list(range(1, 568))
    day = _today()
    db = journal.session
    await budget._stage(
        db,
        budget.BUDGET_ID,
        {
            "manifest_sha256": frozen.ROSTER_SHA256,
            "pilot_sha256": frozen.PILOT_SHA256,
            "model": worker.MODEL,
            "held_micros": 267_842,
            "spent_micros": 266_190,
            "days": {day: 267_842},
            "in_flight": 1,
            "uncertain": 0,
        },
        None,
    )
    await budget._stage(
        db,
        budget.attempt_identity(failed_market),
        {
            "market_id": failed_market,
            "utc_day": day,
            "model": worker.MODEL,
            "prompt_sha256": "a" * 64,
            "reserved_micros": 1_652,
            "status": "in_flight",
        },
        None,
    )
    raw_profile = '{"topic":"weather"}'
    for mid in previous_ids:
        journal.undo[mid] = {"written_sha256": store.profile_hash(raw_profile)}

    async def read_market(_engine, mid):
        before_image = journal.undo.get(mid)
        row = {
            "id": mid,
            "name": "Will it rain 10 inches?",
            "source": "kalshi",
            "status": "open",
            "resolution_date": None,
            "category": "weather",
            "outcomes": [],
            "profile_json": raw_profile if before_image else None,
        }
        return row, before_image, await budget.read_attempt(db, mid)

    calls = 0

    def complete(*args, **kwargs):
        nonlocal calls
        assert kwargs["max_retries"] == 0
        calls += 1
        return SimpleNamespace(
            model=worker.MODEL,
            cost_usd=0.0004,
            response=SimpleNamespace(
                id="test-completion",
                choices=[
                    SimpleNamespace(message=SimpleNamespace(content=raw_profile)),
                ],
            ),
        )

    async def build_profile(_engine, row, content, *_args):
        assert row["id"] == failed_market and content == raw_profile
        return json.loads(content)

    async def write_profile(_db, mid, **_kwargs):
        assert mid not in journal.undo
        journal.undo[mid] = {"written_sha256": store.profile_hash(raw_profile)}
        return "written"

    settle = budget.settle
    attempts = 0

    class LockTimeout(Exception):
        sqlstate = "55P03"

    async def settle_with_faults(db, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise DBAPIError("lock spend row", {}, LockTimeout())
        totals = await settle(db, **kwargs)
        if attempts == 2:
            raise budget.CoverageJournalWriteError(
                "the commit acknowledgement was lost"
            )
        return totals

    monkeypatch.setattr(worker, "read_market", read_market)
    monkeypatch.setattr(worker, "complete_chat_detailed", complete)
    monkeypatch.setattr(worker, "build_profile", build_profile)
    monkeypatch.setattr(worker, "daily_budget_micros", lambda: 10_000_000)
    monkeypatch.setattr(store, "write_profile", write_profile)
    monkeypatch.setattr(budget, "settle", settle_with_faults)
    payload = {
        "manifest_sha256": frozen.ROSTER_SHA256,
        "pilot_sha256": frozen.PILOT_SHA256,
        "model": worker.MODEL,
        "start": 0,
        "end": 568,
        "roster_ids": [*previous_ids[:564], failed_market, *previous_ids[564:]],
        "sample_seed": "fixture",
        "sample_cutoff": None,
        "excluded_sample_ids": [],
        "recover_failed_ids": [failed_market],
    }
    report = await worker.run_chunk(payload, object(), object())
    repeat = await worker.run_chunk(payload, object(), object())
    assert attempts == 3 and calls == 1
    assert report["counts"] == {"already_written": 567, "written": 1}
    assert repeat["counts"] == {"already_written": 568}
    assert report["actual_usd"] == repeat["actual_usd"] == 0.268242
    assert report["retained_usd"] == repeat["retained_usd"] == 0.001652
    assert report["in_flight"] == report["uncertain"] == 0
    assert len(journal.undo) == 568


async def test_unknown_cost_with_saved_answer_retains_reserve(journal):
    db = journal.session
    digest = "b" * 64
    reservation = budget.Reservation(5, _today(), worker.MODEL, digest, 1200)
    await budget.initialize(db, manifest_sha256=digest, model=worker.MODEL)
    await budget.reserve(
        db,
        manifest_sha256=digest,
        reservation=reservation,
        shared_daily_micros=10_000_000,
    )
    result = await budget.settle(
        db,
        manifest_sha256=digest,
        reservation=reservation,
        actual_micros=None,
        content='{"topic":"weather"}',
    )
    assert (
        result["held_micros"]
        == result["spent_micros"]
        == result["retained_micros"]
        == 1200
    )
    assert result["in_flight"] == result["uncertain"] == 0
    assert (await budget.read_attempt(db, 5))["status"] == "charged"


async def test_reservation_cannot_pass_all_in_guardrail(journal):
    db = journal.session
    digest = "b" * 64
    await budget.initialize(db, manifest_sha256=digest, model=worker.MODEL)
    record = journal.entries[budget.BUDGET_ID]
    record.payload["held_micros"] = budget.RUN_LIMIT_MICROS - 100
    reservation = budget.Reservation(5, _today(), worker.MODEL, digest, 101)
    with pytest.raises(
        budget.CoverageBudgetStopped, match="coverage run budget exhausted"
    ):
        await budget.reserve(
            db,
            manifest_sha256=digest,
            reservation=reservation,
            shared_daily_micros=10_000_000,
        )
    assert budget.attempt_identity(5) not in journal.entries


@pytest.fixture
def market_block(journal, monkeypatch):
    raw_profile = '{"topic":"weather"}'
    reads = Counter()
    calls = Counter()
    titles = {}
    timeouts = Counter()
    responses = {}

    async def read_market(_engine, market_id):
        reads[market_id] += 1
        before = journal.undo.get(market_id)
        row = {
            "id": market_id,
            "name": titles.get(market_id, f"{market_id}: Fixture market"),
            "source": "kalshi",
            "status": "open",
            "profile_json": raw_profile if before else None,
        }
        return row, before, await budget.read_attempt(journal.session, market_id)

    def complete(*_args, messages, max_retries, **_kwargs):
        assert max_retries == 0
        market_id = int(messages[0]["content"].split(":")[0])
        calls[market_id] += 1
        if calls[market_id] <= timeouts[market_id]:
            request = httpx.Request("POST", "https://example.test/completions")
            raise APITimeoutError(request=request)
        return SimpleNamespace(
            model=worker.MODEL,
            cost_usd=0.0001,
            response=SimpleNamespace(
                id="fixture-completion",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=responses.get(market_id, raw_profile)
                        )
                    )
                ],
            ),
        )

    async def build_profile(_engine, _row, content, *_args):
        return json.loads(content)

    async def write_profile(_db, market_id, **_kwargs):
        assert market_id not in journal.undo
        journal.undo[market_id] = {"written_sha256": store.profile_hash(raw_profile)}
        return "written"

    async def run(*market_ids, initial_new_left_out_count=0, **overrides):
        payload = {
            "manifest_sha256": frozen.ROSTER_SHA256,
            "pilot_sha256": frozen.PILOT_SHA256,
            "model": worker.MODEL,
            "start": 0,
            "end": len(market_ids),
            "roster_ids": list(market_ids),
            "sample_seed": "fixture",
            "sample_cutoff": None,
            "excluded_sample_ids": [],
        } | overrides
        return await worker.run_chunk(
            payload,
            object(),
            object(),
            initial_new_left_out_count=initial_new_left_out_count,
        )

    monkeypatch.setattr(worker, "read_market", read_market)
    monkeypatch.setattr(worker, "market_prompt", lambda row: (row["name"], [], {}, {}))
    monkeypatch.setattr(worker, "complete_chat_detailed", complete)
    monkeypatch.setattr(worker, "build_profile", build_profile)
    monkeypatch.setattr(worker, "daily_budget_micros", lambda: 10_000_000)
    monkeypatch.setattr(store, "write_profile", write_profile)
    return SimpleNamespace(
        run=run,
        reads=reads,
        calls=calls,
        titles=titles,
        timeouts=timeouts,
        responses=responses,
    )


async def save_paid_answer(journal, market_id, content):
    reservation = budget.Reservation(
        market_id,
        _today(),
        worker.MODEL,
        hashlib.sha256(f"{market_id}: Fixture market".encode()).hexdigest(),
        1000,
    )
    db = journal.session
    await budget.initialize(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        model=worker.MODEL,
        pilot_sha256=frozen.PILOT_SHA256,
    )
    await budget.reserve(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        reservation=reservation,
        shared_daily_micros=10_000_000,
    )
    await budget.settle(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        reservation=reservation,
        actual_micros=100,
        content=content,
    )


async def test_last_pass_writes_only_selected_roster_ids_and_reuses_paid_answer(
    journal, market_block, monkeypatch
):
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)
    roster = frozen.load_roster()
    first, second = (roster["roster_ids"][index] for index in (14, 2104))
    await save_paid_answer(journal, first, '{"topic":"weather"}')
    for market_id in (first, second):
        await budget.record_left_out(
            journal.session,
            market_id=market_id,
            reason="market write statement timed out",
            launch_id="older-launch",
        )
    payload, roster = worker.parse_launch(
        ["--market-ids", str(second), str(first)], None
    )
    result = await worker.run_roster(
        payload,
        roster,
        object(),
        object(),
        stop_at=worker.monotonic() + 60,
        verify_lock=lock_is_held,
    )

    assert market_block.reads == {first: 1, second: 1}
    assert market_block.calls == {second: 1}
    assert set(journal.undo) == {first, second}
    assert result["counts"] == {"written": 2}
    assert result["actual_usd"] == 0.0002
    assert result["rows_reported"] == 2


@pytest.mark.parametrize(
    ("replace_unreadable", "exception", "message"),
    [
        (False, budget.CoverageBudgetStopped, "cannot buy a last-pass answer"),
        (True, budget.CoverageBudgetError, "cannot replace a paid answer"),
    ],
)
async def test_last_pass_ledger_refuses_to_rebuy_a_saved_answer(
    journal, replace_unreadable, exception, message
):
    mid = 1
    await save_paid_answer(journal, mid, '{"topic":"weather"}')
    await budget.record_left_out(
        journal.session,
        market_id=mid,
        reason="market write statement timed out",
        launch_id="previous",
    )
    original = journal.entries[budget.attempt_identity(mid)].payload
    replacement = budget.Reservation(
        mid, _today(), worker.MODEL, original["prompt_sha256"], 1000
    )

    with pytest.raises(exception, match=message):
        await budget.reserve(
            journal.session,
            manifest_sha256=frozen.ROSTER_SHA256,
            reservation=replacement,
            shared_daily_micros=10_000_000,
            last_pass=True,
            replace_unreadable=replace_unreadable,
        )

    totals = journal.entries[budget.BUDGET_ID].payload
    assert totals["spent_micros"] == totals["held_micros"] == 100
    assert totals["in_flight"] == 0


async def test_last_pass_ledger_refuses_a_second_request_after_timeout(journal):
    db = journal.session
    digest = frozen.ROSTER_SHA256
    await budget.initialize(db, manifest_sha256=digest, model=worker.MODEL)
    first = budget.Reservation(1, _today(), worker.MODEL, "a" * 64, 1000)
    await budget.reserve(
        db,
        manifest_sha256=digest,
        reservation=first,
        shared_daily_micros=10_000_000,
        last_pass=True,
    )
    await budget.settle(
        db,
        manifest_sha256=digest,
        reservation=first,
        actual_micros=None,
        last_pass=True,
        timed_out=True,
    )
    retry = budget.Reservation(1, _today(), worker.MODEL, "a" * 64, 1000)

    with pytest.raises(
        budget.CoverageBudgetStopped, match="cannot buy a last-pass answer"
    ):
        await budget.reserve(
            db,
            manifest_sha256=digest,
            reservation=retry,
            shared_daily_micros=10_000_000,
            last_pass=True,
        )

    totals = journal.entries[budget.BUDGET_ID].payload
    assert totals["spent_micros"] == totals["held_micros"] == 1000
    assert totals["in_flight"] == totals["uncertain"] == 0


async def test_last_pass_ledger_respects_the_elevated_daily_limit(journal):
    db = journal.session
    digest = frozen.ROSTER_SHA256
    day = _today()
    occupied = budget.ELEVATED_DAY_LIMIT_MICROS - 1
    await budget.initialize(db, manifest_sha256=digest, model=worker.MODEL)
    totals = journal.entries[budget.BUDGET_ID].payload
    totals.update(held_micros=occupied, spent_micros=occupied, days={day: occupied})
    attempt = budget.Reservation(1, day, worker.MODEL, "a" * 64, 1000)

    with pytest.raises(
        budget.CoverageBudgetStopped, match="coverage daily budget exhausted"
    ):
        await budget.reserve(
            db,
            manifest_sha256=digest,
            reservation=attempt,
            shared_daily_micros=budget.ELEVATED_SHARED_MICROS,
            use_elevated_cap=True,
            last_pass=True,
        )

    assert budget.attempt_identity(1) not in journal.entries
    assert journal.entries[budget.BUDGET_ID].payload["held_micros"] == occupied


async def test_last_pass_leaves_a_non_timeout_omission_in_place(journal, market_block):
    reason = "input changed after a paid call for 1"
    await save_paid_answer(journal, 1, '{"topic":"weather"}')
    market_block.titles[1] = "1: Changed fixture"
    await budget.record_left_out(
        journal.session,
        market_id=1,
        reason=reason,
        launch_id="previous",
    )
    result = await market_block.run(1, 2, last_pass_ids=[1, 2])

    assert market_block.calls == {2: 1}
    assert result["left_out"] == [{"id": 1, "reason": reason}]
    assert result["new_left_out_count"] == 0


async def test_last_pass_replaces_a_stale_paid_timeout_answer_once(
    journal, market_block
):
    mid = 1
    await save_paid_answer(journal, mid, '{"topic":"weather"}')
    await budget.record_left_out(
        journal.session,
        market_id=mid,
        reason="market write statement timed out",
        launch_id="previous",
    )
    market_block.titles[mid] = "1: Changed fixture"

    result = await market_block.run(mid, 2, last_pass_ids=[mid])
    replay = await market_block.run(mid, 2, last_pass_ids=[mid])

    assert result["counts"] == {"written": 1}
    assert replay["counts"] == {"already_written": 1}
    assert market_block.calls == {mid: 1}
    assert result["actual_usd"] == replay["actual_usd"] == 0.0002
    prior = journal.entries[f"{budget.attempt_identity(mid)}:before-last-pass"].payload
    assert prior["left_out_reason"] == "market write statement timed out"
    assert prior["content"] == '{"topic":"weather"}'
    assert (
        journal.entries[budget.attempt_identity(mid)].payload["prompt_sha256"]
        != (prior["prompt_sha256"])
    )


@pytest.mark.parametrize("response", ['{"topic":"weather"}', '{"topic":'])
async def test_last_pass_replaces_market_70208649s_unreadable_answer_only_once(
    journal, market_block, response
):
    mid = budget.UNREADABLE_ANSWER_MARKET
    await save_paid_answer(journal, mid, '{"topic":')
    market_block.responses[mid] = response

    result = await market_block.run(mid, last_pass_ids=[mid])
    replay = await market_block.run(mid, last_pass_ids=[mid])

    assert market_block.calls == {mid: 1}
    assert result["failures"] == replay["failures"] == []
    assert result["actual_usd"] == replay["actual_usd"] == 0.0002
    prior = journal.entries[f"{budget.attempt_identity(mid)}:before-last-pass"]
    assert prior.payload["content"] == '{"topic":'
    if response.endswith("}"):
        assert result["counts"] == {"written": 1}
        assert replay["counts"] == {"already_written": 1}
    else:
        assert (
            result["left_out"]
            == replay["left_out"]
            == [{"id": mid, "reason": "paid answer could not be read as JSON"}]
        )
        assert result["new_left_out_count"] == 1
        assert replay["new_left_out_count"] == 0


async def test_replayed_leave_outs_do_not_use_the_launch_limit(journal, market_block):
    for mid in range(1, 16, 2):
        await budget.record_left_out(
            journal.session,
            market_id=mid,
            reason="PostgreSQL lock timed out",
            launch_id="older-launch",
        )
    market_block.timeouts.update({19: 2, 21: 2})
    result = await market_block.run(*range(1, 23), left_out_ids=[17])

    assert result["next_index"] == 22
    assert result["pause"] is None
    assert result["counts"] == {"left_out": 11, "written": 11}
    assert result["new_left_out_count"] == 2
    assert result["left_out"][-1]["id"] == 21


async def test_leave_out_is_new_after_a_commit_retry_only_in_the_same_launch(journal):
    for launch_id, is_new in (("one", True), ("one", True), ("two", False)):
        assert await budget.record_left_out(
            journal.session,
            market_id=1,
            reason="PostgreSQL lock timed out",
            launch_id=launch_id,
        ) == ("PostgreSQL lock timed out", is_new)


def test_the_worker_still_names_the_model_and_rates_it_was_approved_on():
    assert (worker.MODEL, worker.RATES) == (LEGACY_MODEL, (0.15, 0.60))


async def test_once_its_task_is_moved_the_worker_stops_before_it_buys_anything(
    journal, market_block, monkeypatch
):
    """The task's own variable releases it to the replacement, which the plan never
    approved: nothing is asked, booked or written."""
    assert resolve_model(worker.TASK, today=worker.datetime.now(timezone.utc).date()) == worker.MODEL
    monkeypatch.setenv(MODEL_VARIABLE, REPLACEMENT_MODEL)
    assert resolve_model(worker.TASK) == REPLACEMENT_MODEL != worker.MODEL
    with pytest.raises(worker.PilotStopped, match="differ from the approved plan"):
        worker.preflight({})

    report = await market_block.run(1, 2)

    assert market_block.calls == Counter()
    assert [(f["id"], f["error"], f["reason"]) for f in report["failures"]] == [
        (market_id, "PilotStopped", "the resolved CU model differs from the pinned model") for market_id in (1, 2)
    ]
    assert report["completed"] == [] and report["counts"] == {} and report["next_index"] == 0
    assert report["actual_usd"] == report["held_usd"] == report["retained_usd"] == 0.0
    assert report["in_flight"] == report["uncertain"] == 0
    assert journal.undo == {}


async def test_the_approved_model_is_asked_through_its_last_day_and_never_after(
    journal, market_block, approved_launch
):
    """On the shutdown date the hold ends: the task means the replacement, which the plan never approved."""
    approved_launch.day = LAST_SERVED_DAY
    report = await market_block.run(1)
    assert market_block.calls == {1: 1} and report["counts"] == {"written": 1}

    approved_launch.day = LAST_SERVED_DAY + timedelta(days=1)
    report = await market_block.run(2)
    assert market_block.calls == {1: 1}
    assert [(f["id"], f["error"]) for f in report["failures"]] == [(2, "PilotStopped")]
    assert 2 not in journal.undo


@pytest.mark.parametrize("timeouts", [1, 2])
async def test_model_timeout_books_each_attempt_and_retries_once(
    journal, market_block, timeouts
):
    market_block.timeouts[1] = timeouts

    report = await market_block.run(1, 2, 3, 4, 5)
    repeat = await market_block.run(1, 2, 3, 4, 5)

    assert market_block.calls == {1: 2, 2: 1, 3: 1, 4: 1, 5: 1}
    assert report["next_index"] == repeat["next_index"] == 5
    assert report["failures"] == []
    assert report["in_flight"] == report["uncertain"] == 0
    holds = [
        entry.payload["reserved_micros"]
        for identity, entry in journal.entries.items()
        if identity.startswith(f"{budget.attempt_identity(1)}:retained:")
    ]
    assert len(holds) == timeouts
    assert report["retained_usd"] == sum(holds) / 1_000_000
    assert report["actual_usd"] == repeat["actual_usd"]
    if timeouts == 2:
        assert report["counts"] == {"left_out": 1, "written": 4}
        assert (
            report["left_out"]
            == repeat["left_out"]
            == [
                {"id": 1, "reason": "model API timed out"},
            ]
        )
    else:
        assert report["counts"] == {"written": 5}
        assert report["left_out"] == []


async def test_spend_journal_lock_retries_the_saved_answer_and_continues(
    journal, market_block, monkeypatch
):
    original_settle = budget.settle
    attempts = 0

    class LockTimeout(Exception):
        sqlstate = "55P03"

    async def locked_settle(db, **kwargs):
        nonlocal attempts
        if kwargs["reservation"].market_id == 1:
            attempts += 1
            if attempts <= 6:
                raise DBAPIError("lock spend row", {}, LockTimeout())
        return await original_settle(db, **kwargs)

    monkeypatch.setattr(budget, "settle", locked_settle)

    report = await market_block.run(1, 2, 3, 4, 5)
    repeat = await market_block.run(1, 2, 3, 4, 5)

    assert attempts == 7
    assert market_block.calls == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}
    assert report["next_index"] == repeat["next_index"] == 5
    assert report["counts"] == {"left_out": 1, "written": 4}
    assert (
        report["left_out"]
        == repeat["left_out"]
        == [
            {"id": 1, "reason": "spend journal lock timed out"},
        ]
    )
    assert report["actual_usd"] == repeat["actual_usd"] == 0.0005
    assert report["in_flight"] == report["uncertain"] == 0
    saved = await budget.read_attempt(journal.session, 1)
    assert saved["content"] == '{"topic":"weather"}'


async def test_changed_paid_input_retries_the_read_and_lists_the_market(
    journal, market_block
):
    market_block.titles[1] = "1: New title"
    db = journal.session
    await budget.initialize(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        model=worker.MODEL,
        pilot_sha256=frozen.PILOT_SHA256,
    )
    prior = budget.Reservation(
        1, _today(), worker.MODEL, hashlib.sha256(b"1: Old title").hexdigest(), 500
    )
    await budget.reserve(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        reservation=prior,
        shared_daily_micros=10_000_000,
    )
    await budget.settle(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        reservation=prior,
        actual_micros=100,
        content='{"topic":"weather"}',
    )

    report = await market_block.run(1, 2, 3, 4, 5)

    assert market_block.reads[1] == 2
    assert market_block.calls == {2: 1, 3: 1, 4: 1, 5: 1}
    assert report["next_index"] == 5
    assert report["left_out"] == [
        {"id": 1, "reason": "input changed after a paid call for 1"}
    ]
    assert report["actual_usd"] == 0.0005
    assert 1 not in journal.undo


@pytest.mark.parametrize(
    ("prior_new_left_outs", "first_unprocessed", "pause"),
    [
        (0, 6, "five consecutive market failures"),
        (9, 2, "ten markets left out"),
    ],
)
async def test_block_does_not_start_a_market_beyond_the_failure_limit(
    market_block, monkeypatch, prior_new_left_outs, first_unprocessed, pause
):
    attempts = Counter()

    async def changed(_engine, _client, _payload, market_id, *_args):
        attempts[market_id] += 1
        raise worker.PaidInputChanged("input changed after a paid call")

    monkeypatch.setattr(worker, "process_market", changed)
    report = await market_block.run(
        *range(1, 8), initial_new_left_out_count=prior_new_left_outs
    )

    assert attempts == {mid: 2 for mid in range(1, first_unprocessed)}
    assert report["next_index"] == first_unprocessed - 1
    assert report["pause"] == pause
    assert len(report["left_out"]) == first_unprocessed - 1


async def test_timeout_retry_respects_the_all_in_limit(
    journal, market_block, monkeypatch
):
    db = journal.session
    await budget.initialize(
        db,
        manifest_sha256=frozen.ROSTER_SHA256,
        model=worker.MODEL,
        pilot_sha256=frozen.PILOT_SHA256,
    )
    ledger = journal.entries[budget.BUDGET_ID].payload
    ledger["held_micros"] = ledger["spent_micros"] = budget.RUN_LIMIT_MICROS - 1000
    monkeypatch.setattr(worker, "cost_upper_bound_usd", lambda *_args: 0.001)
    market_block.timeouts[1] = 1

    report = await market_block.run(1)

    assert market_block.calls == {1: 1}
    assert report["next_index"] == 0
    assert report["pause"] == "coverage run budget exhausted"
    assert report["left_out"] == []
    assert report["in_flight"] == report["uncertain"] == 0


@pytest.mark.parametrize(
    ("count", "reserved_micros", "reason"),
    [
        (4, 1000, "more than three reservations are uncertain"),
        (3, 340_000, "unreconciled reservations total more than"),
    ],
)
async def test_stopped_worker_recovery_respects_reservation_limits(
    journal, count, reserved_micros, reason
):
    db = journal.session
    await budget.initialize(
        db, manifest_sha256=frozen.ROSTER_SHA256, model=worker.MODEL
    )
    reservations = [
        budget.Reservation(mid, _today(), worker.MODEL, "b" * 64, reserved_micros)
        for mid in range(1, count + 1)
    ]
    for item in reservations:
        await budget.reserve(
            db,
            manifest_sha256=frozen.ROSTER_SHA256,
            reservation=item,
            shared_daily_micros=10_000_000,
        )
    for item in reservations:
        await budget.settle(
            db,
            manifest_sha256=frozen.ROSTER_SHA256,
            reservation=item,
            actual_micros=None,
        )

    with pytest.raises(budget.CoverageBudgetStopped, match=reason):
        await budget.recover_stopped_attempts(
            db,
            manifest_sha256=frozen.ROSTER_SHA256,
            market_ids=[item.market_id for item in reservations],
        )

    totals = journal.entries[budget.BUDGET_ID].payload
    assert (totals["uncertain"], totals["spent_micros"]) == (count, 0)


@pytest.mark.parametrize("operation", ["read", "write"])
@pytest.mark.parametrize("timeouts", [1, 2])
async def test_market_statement_timeout_retries_once(
    journal, market_block, monkeypatch, operation, timeouts
):
    class StatementTimeout(Exception):
        sqlstate = "57014"

    attempts = 0
    original = worker.read_market if operation == "read" else store.write_profile

    async def slow_operation(context, market_id, *args, **kwargs):
        nonlocal attempts
        if market_id == 1:
            attempts += 1
            if attempts <= timeouts:
                raise DBAPIError("market statement", {}, StatementTimeout())
        return await original(context, market_id, *args, **kwargs)

    if operation == "read":
        monkeypatch.setattr(worker, "read_market", slow_operation)
    else:
        monkeypatch.setattr(store, "write_profile", slow_operation)

    report = await market_block.run(1, 2, 3, 4, 5)

    assert attempts == 2
    assert report["next_index"] == 5
    assert report["failures"] == []
    assert market_block.calls[5] == 1
    assert market_block.calls[1] == (0 if operation == "read" and timeouts == 2 else 1)
    assert report["in_flight"] == report["uncertain"] == 0
    if timeouts == 1:
        assert report["left_out"] == []
        assert report["counts"] == {"written": 5}
    else:
        assert report["left_out"] == [
            {"id": 1, "reason": f"market {operation} statement timed out"}
        ]
        assert report["counts"] == {"left_out": 1, "written": 4}
        assert 1 not in journal.undo


async def test_saved_failed_market_has_one_attempt_in_the_new_launch(
    market_block, monkeypatch
):
    class StatementTimeout(Exception):
        sqlstate = "57014"

    original = worker.read_market
    attempts = 0

    async def slow_read(engine, market_id):
        nonlocal attempts
        if market_id == 1:
            attempts += 1
            raise DBAPIError("market read", {}, StatementTimeout())
        return await original(engine, market_id)

    monkeypatch.setattr(worker, "read_market", slow_read)
    report = await market_block.run(1, 2, retry_once_ids=[1])

    assert attempts == 1
    assert market_block.calls == {2: 1}
    assert report["next_index"] == 2
    assert report["left_out"] == [
        {"id": 1, "reason": "market read statement timed out"}
    ]


def test_plain_text_launch_uses_the_frozen_roster_and_saved_retry():
    block, roster = worker.parse_launch(["--start", "3020", "--left-out", "182"], None)

    assert roster is not None
    assert len(roster["roster_ids"]) == 51668
    assert len(set(roster["roster_ids"])) == 51668
    assert (block["start"], block["end"]) == (3020, 4000)
    assert block["roster_ids"] == roster["roster_ids"][3000:4000]
    assert frozen.approved_block(3020, 4000, block["roster_ids"])
    assert block["use_elevated_cap"] is True
    assert block["left_out_ids"] == [182]
    assert block["retry_once_ids"] == [108481]
    assert block["sample_cutoff"] == (
        "09b7d2fb9635b0477d5db1b1ed5571b2b4999037b03bd28b93a53bde91b27463"
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["--start", "3020", "--left-out", "9999999999999"],
        ["--start", "51668"],
        ["--market-ids", "9999999999999"],
        ["--market-ids", "182", "182"],
        ["--market-ids", "182", "--left-out", "108481"],
    ],
)
def test_plain_text_launch_rejects_values_outside_the_frozen_roster(argv):
    with pytest.raises(SystemExit) as refusal:
        worker.parse_launch(argv, None)
    assert refusal.value.code == 2


def block_report(payload, *, skip=None, pause=None, cursor=None, prior_new_left_outs=0):
    start = payload["start"]
    cursor = payload["end"] if cursor is None else cursor
    offset = start % frozen.BLOCK_SIZE
    ids = payload["roster_ids"][offset : offset + cursor - start]
    completed = [[mid, "left_out" if mid == skip else "written"] for mid in ids]
    return {
        "next_index": cursor,
        "completed": completed,
        "pause": pause,
        "counts": dict(Counter(status for _, status in completed)),
        "failures": [],
        "left_out": (
            [{"id": skip, "reason": "test timeout"}] if skip is not None else []
        ),
        "consecutive_failures": int(skip is not None),
        "new_left_out_count": prior_new_left_outs + int(skip is not None),
        "actual_usd": 0.75,
        "held_usd": 0.75,
        "in_flight": 0,
        "uncertain": 0,
        "examples": [],
    }


async def lock_is_held():
    return True


async def test_one_launch_verifies_blocks_and_carries_forward_skips(
    monkeypatch, capsys
):
    first, roster = worker.parse_launch(["--start", "50000", "--left-out", "182"], None)
    skipped = first["roster_ids"][-1]
    calls = []
    monkeypatch.setattr(worker, "monotonic", lambda: 0)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)

    async def run_block(payload, _engine, _client, **kwargs):
        calls.append((payload, kwargs))
        return block_report(
            payload,
            skip=skipped if len(calls) == 1 else None,
            prior_new_left_outs=kwargs["initial_new_left_out_count"],
        )

    monkeypatch.setattr(worker, "run_chunk", run_block)
    report = await worker.run_roster(
        first, roster, object(), object(), stop_at=10, verify_lock=lock_is_held
    )

    assert [(p["start"], p["end"]) for p, _ in calls] == [
        (50000, 51000),
        (51000, 51668),
    ]
    assert calls[1][0]["left_out_ids"] == [182]
    assert calls[1][1] == {
        "stop_at": 10,
        "initial_failure_streak": 1,
        "initial_new_left_out_count": 1,
        "launch_id": calls[0][1]["launch_id"],
        "report_progress": False,
    }
    assert report["next_index"] == 51668
    assert report["counts"] == {"written": 1667, "left_out": 1}
    assert report["left_out"] == [{"id": skipped, "reason": "test timeout"}]
    assert report["rows_reported"] == 1668
    lines = capsys.readouterr().out.splitlines()
    progress = [
        json.loads(line.split(" ", 1)[1])
        for line in lines
        if line.startswith("COVERAGE_PROGRESS ")
    ]
    assert len(progress) == 1 and progress[0]["cursor"] == 51000
    assert progress[0]["all_in_usd"] == 1.227413
    rows = [
        json.loads(line.split(" ", 1)[1])
        for line in lines
        if line.startswith("CU1809_WRITER_ROWS ")
    ]
    assert [row["start"] for row in rows] == list(range(0, 1668, 100))


async def test_runner_rejects_a_changed_later_block(monkeypatch):
    first, roster = worker.parse_launch(["--start", "50000"], None)
    starts = []
    monkeypatch.setattr(worker, "monotonic", lambda: 0)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)

    async def run_block(payload, _engine, _client, **_kwargs):
        starts.append(payload["start"])
        roster["roster_ids"][51000] = 100000000000
        return block_report(payload)

    monkeypatch.setattr(worker, "run_chunk", run_block)
    with pytest.raises(worker.PilotStopped, match="frozen coverage roster"):
        await worker.run_roster(
            first, roster, object(), object(), stop_at=10, verify_lock=lock_is_held
        )
    assert starts == [50000]


@pytest.mark.parametrize("pause", [None, "coverage daily budget exhausted"])
async def test_whole_roster_stops_at_deadline_or_money_pause(monkeypatch, pause):
    first, roster = worker.parse_launch(["--start", "50000"], None)
    starts = []
    monkeypatch.setattr(worker, "monotonic", lambda: 11)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)

    async def run_block(payload, _engine, _client, **_kwargs):
        starts.append(payload["start"])
        return block_report(payload, pause=pause, cursor=50000 if pause else None)

    monkeypatch.setattr(worker, "run_chunk", run_block)
    report = await worker.run_roster(
        first, roster, object(), object(), stop_at=10, verify_lock=lock_is_held
    )

    assert starts == [50000]
    assert report["pause"] == (pause or "23-hour time limit")
    assert report["next_index"] == (50000 if pause else 51000)


async def test_time_limit_releases_reservation_before_sending(
    journal, market_block, monkeypatch
):
    assert worker.ROSTER_SECONDS == 23 * 60 * 60
    t = 0
    original = budget.reserve

    async def reserve(db, **kwargs):
        nonlocal t
        await original(db, **kwargs)
        t = 11

    monkeypatch.setattr(budget, "reserve", reserve)
    monkeypatch.setattr(worker, "monotonic", lambda: t)
    payload = {
        "manifest_sha256": frozen.ROSTER_SHA256,
        "pilot_sha256": frozen.PILOT_SHA256,
        "model": worker.MODEL,
        "start": 0,
        "end": 1,
        "roster_ids": [1],
        "sample_seed": "fixture",
        "sample_cutoff": None,
        "excluded_sample_ids": [],
    }
    report = await worker.run_chunk(payload, object(), object(), stop_at=10)

    assert market_block.calls == {}
    assert report["next_index"] == 0
    assert report["pause"] == "23-hour time limit"
    assert report["actual_usd"] == report["held_usd"] == 0
    assert report["in_flight"] == report["uncertain"] == 0


async def test_halfway_progress_includes_market_and_reason(monkeypatch, capsys):
    first, roster = worker.parse_launch(["--start", "25830", "--left-out", "182"], None)
    skipped = roster["roster_ids"][25833]
    monkeypatch.setattr(worker, "monotonic", lambda: 0)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)

    async def run_block(payload, _engine, _client, **_kwargs):
        return block_report(payload, skip=skipped)

    async def stop_after_this_block():
        return False

    monkeypatch.setattr(worker, "run_chunk", run_block)
    report = await worker.run_roster(
        first, roster, object(), object(), stop_at=10, verify_lock=stop_after_this_block
    )

    assert first["end"] == report["next_index"] == 25834
    assert len(first["roster_ids"]) == 1000
    assert report["pause"] == "coverage worker lock connection changed"
    progress = [
        json.loads(line.split(" ", 1)[1])
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("COVERAGE_PROGRESS ")
    ]
    assert len(progress) == 1
    assert progress[0]["cursor"] == 25834
    assert progress[0]["left_out_ids"] == sorted([182, skipped])
    assert progress[0]["left_out"] == [{"id": skipped, "reason": "test timeout"}]


@pytest.mark.parametrize("unsettled", ["in_flight", "uncertain"])
async def test_unsettled_spend_blocks_the_next_roster_block(monkeypatch, unsettled):
    first, roster = worker.parse_launch(["--start", "50000"], None)
    starts = []
    monkeypatch.setattr(worker, "monotonic", lambda: 0)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)

    async def run_block(payload, _engine, _client, **_kwargs):
        starts.append(payload["start"])
        return block_report(payload) | {unsettled: 1}

    monkeypatch.setattr(worker, "run_chunk", run_block)
    report = await worker.run_roster(
        first, roster, object(), object(), stop_at=10, verify_lock=lock_is_held
    )

    assert starts == [50000]
    assert report["next_index"] == 51000
    assert report[unsettled] == 1


async def test_later_block_writes_only_sample_candidates_with_source(
    market_block, monkeypatch
):
    roster = {
        "roster_ids": [5, 6, 1, 2, 3, 4],
        "sample_seed": "fixture",
        "excluded_sample_ids": list(range(101, 151)),
        "sample_ids_at_resume": [5, 6],
        "resume_cursor": 2,
        "failed_ids_at_resume": [],
    }
    block_hashes = tuple(
        hashlib.sha256(f"{first}\n{second}\n".encode()).hexdigest()
        for first, second in [(5, 6), (1, 2), (3, 4)]
    )
    monkeypatch.setattr(frozen, "BASELINE_COUNT", 6)
    monkeypatch.setattr(frozen, "BLOCK_SIZE", 2)
    monkeypatch.setattr(frozen, "BLOCK_SHA256", block_hashes)
    monkeypatch.setattr(worker, "BASELINE_COUNT", 6)
    monkeypatch.setattr(worker, "BLOCK_SIZE", 2)
    monkeypatch.setattr(worker, "SAMPLE_SIZE", 2)
    monkeypatch.setattr(worker, "monotonic", lambda: 0)
    monkeypatch.setattr(worker, "require_approved_source", lambda: None)
    ranks = {1: "10", 2: "90", 3: "30", 4: "05", 5: "20", 6: "40"}
    monkeypatch.setattr(
        worker, "sample_rank", lambda _seed, market_id: ranks[market_id]
    )

    sources = {}
    write_profile = store.write_profile

    async def capture_source(db, market_id, **kwargs):
        sources[market_id] = kwargs["pilot_source"]
        return await write_profile(db, market_id, **kwargs)

    cutoffs = []
    run_chunk = worker.run_chunk

    async def record_cutoff(payload, engine, client, **kwargs):
        cutoffs.append(payload["sample_cutoff"])
        return await run_chunk(payload, engine, client, **kwargs)

    monkeypatch.setattr(store, "write_profile", capture_source)
    monkeypatch.setattr(worker, "run_chunk", record_cutoff)
    first = worker.roster_block(roster, 2, [], "40")
    report = await worker.run_roster(
        first, roster, object(), object(), stop_at=10, verify_lock=lock_is_held
    )

    assert cutoffs == ["40", "20"]
    assert report["counts"] == {"written": 4}
    assert sources == {1: {}, 2: None, 3: None, 4: {}}


def test_bundled_roster_checksum_refuses_a_changed_byte(tmp_path, monkeypatch):
    original = Path(frozen.__file__).with_name("frozen_roster.json").read_bytes()
    prefix = b'"sample_seed": "'
    index = original.index(prefix) + len(prefix)
    byte = b"0" if original[index : index + 1] != b"0" else b"1"
    changed = original[:index] + byte + original[index + 1 :]
    assert json.loads(changed)["roster_ids"] == json.loads(original)["roster_ids"]
    (tmp_path / "frozen_roster.json").write_bytes(changed)
    monkeypatch.setattr(frozen, "__file__", str(tmp_path / "frozen.py"))

    with pytest.raises(ValueError, match="bundled coverage roster checksum differs"):
        frozen.load_roster()


async def test_left_out_market_is_skipped_before_it_is_read(market_block):
    report = await market_block.run(1, 2, left_out_ids=[1])

    assert market_block.reads == {2: 1}
    assert market_block.calls == {2: 1}
    assert report["left_out"] == [{"id": 1, "reason": "previously left out"}]
