"""Regression tests for #14845: avoid second 2M-row roster scan and cap rebuild timeout."""

from __future__ import annotations

import ast
import inspect
import textwrap
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tasks import calibration_main_build as cmb
from app.tasks import precompute_calibration as pc
from app.utils.calibration_phase_ledger import derive_plan
from app.utils.calibration_staged_futures import (
    decode_staged_cursor_detailed,
    generation_fingerprint,
    new_staged_cursor,
    plan_units,
    stamp_served_at,
)

VERSION = "q14845"
INPUT_FP = "a" * 32
OWNER = "worker-test:14845"


def _roster(n: int) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(market_id=i, source="kalshi", vm_id=f"vm-{i}", is_grouped=False)
        for i in range(1, n + 1)
    ]


def _population_row(*, bucket_idx: int = 1, n: int = 3, winners: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        bucket_idx=bucket_idx,
        source="kalshi",
        category="sports",
        price_moved=False,
        is_nonexclusive_bundle=False,
        n=n,
        winners=winners,
        sum_prob=1.5,
        sum_sq_err=0.25,
        avg_prob=0.5,
        published_questions=n,
        representative_tie_broken=0,
    )


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeDB:
    def __init__(self, roster, *, raise_timeout_on_roster: bool = False):
        self.roster = roster
        self.raise_timeout_on_roster = raise_timeout_on_roster
        self.roster_reads = 0
        self.unit_reads = 0
        self.statement_timeouts_ms: list[int] = []

    async def commit(self):
        return None

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "SET LOCAL statement_timeout" in sql:
            self.statement_timeouts_ms.append(int(sql.split("=")[-1].strip()))
            return _FakeResult([])
        if params is None:
            self.roster_reads += 1
            if self.raise_timeout_on_roster:
                raise RuntimeError("canceling statement due to statement timeout")
            return _FakeResult(self.roster)
        self.unit_reads += 1
        return _FakeResult([_population_row()])


def _make_phase_runner(*, total_budget_ms: int = 200_000) -> cmb.PhaseRunner:
    plan = derive_plan({})
    runner = cmb.PhaseRunner(
        plan=plan,
        checkpoint=cmb.new_main_checkpoint(
            version=VERSION, fingerprint=INPUT_FP, owner=OWNER, generation=1
        ),
        checkpoint_action="fresh",
        population_version=VERSION,
        owner=OWNER,
        generation=1,
        fingerprint=INPUT_FP,
    )
    runner.ledger.remaining_ms = lambda *, elapsed_ms=0: max(0, total_budget_ms - elapsed_ms)
    runner.tag_session = AsyncMock(return_value={})
    runner.tag_rebuild_session = AsyncMock(return_value={})
    runner.apply_unit_statement_timeout = AsyncMock(return_value=50_000)
    runner.commit = AsyncMock(return_value=None)
    return runner


async def _install_cursor_store(monkeypatch, roster: list[SimpleNamespace], *, bank_fraction: float):
    chunks = plan_units(roster, buckets=cmb.STAGED_FUTURES_BUCKETS)
    gen_fp = generation_fingerprint(roster)
    init_cursor = new_staged_cursor(
        population_version=VERSION,
        input_fingerprint=pc.staged_unit_fingerprint(),
        generation_fingerprint=gen_fp,
        owner=OWNER,
        generation=1,
    )
    store: dict[str, object] = {"cursor": init_cursor.as_payload()}

    async def fake_load(**kwargs):
        return decode_staged_cursor_detailed(
            store["cursor"],
            expected_population_version=kwargs["population_version"],
            expected_input_fingerprint=kwargs["input_fingerprint"],
            expected_generation_fingerprint=kwargs["generation_fingerprint"],
            owner=kwargs["owner"],
            generation=kwargs["generation"],
            now=0.0,
        )

    async def fake_save(cursor, *, terminal, banks_a_unit=True):
        store["cursor"] = stamp_served_at(cursor, now=1_700_000_000.0).as_payload()
        return True

    monkeypatch.setattr(cmb, "load_staged_cursor", fake_load)
    monkeypatch.setattr(cmb, "save_staged_cursor", fake_save)
    monkeypatch.setattr(cmb, "staged_lease", lambda: 0.0)
    monkeypatch.setattr(pc, "_futures_generation_sql", lambda: "SELECT 1")

    # Seed a real complete served bank, then bank `keep_n` units via rebuild_only=True.
    seed_runner = _make_phase_runner(total_budget_ms=1_000_000)
    await pc._run_staged_futures(_FakeDB(roster), seed_runner, lambda frozen: "SELECT 2")
    assert isinstance(store["cursor"], dict) and store["cursor"]["served_units"]
    keep_n = max(1, int(len(chunks) * bank_fraction))
    partial_db = _FakeDB(roster)
    partial_runner = _make_phase_runner(total_budget_ms=1_000_000)
    partial_runner.ledger.remaining_ms = lambda *, elapsed_ms=0: (
        100_000 if partial_db.unit_reads < keep_n else 0
    )
    await pc._run_staged_futures(
        partial_db, partial_runner, lambda frozen: "SELECT 2", rebuild_only=True
    )
    partial_cursor, *_ = await fake_load(
        population_version=VERSION,
        input_fingerprint=pc.staged_unit_fingerprint(),
        generation_fingerprint=gen_fp,
        owner=OWNER,
        generation=1,
    )
    assert partial_cursor.served_covers(chunks)
    assert not partial_cursor.covers(chunks)
    return chunks, partial_cursor, store


def _install_rebuild_session(monkeypatch, db: _FakeDB):
    @asynccontextmanager
    async def _session_ctx():
        yield db

    monkeypatch.setattr("app.tasks.base.get_task_session", _session_ctx)
    monkeypatch.setattr("app.tasks.task_checkpoint.try_acquire_overlap_lock", AsyncMock(return_value=True))
    monkeypatch.setattr("app.tasks.task_checkpoint.release_overlap_lock", AsyncMock(return_value=None))


@pytest.mark.asyncio
async def test_defer_rebuild_stashes_only_unbanked_markets_and_skips_second_roster_read(monkeypatch):
    """When defer_rebuild=True and unbanked markets <= cap, rebuild skips _read_futures_roster."""
    roster = _roster(80)
    chunks, partial_cursor, _store = await _install_cursor_store(monkeypatch, roster, bank_fraction=0.75)
    unbanked_mids = {
        int(mid) for ch in chunks if not partial_cursor.has(ch.key) for mid in ch.market_ids
    }
    assert 0 < len(unbanked_mids) < len(roster)

    runner = _make_phase_runner(total_budget_ms=150_000)
    db_pub = _FakeDB(roster)
    merged = await pc._run_staged_futures(db_pub, runner, lambda frozen: "SELECT 2")

    assert merged is not None
    assert db_pub.roster_reads == 1
    assert db_pub.unit_reads == 0
    assert runner.rebuild_deferred is True
    assert runner._deferred_rebuild_plan is not None
    _gen, _stashed_chunks, stashed_assign = runner._deferred_rebuild_plan
    assert set(stashed_assign) == unbanked_mids

    db_reb = _FakeDB(roster)
    _install_rebuild_session(monkeypatch, db_reb)
    result = await pc._run_deferred_rebuild(runner)

    assert result["status"] == "ran"
    assert db_reb.roster_reads == 0
    assert db_reb.unit_reads == sum(1 for ch in chunks if not partial_cursor.has(ch.key))
    assert runner.take_deferred_rebuild_plan() is None
    assert runner.ledger.stages.get("staged:rebuild_units_this_beat") == db_reb.unit_reads


@pytest.mark.asyncio
async def test_deferred_rebuild_caps_statement_timeout_to_window_ms_when_falling_back(monkeypatch):
    """Fallback roster reads arm statement_timeout <= window_ms rather than 1,500,000 ms."""
    roster = _roster(60)
    _chunks, _partial_cursor, _store = await _install_cursor_store(monkeypatch, roster, bank_fraction=0.5)
    monkeypatch.setattr(cmb, "DEFERRED_HANDOFF_MAX_MARKETS", 1)

    runner = _make_phase_runner(total_budget_ms=42_500)
    db_pub = _FakeDB(roster)
    await pc._run_staged_futures(db_pub, runner, lambda frozen: "SELECT 2")
    assert runner.rebuild_deferred is True
    assert runner._deferred_rebuild_plan is None

    db_reb = _FakeDB(roster)
    _install_rebuild_session(monkeypatch, db_reb)
    result = await pc._run_deferred_rebuild(runner)

    assert result["status"] == "ran"
    assert db_reb.roster_reads == 1
    assert db_reb.statement_timeouts_ms
    assert max(db_reb.statement_timeouts_ms) <= 42_500


@pytest.mark.asyncio
async def test_deferred_rebuild_records_statement_timeout_as_interrupted_and_clears_plan(monkeypatch):
    """A statement_timeout inside fallback rebuild records interruption (never error) and clears stash."""
    roster = _roster(60)
    _chunks, _partial_cursor, _store = await _install_cursor_store(monkeypatch, roster, bank_fraction=0.5)
    monkeypatch.setattr(cmb, "DEFERRED_HANDOFF_MAX_MARKETS", 1)

    runner = _make_phase_runner(total_budget_ms=10_000)
    db_pub = _FakeDB(roster)
    await pc._run_staged_futures(db_pub, runner, lambda frozen: "SELECT 2")
    assert runner._deferred_rebuild_plan is None

    db_reb = _FakeDB(roster, raise_timeout_on_roster=True)
    _install_rebuild_session(monkeypatch, db_reb)
    result = await pc._run_deferred_rebuild(runner)

    assert result["status"] == "interrupted"
    assert "staged:rebuild_stop:interrupted" in runner.ledger.stages
    assert runner.ledger.stages.get("staged:rebuild_interrupted") == 1
    assert "staged:rebuild_error" not in runner.ledger.stages

    # Verify early no-window exit also clears any stashed plan via finally.
    no_win_runner = _make_phase_runner(total_budget_ms=0)
    no_win_runner.defer_rebuild()
    no_win_runner.stash_deferred_rebuild_plan("dummy", [], {1: ("vm-1", False)})
    no_win_res = await pc._run_deferred_rebuild(no_win_runner)
    assert no_win_res["status"] == "no_window"
    assert no_win_runner.take_deferred_rebuild_plan() is None


def test_assignment_and_planned_order_deleted_before_finalize():
    """Stage 2 assignment map and planned_order must be released before staged:finalize."""
    fn = ast.parse(textwrap.dedent(inspect.getsource(pc._run_staged_futures))).body[0]
    del_lines: dict[str, list[int]] = {"assignment": [], "planned_order": []}
    for node in ast.walk(fn):
        if isinstance(node, ast.Delete):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in del_lines:
                    del_lines[target.id].append(node.lineno)

    finalize_lines = [
        node.lineno
        for node in ast.walk(fn)
        if isinstance(node, ast.Constant) and node.value == "staged:finalize"
    ]
    assert finalize_lines, "staged:finalize marker missing"
    finalize_line = finalize_lines[0]
    for name in ("assignment", "planned_order"):
        assert del_lines[name], f"expected `del {name}` in _run_staged_futures"
        assert min(del_lines[name]) < finalize_line
        late_uses = [
            node.lineno
            for node in ast.walk(fn)
            if isinstance(node, ast.Name) and node.id == name and node.lineno > min(del_lines[name])
        ]
        assert late_uses == [], f"{name} referenced after del at {late_uses}"


@pytest.mark.asyncio
async def test_assignment_covers_post_promotion_trailing_deferred_slot_while_skipping_earlier_banked_slots(
    monkeypatch,
):
    """Trailing banked/deferred slots after last unbanked unit survive mid-loop promote_if_complete (#14845)."""
    from app.utils.calibration_staged_futures import (
        attempt_order,
        advance,
        note_unit_cancelled,
        retain_planned_units,
        slot_ref,
        unit_key,
    )

    roster = _roster(80)
    chunks = plan_units(roster, buckets=8)
    assert len(chunks) >= 4
    gen_digest = generation_fingerprint(roster)

    # First mark one chunk as cancelled once so attempt_order places it LAST, after
    # an unbanked chunk. Bank all chunks except `unbanked_chunk`.
    deferred_chunk = chunks[0]
    unbanked_chunk = chunks[-1]
    assert deferred_chunk.key != unbanked_chunk.key

    cursor = new_staged_cursor(
        population_version=VERSION,
        input_fingerprint=pc.staged_unit_fingerprint(),
        generation_fingerprint=gen_digest,
        owner=OWNER,
        generation=1,
    )
    cursor, _dropped = retain_planned_units(cursor, chunks)
    cursor = note_unit_cancelled(cursor, slot_ref(deferred_chunk))
    for ch in chunks:
        if ch.key != unbanked_chunk.key:
            cursor = advance(
                cursor,
                ch.key,
                [_population_row()],
                owner=OWNER,
                lease_expires_at=0.0,
            )

    order = attempt_order(chunks, cursor)
    assert order[-1].key == deferred_chunk.key
    assert not cursor.has(unbanked_chunk.key)
    assert cursor.has(deferred_chunk.key)

    runner = _make_phase_runner(total_budget_ms=1_200_000)
    saved_cursors = []

    async def _fake_load(**_kwargs):
        return cursor, "resume", "resumable"

    async def _fake_save(cur, *, terminal="partial", banks_a_unit=True):
        saved_cursors.append(cur)
        return True

    monkeypatch.setattr(cmb, "load_staged_cursor", _fake_load)
    monkeypatch.setattr(cmb, "save_staged_cursor", _fake_save)
    monkeypatch.setattr(cmb, "STAGED_FUTURES_BUCKETS", 8)
    monkeypatch.setattr(cmb, "staged_lease", lambda: 0.0)
    monkeypatch.setattr(pc, "_futures_generation_sql", lambda: "SELECT 1")

    db = _FakeDB(roster)
    await pc._run_staged_futures(db, runner, lambda frozen: "SELECT 1")
    # Unbanked chunk finished -> promote_if_complete emptied committed_units ->
    # trailing deferred_chunk ran next in the same loop without KeyError!
    assert db.unit_reads >= 2
    assert saved_cursors
    assert unit_key(deferred_chunk.key) in saved_cursors[-1].committed_units


@pytest.mark.asyncio
async def test_missing_assignment_records_named_stage_and_continues_other_units(monkeypatch):
    """If a unit somehow lacks an assignment entry, record a named stage and continue (#14845)."""
    roster = _roster(40)
    chunks, partial_cursor, _store = await _install_cursor_store(
        monkeypatch, roster, bank_fraction=0.25
    )
    unbanked = [ch for ch in chunks if not partial_cursor.has(ch.key)]
    assert len(unbanked) >= 2

    broken_chunk = unbanked[0]
    healthy_chunk = unbanked[1]
    drop_mid = broken_chunk.market_ids[0]
    incomplete_assignment = {
        int(row.market_id): (str(row.vm_id), bool(row.is_grouped))
        for row in roster
        if int(row.market_id) != drop_mid
    }

    gen_digest = generation_fingerprint(roster)
    runner = _make_phase_runner(total_budget_ms=1_200_000)
    runner.defer_rebuild()
    runner.stash_deferred_rebuild_plan(gen_digest, chunks, incomplete_assignment)

    db = _FakeDB(roster)
    rows = await pc._run_staged_futures(db, runner, lambda frozen: "SELECT 1", rebuild_only=True)
    # Skipping broken_chunk leaves the generation partial (never KeyError), while
    # recording the named stage and executing all remaining healthy unbanked units.
    assert rows is None
    assert "staged:unit_missing_assignment" in runner.ledger.stages
    assert (
        runner.ledger.stages.get(f"staged:unit_missing_assignment:{broken_chunk.key}")
        == 1
    )
    assert db.unit_reads == len(unbanked) - 1
    assert healthy_chunk.market_ids[0] in incomplete_assignment
