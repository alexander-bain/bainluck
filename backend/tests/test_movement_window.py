"""item 12 / CAL-P159 — `probability_change_24h` must not outlive its window.

## The defect, as the numbers that sized this file

`probability_change_24h` was never a 24-hour change. All four writers store
`new - previous` at write time — a PER-WRITE delta — and nothing recomputed it
over a window, so a row that stops being written keeps serving its last delta
forever while the column's name goes on promising a day.

Measured on production 2026-08-31, before the fix:

  * 2,186,901 outcomes carried a non-null delta; **1,604,840 (73%) had not been
    touched in 24 hours**, and 102,625 of those claimed a swing of >= 10 points.
  * 26,076 of the 31,568 open markets carrying a `max_movement_24h` had no fresh
    outcome at all — their entire "biggest 24h move" came from dead rows.
  * `GET /api/futures/movers?limit=20`, which labels itself `timeframe_hours: 24`:
    **17 of the 20 served rows were older than 24 hours; the oldest was
    2026-07-15, six weeks back.** Alex read one of them on market 109441 as a
    genuine -71.5 point day. That is the ship.

## What this file pins, and what it deliberately does NOT

It pins the WIRING, because the wiring is where every version of this bug has
lived: which stamp is consulted, that the sweep is bounded, that it is ordered
so the visible strip converges first, and that each retirement chunk lands in
ONE transaction with the maxima of exactly its own markets, before the full
recompute releases unrelated-market scan work (#10090 part 2).

It does NOT pin the row-level semantics — "a stale row is cleared, a fresh one
is not, and a market with nothing left goes NULL". Those need real Postgres
(`now() - interval`, `ORDER BY ... LIMIT` inside `IN`, and a `NOT EXISTS`
correlated against a live table), and asserting them against a recording double
would only prove the double agrees with itself. That gate is
`tests/integration/test_movement_window_pg.py`, named in CI's `search-recall`
job. THE TWO FILES ARE A PAIR; neither is sufficient.

⚠️ `backend/tests/test_movement_window.py` was cited by item 12's own filed
diagnosis as already pinning these semantics. **It did not exist.** The claim was
written and read three times before anyone ran `ls`. It exists now.
"""

from __future__ import annotations

import re
from decimal import Decimal
from datetime import datetime, timezone

import pytest

from app.tasks import (
    DATED_BASIS_MIN_AGE_HOURS,
    GRADED_DELTA_BATCH,
    GRADED_RANK_BATCH,
    IMPOSSIBLE_PRIOR_BATCH,
    MOVEMENT_WINDOW_HOURS,
    STALE_DELTA_BATCH,
    STALE_RANK_BATCH,
    UNOBSERVED_PRIOR_BATCH,
    UNOBSERVED_PRIOR_TOLERANCE,
    update_max_movement,
)
from app.utils.futures_highlights import MODERATE_MOVEMENT_THRESHOLD


# ---------------------------------------------------------------------------
# A recording session — it answers nothing, it only remembers what it was asked
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, rowcount: int, ids: list[int] | None = None) -> None:
        self.rowcount = rowcount
        self._ids = list(ids or [])

    def scalar_one(self):
        return self._ids[0]

    def scalars(self):
        return self

    def all(self):
        return list(self._ids)


class QueryCanceledError(Exception):
    """Named as asyncpg names a statement_timeout cancellation."""


class _RecordingSession:
    """Captures the statement stream, in order, with COMMIT as a real event.

    `rowcounts` is consumed in execution order so a test can say "statement A
    matched N rows" and drive the task's own arithmetic from it.
    """

    def __init__(
        self, rowcounts: list[int] | None = None, *, fail_bank: bool = False,
        retired_ids=None, fail_maxima=None,
    ) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.events: list[str] = []
        self._rowcounts = list(rowcounts or [])
        self.fail_bank = fail_bank
        self.retired_ids = list(retired_ids or [[] for _ in range(7)])
        self.retirement_index = 0
        self.retirement_asof = datetime(2026, 10, 9, 5, 30, tzinfo=timezone.utc)
        self.fail_maxima = fail_maxima
        self.core_max_counts = (3, 2)
        self.warm_snapshots = []
        # (position in `events`, params) per transaction lock budget. Kept out
        # of `events`/`calls`/`rowcounts` so the phase-indexed controls below
        # keep reading A..C; its own control pins where it lands.
        self.lock_budgets: list[tuple[int, dict]] = []
        # (position in `events`, params) per retirement idle bound, kept out
        # of band for the lock budget's reason.
        self.idle_budgets: list[tuple[int, dict]] = []
        # (position in `events`, sql, params) per lock-free prepare read
        # (#10090: A4/A7, then A/A2/A5/A6 in part 2), kept out of `events` for
        # the lock budget's reason. Each answers `prepared_ids[label]`, so a
        # control can follow the ids into the locking write. One id each keeps
        # every statement to ONE chunk, so phase-indexed controls read A..A7.
        self.prepares: list[tuple[int, str, dict]] = []
        self.prepared_ids = {
            "A": [11], "A2": [12], "A4": [41, 42], "A5": [15], "A6": [16], "A7": [71],
            # B-5: the full recompute's lock-free candidate read; one id keeps
            # it to ONE chunk, so the phase-indexed controls still read B/C.
            "RECOMPUTE": [21],
        }
        # Relative order of the two out-of-band kinds above.
        self.out_of_band: list[str] = []
        # Every `statement_timeout` value a prepare read set, in order, kept out
        # of band for the lock budget's reason. `resting_statement_timeout` is
        # what `current_setting` answers, so a control can see it restored.
        self.statement_budgets: list[str] = []
        self.resting_statement_timeout = "30min"
        # A prepare label whose read is cancelled by its statement_timeout.
        self.cancel_prepare: str | None = None

    async def execute(self, stmt, params=None):  # noqa: ANN001
        sql = " ".join(str(stmt).split())
        if sql == "SELECT transaction_timestamp()":
            self.out_of_band.append("RETIREMENT CLOCK")
            return _Result(0, [self.retirement_asof])
        if "set_config('idle_in_transaction_session_timeout'" in sql:
            self.idle_budgets.append((len(self.events), params or {}))
            return _Result(0)
        if "set_config('lock_timeout'" in sql:
            self.lock_budgets.append((len(self.events), params or {}))
            self.out_of_band.append("LOCK BUDGET")
            return _Result(0)
        if sql == "SELECT current_setting('statement_timeout')":
            return _Result(0, [self.resting_statement_timeout])
        if "set_config('statement_timeout'" in sql:
            self.statement_budgets.append((params or {})["ms"])
            return _Result(0)
        if "/* movement prepare:" in sql:
            self.prepares.append((len(self.events), sql, params or {}))
            label = re.search(r"movement prepare: (\w+)", sql).group(1)
            if label == self.cancel_prepare:
                raise QueryCanceledError("canceling statement due to statement timeout")
            self.out_of_band.append(f"PREPARE {label}")
            return _Result(0, self.prepared_ids[label])
        self.calls.append((sql, params or {}))
        self.events.append(sql)
        if self.fail_bank and "jsonb_object_agg" in sql:
            raise RuntimeError("bank failed")
        if "SET max_movement_24h" in sql:
            # B-5: the full recompute's chunks name themselves; they are the
            # "full" unit and consume B/C's phase-indexed counts as before.
            targeted = (
                bool((params or {}).get("market_ids"))
                and "movement recompute" not in sql
            )
            unit = ("a7" if self.retirement_index == 7 else "core") if targeted else "full"
            if self.fail_maxima in (unit, f"core@{self.retirement_index}"):
                raise RuntimeError("maxima failed")
            if targeted:
                return _Result(self.core_max_counts["= NULL" in sql])
        rowcount = self._rowcounts.pop(0) if self._rowcounts else 0
        if "WHERE id > :unbank_cursor" in sql:
            return _Result(rowcount, [0, 0, rowcount])
        if sql.startswith("UPDATE futures_outcomes"):
            ids = self.retired_ids[self.retirement_index]
            self.retirement_index += 1
            return _Result(rowcount, ids)
        return _Result(rowcount)

    async def commit(self):
        self.events.append("COMMIT")

    async def rollback(self):
        self.events.append("ROLLBACK")


class _SessionCtx:
    def __init__(self, session: _RecordingSession) -> None:
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def run_task(monkeypatch):
    """Drive the REAL `update_max_movement` body against a recording session.

    Patched at `app.tasks.base` / `app.tasks.futures_movers_warm` because the
    task imports both INSIDE its own body — patching `app.tasks` would miss.
    """

    def _run(
        rowcounts: list[int] | None = None, *, fail_bank: bool = False,
        retired_ids=None, fail_maxima=None, heavy: bool = True,
    ) -> tuple[dict, _RecordingSession]:
        # Counter controls name the established A..A10/B/C phase order.
        # Execute A10 first, then A1-A7/B/C, then the four bank operations.
        # Preserve each control's named phase value across that reorder.
        phase_counts = list(rowcounts or []) + [0] * 14
        order = (11, 0, 1, 2, 3, 4, 5, 6, 12, 13, 7, 8, 9, 10)
        session = _RecordingSession(
            [phase_counts[i] for i in order], fail_bank=fail_bank,
            retired_ids=retired_ids, fail_maxima=fail_maxima,
        )
        _run.last_session = session

        import app.tasks.base as base_mod
        import app.tasks.futures_movers_warm as warm_mod
        import app.tasks.redis_state as redis_state_mod

        monkeypatch.setattr(base_mod, "get_task_session", lambda: _SessionCtx(session))

        async def _fake_warm(_session):
            session.warm_snapshots.append(list(session.events))
            return {"terminal": "ok", "completed": 1}

        monkeypatch.setattr(warm_mod, "warm_futures_movers", _fake_warm)
        for fn_name in (
            "touch_worker_liveness",
            "record_task_started",
            "record_task_label",
            "record_task_success",
            "record_task_incomplete",
            "record_task_failure",
        ):
            monkeypatch.setattr(redis_state_mod, fn_name, lambda *a, **k: None)

        import app.tasks as tasks_mod

        monkeypatch.setattr(tasks_mod, "_load_unbank_cursor", lambda: 0)
        monkeypatch.setattr(tasks_mod, "_save_unbank_cursor", lambda _c: True)

        result = update_max_movement.run(heavy=heavy)
        return result, session

    return _run


def _units(session: _RecordingSession) -> list[list[str]]:
    """The run's transactions in order, each ending at its COMMIT.

    With one prepared id per statement: [0] A10, [1..6] A1-A6, [7] A7,
    [8] the full B/C recompute, [9] dated-basis bank (A8-DG/A9-DG/A8),
    [10] isolated A9 unbank sweep.
    """
    units, current = [], []
    for event in session.events:
        current.append(event)
        if event == "COMMIT":
            units.append(current)
            current = []
    if current:
        units.append(current)
    return units


def _unit_calls(session: _RecordingSession) -> list[list[tuple[str, dict]]]:
    """`_units`, but each statement with its params (COMMITs dropped)."""
    calls = iter(session.calls)
    units, current = [], []
    for event in session.events:
        if event in ("COMMIT", "ROLLBACK"):
            units.append(current)
            current = []
        else:
            current.append(next(calls))
    if current:
        units.append(current)
    return units


def _movement_events(session: _RecordingSession) -> list[str]:
    """A10 commits alone, then A1-A7, recompute, bank (A8*), and A9 (#10090, #14183)."""
    events = session.events
    commits = [i for i, event in enumerate(events) if event == "COMMIT"]
    assert len(commits) == 11, events
    assert commits[0] == 1, events
    assert "unpriced_opening_ids" in events[0], events
    assert "probability_change_24h" not in events[0], events[0]
    assert "rank_change_24h" not in events[0], events[0]
    assert commits[-1] == len(events) - 1, events
    core = events[2:commits[6] + 1]
    assert "jsonb_object_agg" not in " ".join(core), core
    for unit in _units(session)[1:8]:
        # Each A1-A7 transaction is ONE outcome write, then only the maxima of
        # its own markets — never a second retirement.
        assert unit[0].startswith("UPDATE futures_outcomes"), unit
        assert all("SET max_movement_24h" in sql for sql in unit[1:-1]), unit
    return core


def test_opening_sweep_releases_market_locks_before_any_outcome_write(run_task):
    events = _movement_events(run_task()[1])
    assert "UPDATE futures_outcomes" in events[0], events
    assert "unpriced_opening_ids" not in " ".join(events), events


def test_the_core_yields_quote_rows_instead_of_waiting_for_them(run_task):
    """#10090: maintenance never queues behind a quote writer holding outcomes.

    Every outcome target is taken with SKIP LOCKED (a skipped row qualifies
    again next run), and the remaining waits — B/C market rows — are bounded by
    a transaction-local lock budget issued as the FIRST statement of every
    retirement transaction (A1-A7, one each) and of the full recompute, after
    A10 commits and before any outcome lock is taken.
    """
    from app.tasks import MOVEMENT_CORE_LOCK_TIMEOUT_MS

    _, session = run_task()
    core = _movement_events(session)
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    assert session.lock_budgets == [
        (commits[i] + 1, {"ms": f"{MOVEMENT_CORE_LOCK_TIMEOUT_MS}ms"})
        for i in range(10)
    ], session.lock_budgets
    assert MOVEMENT_CORE_LOCK_TIMEOUT_MS < 1000  # under deadlock_timeout

    outcome_writes = [s for s in core if s.startswith("UPDATE futures_outcomes")]
    assert len(outcome_writes) == 6, core
    for sql in outcome_writes:
        lock = "FOR NO KEY UPDATE OF fo SKIP LOCKED" if "futures_outcomes fo" in sql else (
            "FOR NO KEY UPDATE SKIP LOCKED"
        )
        assert f"LIMIT :batch {lock} )" in sql, sql
    # B/C keep their coherent recompute: no market is skipped.
    for sql in core:
        if sql.startswith("UPDATE futures_markets"):
            assert "SKIP LOCKED" not in sql, sql


def test_only_actual_retirement_markets_are_recomputed_before_quote_locks_release(run_task):
    """Each retirement transaction recomputes exactly ITS rows' markets.

    #10090 part 2: A1-A7 commit one transaction each, so the maxima riding a
    commit must be the markets of the rows that commit retired — not the union
    of the run, which would make a transaction wait on markets it never touched.
    """
    ids = [[101, 102], [102], [], [104], [105], [106], [107]]
    result, session = run_task(retired_ids=ids)
    core = _movement_events(session)
    writes = [s for s in core if s.startswith("UPDATE futures_outcomes")]
    assert len(writes) == 6 and all("RETURNING market_id" in s for s in writes)
    # Neither prepared candidates nor a predicted rowcount supplies this set.
    # It is exactly the markets of rows the UPDATE actually kept.
    units = _units(session)[1:8]
    for unit_ids, unit, calls in zip(ids, units, _unit_calls(session)[1:8]):
        targets = [(sql, params) for sql, params in calls if params.get("market_ids")]
        if not unit_ids:
            assert len(unit) == 2, unit  # the write, then its commit
            continue
        assert len(unit) == 4, unit
        aggregate, clear = unit[1:3]
        assert "fo.market_id = ANY(:market_ids) GROUP BY fo.market_id" in aggregate
        assert "fm.id = ANY(:market_ids) AND NOT EXISTS" in clear
        assert all("fm.status IN ('open', 'active')" in sql for sql in (aggregate, clear))
        assert {tuple(p["market_ids"]) for _, p in targets} == {tuple(sorted(set(unit_ids)))}
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    full_scan = session.events[commits[7] + 1:commits[8]]
    assert len(full_scan) == 2
    # B-5: the full recompute is its own marked unit over its candidates.
    assert all("SET max_movement_24h" in sql and "movement recompute" in sql
               for sql in full_scan)
    assert not any("UPDATE futures_outcomes" in sql for sql in full_scan)
    # Six units retired something; each targeted pair answers (3, 2).
    assert result["updated"] == 18 and result["cleared_markets"] == 12


def test_no_retirements_skip_targeted_scan_but_keep_full_market_maintenance(run_task):
    _, session = run_task()
    # B-5: only the full recompute's own marked chunk carries market ids.
    assert not any(
        p.get("market_ids") for sql, p in session.calls
        if "movement recompute" not in sql
    )
    core = _movement_events(session)
    assert not any("SET max_movement_24h" in sql for sql in core)
    full = _max_movement_statements(session)
    assert len(full) == 2 and all("movement recompute" in sql for sql in full)


def test_full_scan_failure_propagates_after_coherent_core_and_warms_it(run_task):
    with pytest.raises(RuntimeError, match="maxima failed"):
        run_task(retired_ids=[[101], [], [], [], [], [], []], fail_maxima="full")
    session = run_task.last_session
    assert session.events.count("COMMIT") == 8  # opening, A1-A6, A7
    assert session.events[-1] == "ROLLBACK"
    assert session.warm_snapshots == [session.events]
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    core = session.events[commits[0] + 1:commits[1]]
    assert sum("ANY(:market_ids)" in event for event in core) == 2


def test_targeted_scan_failure_never_commits_retirement_without_its_maxima(run_task):
    with pytest.raises(RuntimeError, match="maxima failed"):
        run_task(retired_ids=[[101], [], [], [], [], [], []], fail_maxima="core")
    session = run_task.last_session
    assert session.events.count("COMMIT") == 1  # only opening maintenance
    assert not session.warm_snapshots


def test_a_later_retirement_failure_keeps_earlier_commits_and_warms_them(run_task):
    """#10090 part 2: A committed before A2 failed, so A's retirement stands
    with its maxima, A2 rolls back whole, and the movers payload is refreshed
    for what committed before the failure propagates."""
    with pytest.raises(RuntimeError, match="maxima failed"):
        run_task(retired_ids=[[101], [102], [], [], [], [], []], fail_maxima="core@2")
    session = run_task.last_session
    units = _units(session)
    assert units[1][0].startswith("UPDATE futures_outcomes"), units
    assert sum("ANY(:market_ids)" in sql for sql in units[1]) == 2, units[1]
    assert units[1][-1] == "COMMIT", units
    assert units[2][0].startswith("UPDATE futures_outcomes"), units
    assert units[2][-1] == "ROLLBACK", units
    assert session.events.count("COMMIT") == 2  # opening + A
    assert session.warm_snapshots == [session.events]


def test_a7_is_a_separate_coherent_unit_after_all_prefix_quote_locks_release(run_task):
    result, session = run_task(retired_ids=[[101], [], [], [], [], [], [707]])
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    prefix = session.events[commits[0] + 1:commits[6]]
    a7 = session.events[commits[6] + 1:commits[7]]
    assert sum(s.startswith("UPDATE futures_outcomes") for s in prefix) == 6
    assert sum(s.startswith("UPDATE futures_outcomes") for s in a7) == 1
    assert "SET probability_change_24h = NULL" in a7[0]
    assert "rank_change_24h" not in a7[0]  # preserve A7's existing delta-only SET
    assert "CAST(:retirement_asof AS timestamptz)" in a7[0]
    assert all("ANY(:market_ids)" in sql for sql in a7[1:])
    assert len(a7) == 3  # mutation + affected recompute/clear, then commit
    assert result["updated"] == 6 and result["cleared_markets"] == 4


def test_a7_maxima_failure_rolls_back_only_a7_and_warms_committed_prefix(run_task):
    with pytest.raises(RuntimeError, match="maxima failed"):
        run_task(retired_ids=[[101], [], [], [], [], [], [707]], fail_maxima="a7")
    session = run_task.last_session
    assert session.events.count("COMMIT") == 7  # opening + A1-A6, one each
    assert session.events[-1] == "ROLLBACK"
    assert session.warm_snapshots == [session.events]
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    prefix = session.events[commits[0] + 1:commits[1]]
    assert sum("SET max_movement_24h" in sql for sql in prefix) == 2


def test_snapshot_scans_run_before_any_outcome_lock(run_task):
    """#10090: A4/A7's snapshot LATERAL scans no longer run while A1-A3's
    outcome locks are held.

    Each runs first as a plain read (no row lock) after A10 commits and before
    the core's lock budget; the core's locking write re-evaluates the SAME
    predicate text restricted to exactly the ids that read returned, so a row
    rewritten or cleared in between is re-judged, never retired on stale word.
    """
    from app.tasks import A4_UNOBSERVED_PREDICATE, A7_CONTRADICTED_PREDICATE

    _, session = run_task()
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    assert session.out_of_band == [
        "PREPARE A4", "PREPARE A7", "RETIREMENT CLOCK",
        "PREPARE A", "LOCK BUDGET", "PREPARE A2", "LOCK BUDGET",
        "LOCK BUDGET", "LOCK BUDGET",
        "PREPARE A5", "LOCK BUDGET", "PREPARE A6", "LOCK BUDGET",
        # A7's chunk, then (B-5) the full recompute's read and its chunk,
        # then the bank (A8*) and isolated A9 lock budgets.
        "LOCK BUDGET", "PREPARE RECOMPUTE", "LOCK BUDGET",
        "LOCK BUDGET", "LOCK BUDGET",
    ], session.out_of_band
    assert [p[0] for p in session.prepares[:2]] == [commits[0] + 1] * 2

    core = _movement_events(session)
    for (_, prep_sql, prep_params), predicate, label in zip(
        session.prepares,
        (A4_UNOBSERVED_PREDICATE, A7_CONTRADICTED_PREDICATE),
        ("A4", "A7"),
    ):
        shared = " ".join(predicate.split())
        # Both now commit apart from their prepare read, so both judge the
        # prepare read's instant (#10090 part 2).
        write_shared = shared.replace("now()", "CAST(:retirement_asof AS timestamptz)")
        assert not re.search(r"FOR (NO KEY )?UPDATE", prep_sql), prep_sql
        assert prep_sql.startswith(f"/* movement prepare: {label} */ SELECT fo.id {shared} ORDER BY"), prep_sql
        writes = [
            (sql, params) for sql, params in session.calls
            if sql.startswith("UPDATE futures_outcomes") and write_shared in sql
        ]
        assert len(writes) == 1, (label, core)
        sql, params = writes[0]
        assert f"{write_shared} AND fo.id = ANY(:prepared_ids) ORDER BY" in sql, sql
        assert "FOR NO KEY UPDATE OF fo SKIP LOCKED" in sql, sql
        assert params["prepared_ids"] == session.prepared_ids[label], params
        assert params["batch"] == prep_params["batch"], (params, prep_params)
        assert {k: v for k, v in params.items() if k not in {"prepared_ids", "retirement_asof"}} == prep_params
        assert params["retirement_asof"] == session.retirement_asof
        assert sql.count("CAST(:retirement_asof AS timestamptz)") == (
            2 if label == "A7" else 1
        )


@pytest.mark.parametrize("label, phase", [("A", 0), ("A2", 1), ("A5", 4), ("A6", 5)])
def test_a_chunked_sweep_reads_its_targets_lock_free_then_rechecks_them(
    run_task, label, phase,
):
    """#10090 part 2: A, A2, A5 and A6 read their targets first, with no lock.

    The read is the statement's own predicate, order and LIMIT. It runs after
    the previous retirement committed, so it cannot select a row that one
    already cleared. The locking write re-checks the SAME predicate on exactly
    those ids, under SKIP LOCKED, and the statement keeps its own batch.
    """
    _, session = run_task()
    commits = [i for i, event in enumerate(session.events) if event == "COMMIT"]
    (position, prep_sql, prep_params), = [
        p for p in session.prepares if f"movement prepare: {label} */" in p[1]
    ]
    assert position == commits[phase] + 1, (position, commits)
    assert not re.search(r"FOR (NO KEY )?UPDATE", prep_sql), prep_sql
    match = re.fullmatch(
        rf"/\* movement prepare: {label} \*/ SELECT id (FROM .*?)"
        r"( ORDER BY abs\(probability_change_24h\) DESC)? LIMIT :batch",
        prep_sql,
    )
    assert match, prep_sql
    predicate, order = match.group(1), match.group(2) or ""
    writes = [
        (sql, params) for sql, params in session.calls
        if sql.startswith("UPDATE futures_outcomes")
    ]
    sql, params = writes[phase]
    assert (
        f"SELECT id {predicate} AND id = ANY(:prepared_ids){order} "
        "LIMIT :batch FOR NO KEY UPDATE SKIP LOCKED )"
    ) in sql, sql
    assert params["prepared_ids"] == session.prepared_ids[label], params
    assert {k: v for k, v in params.items() if k != "prepared_ids"} == prep_params
    # A and A5 judge the prepare read's instant, never a later one per chunk.
    if "last_updated" in predicate:
        assert "CAST(:retirement_asof AS timestamptz)" in predicate, predicate
        assert "now()" not in predicate, predicate
        assert params["retirement_asof"] == session.retirement_asof


def test_a_sweep_retires_its_prepared_ids_in_chunks_each_committed_with_its_maxima(
    run_task, monkeypatch,
):
    """#10090 part 2: a 100 k-row UPDATE held every row it took for 68-93 s.

    Five prepared ids at a chunk of two are three transactions. Each is one
    locking write over its own slice of ids, its markets' maxima, and a COMMIT,
    so no row stays locked past its own chunk. The counter is the sum.
    """
    import app.tasks as tasks_mod

    monkeypatch.setattr(tasks_mod, "MOVEMENT_RETIRE_CHUNK", 2)
    # Five prepared ids for A; every other statement keeps its one.
    real_init = _RecordingSession.__init__

    def _init(self, *a, **k):
        real_init(self, *a, **k)
        self.prepared_ids["A"] = [1, 2, 3, 4, 5]

    monkeypatch.setattr(_RecordingSession, "__init__", _init)
    retired = [[901], [902], [903]] + [[] for _ in range(6)]
    result, session = run_task([2, 2, 1], retired_ids=retired)

    units = _units(session)[1:4]
    unit_calls = _unit_calls(session)[1:4]
    for unit, calls, ids, market in zip(
        units, unit_calls, ([1, 2], [3, 4], [5]), (901, 902, 903),
    ):
        assert "last_updated" in unit[0] and "probability_change_24h = NULL" in unit[0], unit
        assert calls[0][1]["prepared_ids"] == ids, calls[0]
        assert len(unit) == 4 and unit[-1] == "COMMIT", unit
        assert [p["market_ids"] for _, p in calls[1:]] == [[market], [market]], calls
    assert "resolution_source IS NOT NULL" in _units(session)[4][0]  # then A2
    assert result["expired"] == 5, result


_RETIREMENTS = ("A", "A2", "A3", "A4", "A5", "A6", "A7")


def _the_tail_ran(result: dict, session: _RecordingSession) -> None:
    """The full B/C recompute, both dated banks and the warm all ran.

    B-5: the full recompute is B and C restricted to the candidates its
    lock-free read returned (`prepared_ids["RECOMPUTE"]`), marked as its own.
    """
    full = [
        params for sql, params in session.calls
        if "SET max_movement_24h" in sql and "movement recompute" in sql
    ]
    assert len(full) == 2, session.calls  # B and C, over the candidates
    assert all(
        p["market_ids"] == session.prepared_ids["RECOMPUTE"] for p in full
    ), full
    assert len(_dated_basis_statements(session)) == 2, session.calls
    assert session.events[-1] == "COMMIT", session.events
    assert session.warm_snapshots, "the movers warm never ran"
    assert result["movers_warm"] == {"terminal": "ok", "completed": 1}


def test_a_spent_retirement_budget_starts_no_retirement_but_still_runs_the_tail(
    run_task, monkeypatch,
):
    """#10090: the 120 s soft limit killed ~135 of 144 runs a day before the tail.

    Past `MOVEMENT_RETIRE_BUDGET_SECONDS` no retirement read or write starts,
    and the run still reaches B/C, both banks and the warm. Every statement it
    stopped is reported, and the drain flags read False, never unverified.
    """
    import app.tasks as tasks_mod

    monkeypatch.setattr(tasks_mod, "MOVEMENT_RETIRE_BUDGET_SECONDS", 0)
    result, session = run_task()

    # B-5: the full recompute's read keeps its own, later deadline.
    assert [sql.split(" */")[0] for _, sql, _ in session.prepares] == [
        "/* movement prepare: RECOMPUTE"
    ], session.prepares
    assert not [s for s in session.events if s.startswith("UPDATE futures_outcomes")]
    assert "unpriced_opening_ids" in session.events[0], session.events  # A10 still runs
    _the_tail_ran(result, session)
    assert result["retire_deferred"] == dict.fromkeys(_RETIREMENTS), result
    assert result["backlog_drained"] is False, result
    assert result["graded_backlog_drained"] is False, result
    assert result["rank_backlog_drained"] is False, result


def test_the_retirement_budget_stops_between_chunks_and_reports_what_it_left(
    run_task, monkeypatch,
):
    """The budget is read before every chunk. The chunk in flight finishes and
    commits; the ids after it are left for the next run and counted."""
    import app.tasks as tasks_mod

    monkeypatch.setattr(tasks_mod, "MOVEMENT_RETIRE_CHUNK", 2)
    # Reads: run start, two per prepare (A4, A7, A), A's first chunk. The
    # ninth read, before A's second chunk, is past the budget — and (B-5) still
    # inside `MOVEMENT_RECOMPUTE_DEADLINE_SECONDS`, so the full recompute runs.
    from app.tasks import MOVEMENT_RETIRE_BUDGET_SECONDS

    clock = iter([0.0] * 8)
    monkeypatch.setattr(
        tasks_mod, "_movement_run_clock",
        lambda: next(clock, float(MOVEMENT_RETIRE_BUDGET_SECONDS + 5)),
    )
    real_init = _RecordingSession.__init__

    def _init(self, *a, **k):
        real_init(self, *a, **k)
        self.prepared_ids["A"] = [1, 2, 3, 4, 5]

    monkeypatch.setattr(_RecordingSession, "__init__", _init)
    result, session = run_task(retired_ids=[[901]] + [[] for _ in range(8)])

    writes = [
        params for sql, params in session.calls
        if sql.startswith("UPDATE futures_outcomes")
    ]
    assert [w["prepared_ids"] for w in writes] == [[1, 2]], writes
    assert [label for _, sql, _ in session.prepares
            for label in re.findall(r"movement prepare: (\w+)", sql)] == [
        "A4", "A7", "A", "RECOMPUTE",
    ]
    assert _units(session)[1][-1] == "COMMIT"  # the started chunk committed
    _the_tail_ran(result, session)
    assert result["retire_deferred"] == {
        "A": 3, "A2": None, "A3": None, "A4": 2, "A5": None, "A6": None, "A7": 1,
    }, result
    assert result["backlog_drained"] is False, result


def test_the_budget_is_spent_at_exactly_its_constant(run_task, monkeypatch):
    import app.tasks as tasks_mod

    from app.tasks import MOVEMENT_RETIRE_BUDGET_SECONDS

    clock = iter([0.0])
    monkeypatch.setattr(
        tasks_mod, "_movement_run_clock",
        lambda: next(clock, float(MOVEMENT_RETIRE_BUDGET_SECONDS)),
    )
    result, session = run_task()

    # B-5: only the full recompute's read, whose deadline is later.
    assert [sql.split(" */")[0] for _, sql, _ in session.prepares] == [
        "/* movement prepare: RECOMPUTE"
    ], session.prepares
    assert result["retire_deferred"] == dict.fromkeys(_RETIREMENTS), result


def test_each_prepare_read_is_bounded_by_the_budget_left_and_then_restored(
    run_task, monkeypatch,
):
    """A started read cannot outrun the budget: the A4 read alone measured up
    to 96 s. Its `statement_timeout` is what is left of the budget, and the
    resting value is set back after it, so no chunk UPDATE runs under it."""
    import app.tasks as tasks_mod

    from app.tasks import MOVEMENT_RETIRE_BUDGET_SECONDS

    # The run starts at 0 and every later read is 30 s in.
    clock = iter([0.0])
    monkeypatch.setattr(tasks_mod, "_movement_run_clock", lambda: next(clock, 30.0))
    _, session = run_task()

    from app.tasks import (
        MOVEMENT_BANK_DEADLINE_SECONDS,
        MOVEMENT_OPENING_TIMEOUT_MS,
        MOVEMENT_RECOMPUTE_DEADLINE_SECONDS,
        MOVEMENT_TAIL_DEADLINE_SECONDS,
        MOVEMENT_UNBANK_PAGE_TIMEOUT_MS,
    )

    budget = f"{(MOVEMENT_RETIRE_BUDGET_SECONDS - 30) * 1000}ms"
    # B-5: the seventh read is the full recompute's, bounded by its own deadline.
    recompute = f"{(MOVEMENT_RECOMPUTE_DEADLINE_SECONDS - 30) * 1000}ms"
    bank_budget = f"{(MOVEMENT_BANK_DEADLINE_SECONDS - 30) * 1000}ms"
    tail_budget = (
        f"{min(MOVEMENT_UNBANK_PAGE_TIMEOUT_MS, (MOVEMENT_TAIL_DEADLINE_SECONDS - 30) * 1000)}ms"
    )
    assert len(session.prepares) == 7, session.prepares
    assert session.statement_budgets == (
        [f"{MOVEMENT_OPENING_TIMEOUT_MS}ms"]
        + [budget, "30min"] * 4
        + [budget]
        + [budget, "30min"] * 2
        + [recompute, "30min", bank_budget, tail_budget]
    ), session.statement_budgets


def test_a_cancelled_prepare_read_is_deferred_and_the_run_goes_on(
    run_task, monkeypatch,
):
    real_init = _RecordingSession.__init__

    def _init(self, *a, **k):
        real_init(self, *a, **k)
        self.cancel_prepare = "A4"

    monkeypatch.setattr(_RecordingSession, "__init__", _init)
    result, session = run_task()

    assert session.events[1:3] == ["COMMIT", "ROLLBACK"], session.events  # A10, then A4
    writes = [s for s in session.events if s.startswith("UPDATE futures_outcomes")]
    assert len(writes) == 6 and not any("obs.lo" in s for s in writes), writes
    assert result["retire_deferred"] == {"A4": None}, result
    _the_tail_ran(result, session)


def test_a_prepare_read_error_that_is_not_its_timeout_still_fails_the_run(
    run_task, monkeypatch,
):
    real_execute = _RecordingSession.execute

    async def _execute(self, stmt, params=None):
        if "/* movement prepare: A7" in str(stmt):
            raise RuntimeError("relation does not exist")
        return await real_execute(self, stmt, params)

    monkeypatch.setattr(_RecordingSession, "execute", _execute)
    with pytest.raises(RuntimeError, match="relation does not exist"):
        run_task()


def test_a_run_inside_its_budget_defers_nothing(run_task) -> None:
    result, session = run_task()

    assert result["retire_deferred"] == {}, result
    assert len([s for s in session.events if s.startswith("UPDATE futures_outcomes")]) == 7


def _statements(session: _RecordingSession) -> list[str]:
    return [c[0] for c in session.calls]


def _phase_a(session: _RecordingSession) -> tuple[str, dict]:
    for sql, params in session.calls:
        if "UPDATE futures_outcomes" in sql:
            return sql, params
    raise AssertionError(
        "no statement updates futures_outcomes — the expiry sweep is GONE, which "
        "is the whole defect. Statements seen: " + repr(_statements(session))
    )


def _markets_statements(session: _RecordingSession) -> list[str]:
    return [s for s in _statements(session) if "UPDATE futures_markets" in s]


def _max_movement_statements(session: _RecordingSession) -> list[str]:
    """B and C — the two statements that OWN `max_movement_24h`.

    Named by what they write rather than by which table they write, because
    "UPDATE futures_markets" stopped identifying them: #4079's A8/A9 publish the
    dated-basis bank into `market_metadata` on the same table and are not part
    of the recompute/clear pair. The pair below is a complement over one
    population and the tests about it mean exactly these two.
    """
    return [s for s in _markets_statements(session) if "max_movement_24h" in s]


def _dated_basis_statements(session: _RecordingSession) -> list[str]:
    """A8 and A9 — the statements that publish and retire the dated bank.

    Selected by the bank's KEY, not by `market_metadata`: #8612's A10 writes
    the same column under a different key and is not part of this bank.
    #10248's DataGolf arms (A8-DG / A9-DG) also write the bank and always carry
    the eligibility mark; they are excluded here and pinned in
    `test_datagolf_dated_movement_10248.py`.
    """
    from app.utils.futures_market_snapshot import (
        DATED_BASIS_ELIGIBILITY_METADATA_KEY,
        DATED_BASIS_METADATA_KEY,
    )

    return [
        s for s in _markets_statements(session)
        if "market_metadata" in s
        and DATED_BASIS_METADATA_KEY in s
        and DATED_BASIS_ELIGIBILITY_METADATA_KEY not in s
    ]


def _phase_a2(session: _RecordingSession) -> tuple[str, dict]:
    """The GRADED sweep: the second statement to touch futures_outcomes."""
    hits = [(sql, params) for sql, params in session.calls
            if "UPDATE futures_outcomes" in sql]
    if len(hits) < 2:
        raise AssertionError(
            "only one statement updates futures_outcomes, so the GRADED sweep is "
            "GONE. Without it a settled outcome keeps its frozen delta forever: "
            "backfill_winners re-stamps `last_updated` on ~25 sites every 6 hours, "
            "which makes the age sweep structurally unable to reach it. "
            "Statements seen: " + repr(_statements(session))
        )
    return hits[1]


# ---------------------------------------------------------------------------
# The sweep exists, and it consults the stamp that answers the right question
# ---------------------------------------------------------------------------


def test_expired_deltas_are_retired_at_the_source(run_task) -> None:
    """A row nothing has written inside the window loses its delta."""
    _, session = run_task()
    sql, _ = _phase_a(session)

    assert re.search(r"SET\s+probability_change_24h\s*=\s*NULL", sql), (
        "the sweep must NULL the delta itself, not merely re-aggregate it. "
        f"got: {sql}"
    )


def test_the_sweep_reads_last_updated_and_not_the_change_stamp(run_task) -> None:
    """POLLER ALIVE, not PRICE FRESH — and the difference is a real regression.

    `last_updated` is written unconditionally by every poll, so it answers "has
    any writer touched this row". `price_changed_at` (#2024) answers "did the
    price move". Keying the sweep on the latter would retire the honest ~0 delta
    of every STABLE price — a market parked at 3% for a week is being polled and
    its delta is correct — while leaving genuinely dead rows untouched whenever
    their last write happened to change something. That inverts the fix.
    """
    sql, _ = _phase_a(run_task()[1])

    assert "last_updated" in sql, f"the sweep stopped consulting last_updated: {sql}"
    assert "price_changed_at" not in sql, (
        "the sweep keyed on price_changed_at: that retires stable-but-polled "
        f"prices and spares dead rows. {sql}"
    )


def test_the_window_comes_from_the_named_constant(run_task) -> None:
    """One number, bound as a parameter, shared with `/movers`' `timeframe_hours`."""
    sql, params = _phase_a(run_task()[1])

    assert params.get("window_hours") == MOVEMENT_WINDOW_HOURS, (
        "the sweep's window is not MOVEMENT_WINDOW_HOURS. The column, the sweep "
        "and the payload field callers read must not be able to drift apart. "
        f"params={params}"
    )
    assert MOVEMENT_WINDOW_HOURS == 24, (
        "the constant no longer matches the name `probability_change_24h` nor "
        "the `timeframe_hours: 24` that /api/futures/movers publishes"
    )
    assert ":window_hours" in sql, f"the window was inlined rather than bound: {sql}"


# ---------------------------------------------------------------------------
# Bounded, and ordered so the USER-VISIBLE half converges first
# ---------------------------------------------------------------------------


def test_the_sweep_is_bounded_by_the_batch_constant(run_task) -> None:
    """1.6 M rows stood when this shipped; one unbounded UPDATE is an outage.

    The task carries `soft_time_limit=120` and runs against four live pollers.
    An unbounded sweep over the standing backlog blows the limit, holds row
    locks, and leaves 1.6 M dead tuples in one transaction.
    """
    sql, params = _phase_a(run_task()[1])

    assert params.get("batch") == STALE_DELTA_BATCH, (
        f"the sweep is not bounded by STALE_DELTA_BATCH. params={params}"
    )
    assert re.search(r"LIMIT\s+:batch", sql), (
        f"the batch parameter is not applied as a LIMIT: {sql}"
    )
    assert 0 < STALE_DELTA_BATCH <= 250_000, (
        "STALE_DELTA_BATCH left the range that fits inside the task's 120 s "
        f"soft_time_limit: {STALE_DELTA_BATCH}"
    )


def test_the_sweep_retires_the_biggest_liars_first(run_task) -> None:
    """The ordering IS the ship, not an optimisation.

    102,625 expired rows claimed >= 10 points and those are the only ones that
    reach `/api/futures/movers`. Measured on production, the 100,000th row by
    magnitude sits at exactly 0.100 — so magnitude-ordered, the FIRST run clears
    the entire visible lie and the tail drains behind it. Unordered or
    oldest-first leaves Alex's strip wrong for hours (gotcha #41).
    """
    sql, _ = _phase_a(run_task()[1])

    assert re.search(
        r"ORDER\s+BY\s+abs\s*\(\s*probability_change_24h\s*\)\s+DESC", sql, re.I
    ), (
        "the sweep is no longer magnitude-ordered, so the biggest false movers "
        f"are no longer retired first: {sql}"
    )


# ---------------------------------------------------------------------------
# The market-level half — statement B structurally cannot do this
# ---------------------------------------------------------------------------


def test_a_market_with_no_surviving_delta_is_cleared(run_task) -> None:
    """The 26,076, and the reason a second market statement has to exist.

    The recompute drives off `GROUP BY market_id` over non-null deltas, so a
    market whose last delta just expired VANISHES from the aggregate and keeps
    its old `max_movement_24h` forever. Sweeping the outcomes without this
    statement would have left every one of those markets ranked exactly where it
    is today — the fix would have looked done and changed nothing on the strip.
    """
    _, session = run_task()
    markets = _max_movement_statements(session)

    assert len(markets) == 2, (
        "expected BOTH market statements — the recompute and the clear. "
        f"got {len(markets)}: {markets}"
    )

    clearing = [s for s in markets if re.search(r"SET\s+max_movement_24h\s*=\s*NULL", s)]
    assert clearing, (
        "no statement can lower a market's max_movement_24h to NULL, so the "
        "26,076 markets whose outcomes all expired keep their stale maximum "
        f"forever. statements={markets}"
    )

    sql = clearing[0]
    assert "NOT EXISTS" in sql, (
        f"the clear is not scoped to markets with no surviving delta: {sql}"
    )
    assert "probability_change_24h IS NOT NULL" in sql, (
        "the clear's NOT EXISTS must test the same predicate the recompute "
        f"aggregates over, or the two disagree about what a live delta is: {sql}"
    )
    assert "'open'" in sql and "'active'" in sql, (
        f"the clear is not scoped to the statuses /movers serves: {sql}"
    )


def test_the_two_market_statements_are_complements(run_task) -> None:
    """Together they must cover every open market exactly once.

    The recompute handles markets that HAVE a surviving delta; the clear handles
    markets that have NONE. If either drops the status scope the pair stops
    partitioning the same population and `max_movement_24h == MAX(ABS(change))`
    — the identity `/movers`' pool bound rests on — silently stops holding.
    """
    recompute, clear = _max_movement_statements(run_task()[1])

    for name, sql in (("recompute", recompute), ("clear", clear)):
        assert re.search(r"status\s+IN\s*\(\s*'open'\s*,\s*'active'\s*\)", sql), (
            f"the {name} statement's status scope changed; the pair no longer "
            f"partitions one population: {sql}"
        )


# ---------------------------------------------------------------------------
# Ordering and atomicity
# ---------------------------------------------------------------------------


def test_the_sweep_runs_before_both_market_statements(run_task) -> None:
    """Order is load-bearing: B and C must see the swept state, not the old one."""
    events = run_task()[1].events
    sweep = next(i for i, s in enumerate(events) if "UPDATE futures_outcomes" in s)
    markets = [i for i, s in enumerate(events) if "SET max_movement_24h" in s]

    assert markets and sweep < min(markets), (
        "the market statements ran BEFORE the outcome sweep, so they recomputed "
        f"from deltas that were about to be retired. order={events}"
    )


def test_a_retirement_and_its_markets_maxima_share_one_transaction(run_task) -> None:
    """Between a sweep and its recompute the superset bound is FALSE.

    `/api/futures/movers` ranks a candidate pool by `max_movement_24h` and
    trusts it to be a superset of the true answer. A reader landing between a
    retirement and its markets' recompute sees cleared outcomes against
    un-recomputed markets, where that is not true. So each retirement commits
    WITH its markets' maxima — and, since #10090 part 2, with nothing else, so
    its outcome rows are not held across the statements after it.
    """
    _, session = run_task(retired_ids=[[701], [], [], [], [], [], []])
    events = _movement_events(session)
    unit = _units(session)[1]
    assert unit[0].startswith("UPDATE futures_outcomes"), unit
    assert sum("SET max_movement_24h" in event for event in unit) == 2, unit
    assert unit[-1] == "COMMIT", unit
    assert events.count("COMMIT") == 6, (
        f"expected one commit per A1-A6 retirement; got {events}"
    )


# ---------------------------------------------------------------------------
# The drain has to be observable while it runs
# ---------------------------------------------------------------------------


def test_a_full_batch_reports_the_backlog_as_undrained(run_task) -> None:
    """A run that fills its batch means more are waiting; say so."""
    result, _ = run_task([STALE_DELTA_BATCH, 11, 0, 7, 3])

    assert result["expired"] == STALE_DELTA_BATCH
    assert result["backlog_drained"] is False, (
        "a run that retired a FULL batch reported the backlog drained — the one "
        f"reading that hides an unfinished sweep. result={result}"
    )


def test_a_short_batch_reports_the_backlog_drain_as_unverified(run_task) -> None:
    """A short batch is not proof of drain (#10090: `SKIP LOCKED` passes over
    eligible rows a writer holds), so the flag reads `None`, never `True`.

    The fixture names counters in the established A1-A7, four bank arms,
    A10, B/C order and maps them to the actual execution order. Each counter
    uses a distinct value, so reading a sibling's rowcount cannot pass.
    """
    result, _ = run_task([12, 6, 9, 8, 1, 1, 5, 14, 15, 7, 3, 13, 4, 2])

    assert result["expired"] == 12
    assert result["graded_retired"] == 6
    assert result["impossible_retired"] == 9
    assert result["unobserved_retired"] == 8
    assert result["contradicted_retired"] == 5
    assert result["dated_basis_banked"] == 7
    assert result["dated_basis_unbanked"] == 3
    assert result["dated_basis_banked_datagolf"] == 14
    assert result["dated_basis_unbanked_datagolf"] == 15
    assert result["unpriced_openings_written"] == 13
    assert result["cleared_markets"] == 2
    assert result["backlog_drained"] is None, (
        f"a short SKIP LOCKED run claimed the backlog drained: {result}"
    )


def test_the_result_still_carries_the_original_contract(run_task) -> None:
    """LAT-P115's keys survive: the warm is still reported, never swallowed.

    Counter-control positions 5 and 6 are #4079's rank sweeps A5/A6, position 7 is its
    dated-direction sweep A7, positions 8 and 9 are #10248's DataGolf bank and
    unbank (A8-DG / A9-DG), positions 10 and 11 are #4079's dated-basis bank
    (A8) and unbank (A9) and position 12 is #8612's unpriced-opening list
    (A10), so the recompute is 13th.
    """
    result, _ = run_task([5, 3, 7, 2, 0, 0, 6, 11, 12, 4, 8, 10, 9, 1])

    assert result["updated"] == 9, f"the recompute's rowcount moved key: {result}"
    assert result["movers_warm"] == {"terminal": "ok", "completed": 1}
    assert result["window_hours"] == MOVEMENT_WINDOW_HOURS


# ---------------------------------------------------------------------------
# CERT-627 — a GRADED outcome is dead, and time cannot reach it
#
# The age sweep above gates on `last_updated`, which its own comment defines as
# "has any writer touched this row". Grading writers touch it without polling a
# price: `backfill_winners` stamps `last_updated = NOW()` at ~25 sites on a
# 6-hourly beat, `clob_resolve` at one more. Every one of those leaves
# `probability_change_24h` frozen at its last live value — so the deadest rows
# in the table are exactly the ones the age sweep can never expire, and their
# immunity is renewed twice a day.
#
# Measured on production 2026-08-31: of 2,186,901 non-null deltas, **1,870,447
# (85.5%) sit on graded outcomes**, 134,277 of them claiming >= 10 points.
# Simulating the post-age-sweep strip, 26 of the 120 strip-eligible open markets
# were fully settled, the first at rank 30 ("CA-34 House winner?"), then a
# settled IndyCar champion market and a run of FINISHED US Open matches at 49-60.
# ---------------------------------------------------------------------------


def test_a_graded_outcome_is_retired_by_its_own_statement(run_task) -> None:
    """There is a second outcome sweep and it selects on resolution_source."""
    sql, _ = _phase_a2(run_task()[1])

    assert "probability_change_24h = NULL" in sql, (
        f"the graded sweep does not clear the delta: {sql}"
    )
    assert "resolution_source IS NOT NULL" in sql, (
        "the graded sweep does not select graded rows, so it is not the "
        f"statement CERT-627 asked for: {sql}"
    )


def test_the_graded_sweep_does_not_gate_on_a_timestamp(run_task) -> None:
    """The point of A2 is that AGE CANNOT REACH THESE ROWS.

    A `last_updated` (or `price_changed_at`) predicate here would re-create the
    exact hole it exists to close: a grading writer refreshes the stamp, the row
    reads as fresh, and the frozen delta survives another day — every 6 hours,
    forever. This is the assertion that fails if someone "harmonises" the two
    sweeps into one.
    """
    sql, params = _phase_a2(run_task()[1])

    assert "last_updated" not in sql, (
        "the graded sweep gates on `last_updated` — but backfill_winners "
        "refreshes exactly that stamp every 6 hours on the rows this statement "
        f"targets, so gating on it makes the sweep a no-op: {sql}"
    )
    assert "price_changed_at" not in sql, (
        f"the graded sweep gates on a timestamp; deadness is not an age: {sql}"
    )
    assert "window_hours" not in params, (
        f"the graded sweep took a window; a settled market never un-settles: {params}"
    )


def test_the_graded_sweep_does_not_use_is_winner(run_task) -> None:
    """`is_winner` is nullable with a server DEFAULT false — it is non-null on
    every row in the table and carries no grading information whatsoever.

    Positive control, run against production on 2026-08-31 alongside the census:
    `count(*) FILTER (WHERE is_winner IS NULL)` over the delta-carrying rows
    returned **0**. A sweep keyed on `is_winner IS NOT NULL` would therefore
    match the ENTIRE table and wipe every live delta on the site.
    """
    sql, _ = _phase_a2(run_task()[1])

    assert "is_winner" not in sql, (
        "the graded sweep keys on `is_winner`, which is DEFAULT false and so is "
        "never NULL — this predicate matches every row in futures_outcomes and "
        f"would clear the movement column site-wide: {sql}"
    )


def test_the_graded_sweep_is_bounded_by_its_own_constant(
    run_task, monkeypatch
) -> None:
    """Bounded, and by GRADED_DELTA_BATCH — not by the age sweep's constant.

    Two backlogs of different sizes drain against different plans; tuning one
    must not silently move the other.

    ⚠️ The constant is MOVED before asserting, and that is the whole test.
    `GRADED_DELTA_BATCH` and `STALE_DELTA_BATCH` are both 100_000 today, so
    `params["batch"] == GRADED_DELTA_BATCH` passes identically when the
    statement is wired to the WRONG constant — a mutation battery caught that
    assertion surviving. Comparing against a value both arms share proves
    nothing; only a value that distinguishes them does.
    """
    import app.tasks as tasks_mod

    sentinel = STALE_DELTA_BATCH + 4242
    assert sentinel != STALE_DELTA_BATCH
    monkeypatch.setattr(tasks_mod, "GRADED_DELTA_BATCH", sentinel)

    sql, params = _phase_a2(run_task()[1])

    assert "LIMIT :batch" in sql, f"the graded sweep is unbounded: {sql}"
    assert params.get("batch") == sentinel, (
        "the graded sweep did not follow GRADED_DELTA_BATCH when it moved — it "
        f"is wired to some other constant (got {params.get('batch')!r}, want "
        f"{sentinel!r}; STALE_DELTA_BATCH is {STALE_DELTA_BATCH!r})"
    )


def test_the_graded_sweep_retires_the_biggest_liars_first(run_task) -> None:
    """Magnitude-ordered, so the first run clears what a reader can SEE.

    134,277 of the graded deltas claim >= 10 points; those are the only ones
    that reach `/api/futures/movers`. Unordered or id-ordered, the strip stays
    wrong for hours while the tail drains (gotcha #41).
    """
    sql, _ = _phase_a2(run_task()[1])

    assert re.search(r"ORDER BY abs\(probability_change_24h\) DESC", sql), (
        f"the graded sweep is not magnitude-ordered: {sql}"
    )


def _phase_a3(session: _RecordingSession) -> tuple[str, dict]:
    """The SELF-REFUTING sweep: the third statement to touch futures_outcomes."""
    hits = [(sql, params) for sql, params in session.calls
            if "UPDATE futures_outcomes" in sql]
    if len(hits) < 3:
        raise AssertionError(
            "only two statements update futures_outcomes, so the SELF-REFUTING "
            "sweep is GONE. Without it a row whose price was rewritten by a "
            "delta-blind writer keeps a delta describing a price it no longer "
            "holds, and `current - change` names a probability no venue quoted "
            "(#6536: an outcome at 8% wearing a green 'up 80 points' on "
            "Discover page one). A and A2 cannot reach those rows — the writer "
            "bumps `last_updated` hourly and they are not graded. "
            "Statements seen: " + repr(_statements(session))
        )
    return hits[2]


def test_the_self_refuting_sweep_reads_both_columns(run_task) -> None:
    """A3's predicate is the invariant, and it needs BOTH columns to be one.

    `probability_change_24h IS NOT NULL` alone is A's predicate; the subtraction
    against `current_probability` is what makes this statement about
    simultaneity rather than age. The NULL guard on the price is required and
    not decorative: `NULL - x` is NULL, which is neither < 0 nor > 1, so without
    it a withdrawn leg is silently never considered.
    """
    sql, _ = _phase_a3(run_task()[1])
    flat = " ".join(sql.split())

    assert "current_probability - probability_change_24h < 0" in flat, (
        f"the sweep does not test for a negative implied prior: {flat}"
    )
    assert "current_probability - probability_change_24h > 1" in flat, (
        f"the sweep does not test for an implied prior above 1: {flat}"
    )
    assert "current_probability IS NOT NULL" in flat, (
        f"the sweep does not exclude rows with no stored price: {flat}"
    )
    assert "SET probability_change_24h = NULL" in flat, (
        "the honest value for a self-refuting pair is NULL — the previous price "
        f"is unknowable at sweep time and a recompute would fabricate one: {flat}"
    )


def test_the_self_refuting_sweep_is_inclusive_at_the_bounds(run_task) -> None:
    """`< 0` and `> 1`, never `<= 0` or `>= 1`.

    An implied prior of exactly 0 or exactly 1 is a price venues publish, so the
    strict form is the difference between retiring lies and deleting real
    movement off a 0% or 100% quote.
    """
    sql, _ = _phase_a3(run_task()[1])
    flat = " ".join(sql.split())

    assert "<= 0" not in flat, (
        f"a prior of exactly 0.0 is a price, not an impossibility: {flat}"
    )
    assert ">= 1" not in flat, (
        f"a prior of exactly 1.0 is a price, not an impossibility: {flat}"
    )


def test_the_self_refuting_sweep_is_bounded_and_magnitude_ordered(run_task) -> None:
    """Bounded like its siblings, biggest liar first.

    The ordering is not cosmetic: this task's own sweep and
    `/api/futures/movers` both rank by `abs(probability_change_24h)`, so the
    larger the impossibility the likelier the row is chosen as a card's headline
    mover. A bounded run must clear the loudest lie first.
    """
    sql, params = _phase_a3(run_task()[1])
    flat = " ".join(sql.split())

    assert re.search(r"ORDER BY abs\(probability_change_24h\) DESC", flat), (
        f"the self-refuting sweep is not magnitude-ordered: {flat}"
    )
    assert "LIMIT :batch" in flat, f"the sweep is unbounded: {flat}"
    assert params.get("batch") == IMPOSSIBLE_PRIOR_BATCH, (
        f"the sweep does not run on its own batch constant: {params}"
    )


def test_both_sweeps_run_before_either_market_statement(run_task) -> None:
    """B recomputes over what survived; C clears what has nothing left.

    If A2 landed after them the recompute would read rows A2 was about to
    retire, and the market maximum would be a full run stale. #6536 adds a
    THIRD outcome sweep (A3) and #4079 a FOURTH (A4), then two RANK sweeps
    (A5/A6) and a SEVENTH, the dated-direction sweep A7, all under the same
    obligation — so the count is the number of sweeps and the ordering claim is
    unchanged.

    The count is the half that catches a DROPPED sweep, which is why it is
    pinned here rather than left to the per-statement `_phase_*` helpers.
    """
    _, session = run_task(retired_ids=[[101], [102], [], [], [], [], []])
    events = _movement_events(session)
    outcome_idx = [i for i, s in enumerate(events) if "UPDATE futures_outcomes" in s]

    assert len(outcome_idx) == 6, (
        f"expected the six prefix sweeps, saw {len(outcome_idx)}: {events}"
    )
    # A targeted recompute follows ITS sweep inside its transaction (#10090
    # part 2); the full B/C recompute follows every sweep.
    for unit in _units(session)[1:8]:
        market_idx = [i for i, s in enumerate(unit) if "UPDATE futures_markets" in s]
        assert all(i > 0 for i in market_idx), (
            "a market statement ran before its outcome sweep, so it recomputed "
            f"over rows that were about to be retired: {unit}"
        )
    full = _units(session)[8]
    assert not any("UPDATE futures_outcomes" in s for s in full), full
    assert sum("SET max_movement_24h" in s for s in full) == 2, full


def test_the_graded_sweep_commits_apart_from_the_age_sweep(run_task) -> None:
    """#10090 part 2: A2 opens its own transaction, after A's commit, so A's
    rows are not held while A2 runs."""
    _, session = run_task()
    _movement_events(session)
    a_unit, a2_unit = _units(session)[1:3]
    assert "last_updated" in a_unit[0] and a_unit[-1] == "COMMIT", a_unit
    assert "resolution_source IS NOT NULL" in a2_unit[0], a2_unit
    assert a2_unit[-1] == "COMMIT", a2_unit


def test_a_full_graded_batch_reports_the_backlog_as_undrained(run_task) -> None:
    """`backlog_drained` is the AND of both sweeps.

    Reporting only the age sweep's would go true while 1.87 M graded deltas were
    still standing — a green light for the exact state A2 exists to end.
    """
    result, _ = run_task([3, GRADED_DELTA_BATCH, 0, 7, 1])

    assert result["graded_retired"] == GRADED_DELTA_BATCH
    assert result["graded_backlog_drained"] is False
    assert result["backlog_drained"] is False, (
        "the age sweep came up short so the run reported the whole backlog "
        f"drained, while the graded sweep filled its batch: {result}"
    )


def test_both_short_batches_report_drain_unverified(run_task) -> None:
    """Both short is still not proof under `SKIP LOCKED` (#10090)."""
    result, _ = run_task([2, 3, 4, 5, 6])

    assert result["backlog_drained"] is None, f"{result}"
    assert result["graded_backlog_drained"] is None, f"{result}"


# ---------------------------------------------------------------------------
# The WRITER-side semantics, ported from CAL-P159's file at this same path
# ---------------------------------------------------------------------------
# CAL-P173 (#1978), under INT-190 directive 936 step 2. Two lanes independently
# created `test_movement_window.py` for item 12. Everything above is lane1/Q482's
# sweep — the FIX. CAL-P159's 118-line file pinned the *unfixed writer
# semantics*, and the rebase that resolved the add/add collision took master's
# file whole, which silently dropped four pins.
#
# Two of the four were re-checked against this branch's code and survive; they
# are ported here rather than restored as a second file at the same path (which
# is what 936 forbids and what caused the collision). The other two were dropped
# on measurement, not on taste:
#
#   * `..._the_upstream_fix_has_not_silently_landed_elsewhere` pinned the
#     ABSENCE of the very sweep this file now tests — `app.tasks.__init__` has
#     `SET probability_change_24h = NULL` twice. Correct when written, obsolete
#     now.
#   * `..._the_movers_bound_still_documents_why_read_side_is_wrong` is covered
#     by `tests/test_futures_movers_pool_bound.py`.
#
# Why these two still earn their place AFTER the fix: the sweep retires stale
# deltas downstream, but no writer was changed. The field is still a per-write
# delta over whatever interval happened to elapse — the sweep bounds how long a
# lie survives, it does not make the number mean 24 hours. A reader who sees
# only the sweep will assume it does.


class TestTheFieldStillDoesNotMeanWhatItIsNamed:
    def test_every_writer_computes_a_per_write_delta_not_a_windowed_one(self):
        """The stored delta is per-write; Polymarket additionally guards its basis."""
        import inspect

        from app.tasks import futures as futures_task
        from app.tasks import kalshi as kalshi_task
        from app.tasks import polymarket as polymarket_task
        from app.utils.polymarket_quote import quoted_price_change

        kalshi_src = inspect.getsource(kalshi_task)
        poly_src = inspect.getsource(polymarket_task)
        futures_src = inspect.getsource(futures_task)

        assert "- FuturesOutcome.current_probability" in kalshi_src
        assert "quoted_price_change(" in poly_src
        assert "- FuturesOutcome.current_probability" in inspect.getsource(quoted_price_change)
        assert "prob_change = prob - old_prob" in futures_src

    def test_no_writer_recomputes_it_over_a_real_24_hour_window(self):
        """Renamed from ``test_nothing_recomputes_it_over_a_real_24_hour_window``.

        The original name and docstring became false the day lane1/Q482's sweep
        landed: something DOES now bound the field to a window. That something is
        `update_max_movement`, downstream of every writer — so the scope this
        pin can honestly claim is the WRITERS, and the name now says so.

        If this ever fails, a writer has grown a windowed recompute and the two
        mechanisms are both bounding the same column. Reconcile them before
        deleting this — do not simply relax it.
        """
        import inspect

        from app.tasks import futures as futures_task
        from app.tasks import kalshi as kalshi_task
        from app.tasks import polymarket as polymarket_task

        for mod in (kalshi_task, polymarket_task, futures_task):
            src = inspect.getsource(mod)
            assert "interval '24 hours'" not in src, mod.__name__


# ---------------------------------------------------------------------------
# #4079 — a delta claiming a move FROM A PRICE THIS OUTCOME NEVER HELD
#
# A3 asks whether the implied previous price is a legal probability. This asks
# the question A3 stands in for: whether it is a price this outcome actually
# quoted today. A3's population was 47 rows for exactly that reason, while 1,365
# of 2,403 reader-visible movers (57%, 903 markets, production 2026-09-19) claim
# a move from a price their own series never recorded in 24 hours.
#
# The wiring is pinned here and the BEHAVIOUR in the real-Postgres sibling: no
# double can evaluate a correlated EXISTS against `futures_odds_snapshots`.
# ---------------------------------------------------------------------------


def _phase_a4(session: _RecordingSession) -> tuple[str, dict]:
    """The UNOBSERVED-PRIOR sweep: the fourth statement to touch outcomes."""
    hits = [(sql, params) for sql, params in session.calls
            if "UPDATE futures_outcomes" in sql]
    if len(hits) < 4:
        raise AssertionError(
            "only three statements update futures_outcomes, so the "
            "UNOBSERVED-PRIOR sweep is GONE. Without it a delta stranded by a "
            "delta-blind price writer survives whenever the price it implies "
            "happens to be a legal probability — which is the overwhelming "
            "majority of them (#4079: 'Down 74 points today - now 7% chance' on "
            "Discover page one, on an outcome whose whole observed day ran "
            "between 5% and 10%). A, A2 and A3 all structurally decline those "
            "rows. Statements seen: " + repr(_statements(session))
        )
    return hits[3]


def test_the_unobserved_sweep_asks_the_series_not_the_row(run_task) -> None:
    """A4's predicate is a question about observations, not about arithmetic.

    A3 decides on the row alone. What makes this a different statement is that
    it reaches `futures_odds_snapshots` for what this outcome was actually seen
    at, and compares the claim against the extremes it finds there. A predicate
    that never reaches that table is A3 with extra words.
    """
    sql, _ = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert "futures_odds_snapshots" in flat, (
        "the sweep never consults the observation record, so it cannot know "
        f"how far this outcome actually travelled: {flat}"
    )
    assert "min(s.probability) AS lo" in flat and "max(s.probability) AS hi" in flat, (
        "the sweep does not take the observed extremes, which are what bound "
        f"the largest rise and the largest fall the window can justify: {flat}"
    )
    assert "SET probability_change_24h = NULL" in flat, (
        "the honest value for a move that did not happen is NULL — recomputing "
        "it from the series would convert a per-write delta into a windowed one "
        f"for the whole served book: {flat}"
    )


def test_the_unobserved_sweep_only_fires_on_OVERSTATEMENT(run_task) -> None:
    """Both arms compare the CLAIM against what the series supports, one way.

    The rise arm must read `change > (current - lo) + tol` and the fall arm
    `change < (current - hi) - tol`. Flip either comparator, or point an arm at
    the wrong extreme, and the statement starts retiring deltas that UNDERSTATE
    a real move — which is not a lie a reader is harmed by and is not provable
    from the series anyway. The one-directionality is also the drift safety
    property: a delta-blind writer pushing the price further the way the delta
    already points widens the observed range and can only make this fire less.
    """
    sql, _ = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert (
        "WHEN fo.probability_change_24h > 0 THEN fo.probability_change_24h > "
        "(fo.current_probability - obs.lo) + :tolerance" in flat
    ), (
        "the rise arm is not 'claimed rise exceeds the largest rise the window "
        f"supports': {flat}"
    )
    assert (
        "ELSE fo.probability_change_24h < (fo.current_probability - obs.hi) "
        "- :tolerance" in flat
    ), (
        "the fall arm is not 'claimed fall exceeds the deepest fall the window "
        f"supports': {flat}"
    )


def test_the_unobserved_sweep_separates_never_looked_from_never_happened(
    run_task,
) -> None:
    """`obs.lo IS NOT NULL` is load-bearing, not a null-safety habit.

    `MIN` over an empty set is NULL, and every comparison against NULL is NULL
    — so on an outcome with no observations the CASE is NULL and the row is not
    selected. The clause states that rather than leaving it to be rediscovered,
    because the failure it prevents is silent and total: absence of evidence
    read as evidence, over the whole unobserved tail (gotcha #53). Those rows
    are A's population anyway — nothing observed them, so nothing wrote them.
    """
    sql, _ = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert "obs.lo IS NOT NULL" in flat, (
        "the sweep does not say it needs observations, so it cannot be read as "
        f"telling 'we never looked' from 'we looked and it never went there': {flat}"
    )


def test_the_unobserved_sweep_refuses_a_foreign_probability_scale(
    run_task,
) -> None:
    """A4 subtracts two columns, and it may only do so on ONE scale (CERT-3107).

    `FuturesOddsSnapshot.probability` is one book's raw vig-inclusive number;
    its own column comment ends "Never compare a raw row to a blend", and #1844
    is the incident behind that sentence. A de-vigged consensus sits below every
    raw row it came from, so on a vigged outcome the observed extremes understate
    the supportable rise and A4 retires HONEST movement — the one direction it
    claims it cannot fail in.

    The clause must be `IS FALSE`. `NOT obs.foreign_scale` is NULL on an outcome
    with no rows in the window and TRUE-ish reasoning around it is how a
    fail-open creeps in; `IS FALSE` admits only the proven-clean case. The real
    behaviour is proved on Postgres (`test_movement_window_pg.py`); this asserts
    the clause and the bind are actually IN the statement, because a scope guard
    that is silently dropped leaves every other A4 test green.
    """
    from app.tasks import SCALE_IDENTICAL_SNAPSHOT_SOURCES

    sql, params = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert "bool_or( s.bookmaker <> ALL(:scale_identical) ) AS foreign_scale" in flat, (
        "the lateral does not detect a foreign-scale row, so the sweep cannot "
        f"know whether its two operands are the same quantity: {flat}"
    )
    assert "obs.foreign_scale IS FALSE" in flat, (
        "the scale guard is not applied as `IS FALSE`, so an outcome carrying a "
        f"vig-inclusive row can still reach the comparison: {flat}"
    )
    assert params.get("scale_identical") == list(SCALE_IDENTICAL_SNAPSHOT_SOURCES), (
        "the admitted sources must be the named constant, bound as a list so "
        f"asyncpg sends a Postgres array to `ALL(...)`: {params}"
    )
    assert isinstance(params.get("scale_identical"), list), (
        "a tuple binds as a ROW, not an array, and `<> ALL(row)` is a different "
        f"question: {params}"
    )


def test_the_unobserved_sweep_windows_the_observations(run_task) -> None:
    """The extremes come from MOVEMENT_WINDOW_HOURS of series, nothing wider.

    The caption this statement defends says "today". Unbounded, the lateral
    takes an outcome's lifetime extremes, every claim becomes supportable and
    the sweep fires on almost nothing — a green statement that does no work.
    """
    sql, params = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert (
        "s.captured_at > CAST(:retirement_asof AS timestamptz)"
        " - (:window_hours * interval '1 hour')"
    ) in flat, (
        f"the observation window is not bounded by the named constant: {flat}"
    )
    assert params.get("window_hours") == MOVEMENT_WINDOW_HOURS, (
        f"the sweep does not run on the named window constant: {params}"
    )


def test_the_unobserved_sweep_is_scoped_to_what_a_reader_can_see(run_task) -> None:
    """Open markets, and deltas big enough for a card to name a mover.

    Both bounds are cost bounds on a ten-minute beat that now pays a snapshot
    join, and both are stated rather than assumed. The floor is imported from
    the module that owns the "is this a mover" decision, so the sweep and the
    copy layer cannot drift into disagreeing about which deltas reach a reader;
    the graded tail stays A2's, which needs no join to drain it.
    """
    sql, params = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert "fm.status = 'open'" in flat, (
        f"the sweep is not scoped to open markets: {flat}"
    )
    assert "abs(fo.probability_change_24h) >= :floor" in flat, (
        f"the sweep has no magnitude floor, so it pays the join on rows no "
        f"reader can see: {flat}"
    )
    assert params.get("floor") == Decimal(str(MODERATE_MOVEMENT_THRESHOLD)), (
        "the floor is not the copy layer's own mover threshold — restate it as "
        f"a literal and the two records drift silently apart: {params}"
    )
    assert params.get("tolerance") == Decimal(str(UNOBSERVED_PRIOR_TOLERANCE)), (
        f"the sweep does not run on its own tolerance constant: {params}"
    )


def test_the_unobserved_sweeps_thresholds_are_bound_as_exact_decimals(
    run_task,
) -> None:
    """A `float` bind here silently excludes the rows sitting ON the floor.

    Both columns A4 compares are `numeric(7, 6)`, so Postgres infers a bare
    parameter in `abs(probability_change_24h) >= $1` as NUMERIC, and asyncpg
    converts a Python double at its full binary value: `float(0.02)` becomes
    the numeric 0.0200000000000000004163…, strictly greater than a stored
    0.020000. A delta exactly at the threshold then fails its own floor.

    This is asserted on the TYPE rather than on the value because the value
    compares equal either way in Python — `0.02 == Decimal("0.02")` is False,
    but `float(Decimal("0.02")) == 0.02` is True, and a future refactor that
    "simplifies" the bind back to a float would keep every value assertion
    green. Only the real-Postgres gate can see the behaviour, and only this
    can see the cause.
    """
    _, params = _phase_a4(run_task()[1])

    for name in ("floor", "tolerance"):
        assert isinstance(params.get(name), Decimal), (
            f"{name!r} is bound as {type(params.get(name)).__name__}, not "
            "Decimal. asyncpg will send it as a numeric at its full binary "
            "value and the rows exactly on the threshold will be skipped. "
            f"params={params}"
        )


def test_the_unobserved_sweep_is_bounded_and_magnitude_ordered(run_task) -> None:
    """Bounded like its three siblings, biggest liar first.

    Same reason as A3's: this task's own sweep and `/api/futures/movers` both
    rank by `abs(probability_change_24h)`, so the larger the fictional move the
    likelier the row is chosen as a card's headline mover.
    """
    sql, params = _phase_a4(run_task()[1])
    flat = " ".join(sql.split())

    assert re.search(r"ORDER BY abs\(fo\.probability_change_24h\) DESC", flat), (
        f"the unobserved-prior sweep is not magnitude-ordered: {flat}"
    )
    assert "LIMIT :batch" in flat, f"the sweep is unbounded: {flat}"
    assert params.get("batch") == UNOBSERVED_PRIOR_BATCH, (
        f"the sweep does not run on its own batch constant: {params}"
    )


def test_the_unobserved_count_is_reported_under_its_own_key(run_task) -> None:
    """`unobserved_retired`, never folded into `impossible_retired`.

    The two counters answer different questions about the same writers: one says
    a writer produced an arithmetically impossible pair, the other that it is
    stranding deltas that look legal. Folding them hides the first big drain
    behind a number that was already moving.
    """
    result, _ = run_task([1, 2, 3, 4, 5, 6])

    assert result["unobserved_retired"] == 4, (
        f"the fourth sweep's rowcount is not reported: {result}"
    )
    assert result["impossible_retired"] == 3, (
        f"A3's counter moved when A4 was added: {result}"
    )


# ---------------------------------------------------------------------------
# A5 / A6 — the RANK claim, which A/A2/A3/A4 swept the delta out from under
# ---------------------------------------------------------------------------
# #4079 finding 2. `rank_change_24h` is the delta's twin: same three writers,
# same statement, same per-poll semantics under a 24-hour name. Nothing ever
# swept it, so every row A through A4 cleared kept a rank claim that outlived
# the delta it was written beside. The reader meets that as a "New favorite"
# card reporting no movement for the leader whose lead supposedly just changed —
# `futures_highlights` reads `leader_was_different` off the rank-1 outcome's
# `rank_change_24h` ALONE and pays it `FUTURES_WEIGHTS["leader_change"] = +15`,
# while `feed.py`'s `movement` comes from `probability_change_24h`.
#
# Measured on production 2026-09-19: 394,345 outcomes carry a non-zero rank
# change; 373,272 (94.7%) are already dead by A's or A2's own predicate. Of 11
# served "New favorite" cards, the 4 whose leader served no movement were all
# graded rows with a live rank claim; the other 7 had real movement.
#
# These pin the WIRING, as everything above them does. The row-level semantics —
# that a stale rank claim is cleared, a LIVE one survives, and the two sweeps
# reach rows whose delta is already NULL — need real Postgres and live in
# `tests/integration/test_movement_window_pg.py`. The two files are a pair.


def _phase_a5(session: _RecordingSession) -> tuple[str, dict]:
    """The STALE RANK sweep: the fifth statement to touch futures_outcomes."""
    hits = [(sql, params) for sql, params in session.calls
            if "UPDATE futures_outcomes" in sql]
    if len(hits) < 5:
        raise AssertionError(
            "only four statements update futures_outcomes, so the STALE RANK "
            "sweep is GONE. Without it a row nothing has written in 24 hours "
            "keeps a frozen `rank_change_24h` after A retired its delta, and "
            "the card says 'New favorite' with no movement behind it. "
            "Statements seen: " + repr(_statements(session))
        )
    return hits[4]


def _phase_a6(session: _RecordingSession) -> tuple[str, dict]:
    """The GRADED RANK sweep: the sixth statement to touch futures_outcomes."""
    hits = [(sql, params) for sql, params in session.calls
            if "UPDATE futures_outcomes" in sql]
    if len(hits) < 6:
        raise AssertionError(
            "only five statements update futures_outcomes, so the GRADED RANK "
            "sweep is GONE. A5 cannot reach its rows: `backfill_winners` "
            "re-stamps `last_updated` at ~25 sites every six hours, so a "
            "settled board's rank arrows look fresh to any age test and are "
            "RE-ARMED twice a day — and all four repaired cards in this ship's "
            "own before/after were A6's. "
            "Statements seen: " + repr(_statements(session))
        )
    return hits[5]


def test_the_rank_claim_is_retired_and_not_only_the_delta() -> None:
    """The column is swept at all — the whole of #4079 finding 2.

    Read off the source rather than the recording double on purpose: the
    assertion is that `rank_change_24h = NULL` appears in this task's SQL, and a
    double that was handed the statements cannot fail that independently.
    """
    import inspect

    from app.tasks import update_max_movement

    src = inspect.getsource(update_max_movement)

    assert "rank_change_24h = NULL" in src, (
        "no statement in `update_max_movement` retires `rank_change_24h`. That "
        "is the state this ship ended: A through A4 retire the delta and leave "
        "the rank claim standing, so a card keeps asserting a leadership change "
        "with no movement to support it (#4079 finding 2)."
    )


def test_the_stale_rank_sweep_does_not_gate_on_the_delta(run_task) -> None:
    """A5's predicate must NOT require a surviving `probability_change_24h`.

    THIS IS THE TEST THAT MAKES THE SHIP NON-INERT, and it is the one the
    measurement bought. The obvious fix — adding `rank_change_24h = NULL` to
    A's own `SET` — is inert on every specimen that produced this ship, because
    A selects on `probability_change_24h IS NOT NULL` and those rows had their
    delta retired on an EARLIER run. Of the served "New favorite" leaders,
    `Flávio Bolsonaro` and `Scott Jennings` both carry a NULL delta beside a
    live rank claim; neither is selectable by A.
    """
    sql, params = _phase_a5(run_task()[1])

    select = sql.split("SELECT", 1)[1]
    assert "probability_change_24h" not in select, (
        "the stale RANK sweep gates on the delta, so it can only reach rows "
        "whose delta is still standing — which is precisely the set that does "
        "NOT need it. The rows serving the defect had their delta retired by A "
        "on an earlier run. Statement:\n" + sql
    )
    assert "rank_change_24h IS NOT NULL" in sql, sql
    assert params["window_hours"] == MOVEMENT_WINDOW_HOURS, params


def test_the_stale_rank_sweep_reads_last_updated(run_task) -> None:
    """A's stamp, for A's reason: "has any writer touched this row"."""
    sql, _ = _phase_a5(run_task()[1])

    assert "last_updated" in sql, sql
    assert "price_changed_at" not in sql, (
        "the rank sweep reads the price-move stamp instead of the write stamp. "
        "A row polled every hour and parked at one rank is being written and "
        "its rank change is honest; the rows here are ones NOTHING has "
        "written (#2024 records that reading as POLLER ALIVE). Statement:\n"
        + sql
    )


def test_the_graded_rank_sweep_does_not_gate_on_a_timestamp(run_task) -> None:
    """A6 is immune to A5 for exactly A2's reason, so it must not re-import it."""
    sql, _ = _phase_a6(run_task()[1])

    assert "resolution_source IS NOT NULL" in sql, sql
    assert "last_updated" not in sql, (
        "the graded RANK sweep gates on a timestamp, which makes it a copy of "
        "A5 that cannot reach the rows it exists for: `backfill_winners` "
        "re-stamps `last_updated` at ~25 sites every six hours, so the deadest "
        "boards in the table look fresh. Statement:\n" + sql
    )
    assert "is_winner" not in sql, (
        "the graded RANK sweep reads `is_winner`, which carries a server "
        "DEFAULT false and holds next to no grading information — 2,536 NULLs "
        "in 3,893,126 rows on production. `resolution_source` is the "
        "predicate, and A2 says so at length. Statement:\n" + sql
    )


def test_both_rank_sweeps_are_bounded_by_their_own_constants(run_task) -> None:
    """Separate constants, so neither can be tuned by moving the other."""
    a5_sql, a5_params = _phase_a5(run_task()[1])
    a6_sql, a6_params = _phase_a6(run_task()[1])

    for sql in (a5_sql, a6_sql):
        assert "LIMIT" in sql, (
            "an unbounded rank sweep: 373,272 rows were retirable when this "
            "shipped, and one UPDATE over them blows the task's 120 s "
            f"soft_time_limit and holds locks against four live pollers:\n{sql}"
        )
    assert a5_params["batch"] == STALE_RANK_BATCH, a5_params
    assert a6_params["batch"] == GRADED_RANK_BATCH, a6_params


def test_the_rank_sweeps_skip_a_stored_zero(run_task) -> None:
    """`!= 0` is load-bearing, and it is where A5/A6 part company with A.

    A clears a stored `0.0` because statement B aggregates `MAX(ABS(delta))`, so
    a surviving zero keeps a market inside that GROUP BY and blocks C from
    lowering it. `rank_change_24h` feeds no aggregate, and every consumer
    already reads 0 and NULL identically — `futures_highlights`
    (`rank_change and rank_change != 0`), `snippet_angles`, and iOS
    `FuturesDetailView` (`rankChange != 0`). Sweeping zeros would rewrite
    millions of rows and change nothing a reader can see.
    """
    for phase in (_phase_a5, _phase_a6):
        sql, _ = phase(run_task()[1])
        assert "rank_change_24h != 0" in sql, (
            "the rank sweep retires stored zeros, which costs a multi-million "
            f"row rewrite for no reader-visible change:\n{sql}"
        )


def test_the_fresh_row_sweeps_retire_the_rank_claim_too(run_task) -> None:
    """A3 and A4 are the ONLY places the pair can be retired together.

    A5 and A6 structurally cannot reach their rows — open, ungraded and freshly
    stamped by a delta-blind price writer, which is the entire reason A3 and A4
    exist — so if they do not take the rank claim with the delta, nothing does.
    """
    for label, phase in (("A3 (self-refuting)", _phase_a3),
                         ("A4 (unobserved prior)", _phase_a4)):
        sql, _ = phase(run_task()[1])
        assert "rank_change_24h = NULL" in sql, (
            f"{label} retires the delta and leaves the rank claim written "
            "beside it by the same writer at the same instant. A5 gates on "
            "`last_updated` and A6 on `resolution_source`; these rows are fresh "
            f"and ungraded, so neither can ever reach them:\n{sql}"
        )


def test_the_rank_sweeps_commit_after_the_delta_sweeps(run_task) -> None:
    """A5/A6 run, and commit, after A-A4 (#10090 part 2: one transaction each).

    A commit between the delta and the rank sweeps can serve a NULL delta beside
    a live rank claim for the seconds between them. That window existed before
    any rank sweep did and closes on the same run; holding every quote row a
    whole run to hide it is what #10090 measured at 68-93 s.
    """
    _, session = run_task()
    _movement_events(session)
    a5_unit, a6_unit = _units(session)[5:7]
    for unit in (a5_unit, a6_unit):
        assert unit[0].startswith("UPDATE futures_outcomes SET rank_change_24h = NULL"), unit
        assert unit[-1] == "COMMIT", unit


def test_the_rank_counters_are_reported_separately(run_task) -> None:
    """A rank row must never be counted into the DELTA drain's counters.

    `expired`/`graded_retired`/`backlog_drained` are how the delta backlog is
    read. Folding rank rows in would make a finished delta drain look like a
    running one forever, since the rank backlog is a different population on a
    different schedule.
    """
    result, _ = run_task([3, 5, 9, 2, STALE_RANK_BATCH, 7, 11, 1])

    assert result["expired"] == 3, result
    assert result["graded_retired"] == 5, result
    assert result["impossible_retired"] == 9, result
    assert result["unobserved_retired"] == 2, result
    assert result["rank_expired"] == STALE_RANK_BATCH, result
    assert result["rank_graded_retired"] == 7, result

    assert result["backlog_drained"] is None, (
        "a full RANK batch reported the DELTA backlog as undrained — the two "
        f"populations drain on different schedules: {result}"
    )
    assert result["rank_backlog_drained"] is False, (
        f"a full rank batch reported the rank backlog drained: {result}"
    )


def test_a_short_rank_batch_reports_the_rank_drain_unverified(run_task) -> None:
    """Short rank sweeps are not proof of drain under `SKIP LOCKED` (#10090)."""
    result, _ = run_task([2, 3, 4, 5, 6, 7, 8, 1])

    assert result["rank_backlog_drained"] is None, result


# ---------------------------------------------------------------------------
# #4079 / A8 + A9 — the sweep PUBLISHES the dated evidence, it does not only
# delete.
#
# Every statement above this point retires a delta. None of them can make the
# AMOUNT a card prints right, and none can cover the ten minutes between a price
# write and the next run. A8 banks one observed price per in-scope outcome with
# the instant it was observed; the copy layer subtracts it at serve time
# (`feed._dated_movement_change`, graded in
# `test_a_today_claim_rests_on_dated_evidence_4079.py`).
#
# These tests pin the WIRING, which is this file's whole job: the right key, the
# same evidentiary bar as A7, the untouched per-write column, and both halves
# inside the one transaction. The row-level semantics need real Postgres and
# live in `tests/integration/test_movement_window_pg.py`.
# ---------------------------------------------------------------------------


def _phase_a8(session: _RecordingSession) -> tuple[str, dict]:
    """The BANK: the statement that writes the dated basis into metadata.

    The shared arm only: #10248's A8-DG carries the eligibility mark and is
    pinned in `test_datagolf_dated_movement_10248.py`.
    """
    from app.utils.futures_market_snapshot import DATED_BASIS_ELIGIBILITY_METADATA_KEY

    for sql, params in session.calls:
        if (
            "UPDATE futures_markets" in sql
            and "jsonb_object_agg" in sql
            and DATED_BASIS_ELIGIBILITY_METADATA_KEY not in sql
        ):
            return sql, params
    raise AssertionError(
        "no statement banks a dated basis, so the copy layer has no evidence "
        "and every movement caption on the site is back to spending a per-write "
        "delta on the word 'today'. Statements seen: " + repr(_statements(session))
    )


def test_the_sweep_banks_a_dated_basis_under_the_key_the_reader_reads(
    run_task,
) -> None:
    """The producer and the consumer must spell the carrier key one way.

    A mismatch here is silent in the worst direction: nothing errors, the bank
    is simply never found, and every card goes quiet about movement with no red
    anywhere. Asserted against the RENDERED statement because the key is
    interpolated rather than bound — `jsonb_build_object` is `VARIADIC "any"`
    and asyncpg cannot infer a bare parameter's type for it.
    """
    from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY

    sql, _ = _phase_a8(run_task()[1])

    assert f"jsonb_build_object('{DATED_BASIS_METADATA_KEY}'" in sql, (
        "the bank is not written under the key `dated_movement_basis` that "
        f"`futures_market_snapshot.dated_movement_basis` reads: {sql}"
    )
    assert "coalesce(fm.market_metadata, '{}'::jsonb)" in sql, (
        "the bank must MERGE into the existing metadata; assigning it would "
        f"destroy every other key on the market: {sql}"
    )


def test_the_bank_stores_an_OBSERVATION_and_never_a_computed_change(
    run_task,
) -> None:
    """A price and an instant, never a delta — this is the between-sweeps fix.

    Bank a computed change and a poll landing thirty seconds later makes it a
    lie until the next run. Bank the basis and the same poll simply makes the
    card's own subtraction come out at the new correct number. A statement that
    banked `current_probability - basis` would pass every other test here.
    """
    sql, _ = _phase_a8(run_task()[1])

    assert "jsonb_build_array( round(q.basis, 6), to_char(" in sql, (
        "the bank cell must be [observed price, observed instant]. A computed "
        f"change here reopens the write-between-sweeps hole: {sql}"
    )
    assert "current_probability -" not in sql and "- obs.basis" not in sql, (
        f"the bank is storing a subtraction rather than an observation: {sql}"
    )


def test_the_bank_applies_A7s_evidentiary_bar_and_not_a_weaker_one(
    run_task,
) -> None:
    """A basis good enough to REFUTE a claim is the bar to STATE one.

    Same window, same minimum age, same single-source rule, same scale guard.
    Two bars here would be two answers to "what did this cost yesterday", and
    the weaker one would always be the one printing.
    """
    sql, params = _phase_a8(run_task()[1])

    assert "obs.sources = 1" in sql, (
        "the bank accepts a multi-source observation. A7 refuses one because it "
        "subtracts a blend from a single constituent's row and a systematic "
        f"offset between two sources would manufacture a move: {sql}"
    )
    assert "obs.foreign_scale IS FALSE" in sql, (
        f"the bank does not refuse a foreign probability scale: {sql}"
    )
    assert "obs.basis IS NOT NULL" in sql, (
        f"the bank does not require that an observation exists at all: {sql}"
    )
    assert params["window_hours"] == MOVEMENT_WINDOW_HOURS
    assert params["basis_age_hours"] == DATED_BASIS_MIN_AGE_HOURS, (
        "the bank accepted a basis younger than half the window — a twenty-"
        "minute-old price cannot date a claim about the day"
    )
    assert isinstance(params["floor"], Decimal), (
        "the floor must be bound as an exact Decimal; a float is strictly "
        "greater than the stored numeric and rows sitting exactly on the floor "
        "would be banked or skipped inconsistently with every sibling statement"
    )
    assert params["floor"] == Decimal(str(MODERATE_MOVEMENT_THRESHOLD))


def test_the_bank_refuses_a_basis_that_was_a_last_trade_on_an_empty_book(
    run_task,
) -> None:
    """#8594 — the one place A8's bar is stricter than A7's, pinned as wiring.

    The row semantics (the Thune and impeachment specimens, the tight-book
    control, the no-book and one-sided rows, the exact-rail boundary) live in
    `tests/integration/test_movement_window_pg.py`. This pins what a double can
    see: the rail is the feed's own constant bound as an exact Decimal, and the
    price test filters the BASIS only — `sources` and `foreign_scale` still read
    every observation, so a second source anywhere in the window still refuses.
    """
    from app.utils.feed_market_quality import FEED_PHANTOM_MIN_SPREAD

    sql, params = _phase_a8(run_task()[1])

    assert isinstance(params["max_spread"], Decimal), (
        "the rail must be bound as an exact Decimal; both book columns are "
        "numeric(5, 4) and a float 0.20 would move a book sitting on the rail"
    )
    assert params["max_spread"] == Decimal(str(FEED_PHANTOM_MIN_SPREAD))
    priced = (
        "((s.yes_bid IS NULL AND s.yes_ask IS NULL) "
        "OR s.yes_ask - s.yes_bid < :max_spread)"
    )
    assert sql.count(f"FILTER (WHERE {priced})") == 2, (
        "the basis and its instant must BOTH come from priced observations; "
        f"one without the other banks a price with another row's stamp: {sql}"
    )
    assert "count(DISTINCT s.bookmaker) AS sources" in sql, (
        f"the single-source count must still read every observation: {sql}"
    )


def test_the_bank_is_scoped_to_rows_a_reader_can_actually_see(run_task) -> None:
    """Only rows that MAKE a claim get evidence banked for them.

    Open market, non-null delta at or above the card floor. Widening this would
    bank the whole book into a size-capped shared load artifact for markets
    whose cards say nothing.
    """
    sql, _ = _phase_a8(run_task()[1])

    assert "m.status = 'open'" in sql, f"the bank is not scoped to open markets: {sql}"
    assert "abs(fo.probability_change_24h) >= :floor" in sql, (
        f"the bank is not scoped to rows at or above the card floor: {sql}"
    )
    assert "LIMIT :batch" in sql, (
        f"the bank is unbounded and can blow the task's soft_time_limit: {sql}"
    )
    assert "ORDER BY max(abs(q.delta)) DESC" in sql, (
        "if the batch ever binds, the markets that go unbanked must be the ones "
        f"whispering, not the ones shouting a number at page one: {sql}"
    )


def test_the_bank_never_writes_the_per_write_column(run_task) -> None:
    """🔴 The column keeps its meaning and every one of its other readers.

    `max_movement_24h`, `/api/futures/movers`' ranking and
    `compute_futures_highlight`'s CHOICE of which outcome a card names all key
    on `probability_change_24h`. Writing the windowed number into it — which is
    the obvious shortcut and the one A4 and A7 both refused — would silently
    convert a per-write column into a windowed one for the whole served book.
    """
    sql, _ = _phase_a8(run_task()[1])

    assert "SET probability_change_24h" not in sql, (
        f"the bank rewrote the per-write column instead of publishing beside it: {sql}"
    )
    assert "UPDATE futures_outcomes" not in sql


def test_an_unchanged_bank_is_not_rewritten(run_task) -> None:
    """`IS DISTINCT FROM` is a bloat guard, not an optimisation.

    A basis moves only when an observation ages out of the window — roughly
    seven times a day per outcome — while this task runs every ten minutes.
    Without the guard, 144 runs a day would rewrite ~1,495 JSONB cells apiece
    for no change.
    """
    from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY

    sql, _ = _phase_a8(run_task()[1])

    assert (
        f"(fm.market_metadata -> '{DATED_BASIS_METADATA_KEY}') IS DISTINCT FROM "
        "bank.payload" in sql
    ), f"every run rewrites every banked market: {sql}"


def test_a_market_out_of_claim_scope_loses_its_bank(run_task) -> None:
    """A9. The reader already fails closed on a stale bank — this is the carrier.

    A basis only ever gets older, so a bank nobody refreshes ages out of the
    window and the card stops saying "today" by itself. A9 is therefore about
    cost, not truth: without it every market that ever made a movement claim
    keeps a dead cell riding the size-capped shared load artifact for good.
    """
    from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY

    statements = _dated_basis_statements(run_task()[1])
    assert len(statements) == 2, (
        "expected BOTH dated-basis statements — the bank and the unbank. "
        f"got {len(statements)}: {statements}"
    )

    unbank = [s for s in statements if "jsonb_object_agg" not in s]
    assert unbank, f"nothing ever removes a dead bank: {statements}"
    sql = unbank[0]

    assert f"fm.market_metadata - CAST('{DATED_BASIS_METADATA_KEY}' AS text)" in sql, (
        f"the unbank must delete only its own key, never the metadata: {sql}"
    )
    assert f"jsonb_exists(fm_cand.market_metadata, '{DATED_BASIS_METADATA_KEY}')" in sql, (
        f"the unbank is not scoped to markets that actually carry a bank: {sql}"
    )
    assert "WHERE id > :unbank_cursor" in sql and "ORDER BY id ASC LIMIT :unbank_page_size" in sql, (
        f"the unbank must walk by PK cursor in bounded pages: {sql}"
    )
    assert "LIMIT :unbank_batch" in sql and "FOR NO KEY UPDATE OF fm_cand SKIP LOCKED" in sql, (
        f"the unbank must stay batched and non-blocking: {sql}"
    )
    assert "NOT EXISTS" in sql and "abs(fo.probability_change_24h) >= :floor" in sql, (
        "the unbank must fire exactly when the market has left claim scope, on "
        f"the same predicate the bank selects with: {sql}"
    )


def test_the_bank_commits_after_the_atomic_core_and_before_the_warm(run_task) -> None:
    """Core quote locks release before bank maintenance, and bank commits before A9."""
    _, session = run_task()
    _movement_events(session)
    events = session.events
    commits = [i for i, event in enumerate(events) if event == "COMMIT"]
    banked = [i for i, event in enumerate(events) if "jsonb_object_agg" in event]
    assert len(banked) == 2, events
    assert commits[-3] < min(banked) <= max(banked) < commits[-2], events
    assert all(
        "UPDATE futures_markets" in event
        for event in events[commits[-3] + 1:commits[-2]]
    )
    assert any(
        "UPDATE futures_markets" in event and "jsonb_object_agg" not in event
        for event in events[commits[-2] + 1:commits[-1]]
    )
    assert session.warm_snapshots == [events], session.warm_snapshots


def test_bank_failure_rolls_back_and_warms_committed_core_then_propagates(run_task) -> None:
    with pytest.raises(RuntimeError, match="bank failed"):
        run_task(fail_bank=True)
    session = run_task.last_session
    events = session.events
    assert events.count("COMMIT") == 9, events
    assert events[-1] == "ROLLBACK", events
    core_commit = max(i for i, event in enumerate(events) if event == "COMMIT")
    assert "SET max_movement_24h = NULL" in events[core_commit - 1], events
    assert "jsonb_object_agg" in events[core_commit + 1], events
    assert session.warm_snapshots == [events], session.warm_snapshots


def test_the_bank_runs_after_every_retirement_and_the_committed_recompute(
    run_task,
) -> None:
    """Order is load-bearing in both directions.

    AFTER the retirements and B/C commit, so the expensive metadata scans
    read coherent committed movement without holding outcome quote locks.
    """
    events = _statements(run_task()[1])
    sweeps = [i for i, s in enumerate(events) if "UPDATE futures_outcomes" in s]
    bank = next(i for i, s in enumerate(events) if "jsonb_object_agg" in s)
    recompute = next(i for i, s in enumerate(events) if "max_movement_24h = sub.max_mv" in s)

    assert max(sweeps) < recompute < bank, (
        f"the bank is out of order — sweeps={sweeps} bank={bank} "
        f"recompute={recompute}: {events}"
    )


def test_every_retirement_bounds_its_own_idle_time(run_task):
    """#10090 part 2: a worker that dies inside a chunk cannot hold its rows.

    Each retirement transaction arms `MOVEMENT_CHUNK_IDLE_TIMEOUT_MS` beside its
    lock budget, before it takes a row, so Postgres ends a backend whose client
    went quiet between the chunk's UPDATE and its COMMIT.
    """
    from app.tasks import MOVEMENT_CHUNK_IDLE_TIMEOUT_MS

    _, session = run_task()
    retirements_and_tail = session.lock_budgets[:7] + session.lock_budgets[8:]
    assert [pos for pos, _ in session.idle_budgets] == [
        pos for pos, _ in retirements_and_tail
    ], (
        session.idle_budgets, session.lock_budgets,
    )
    assert all(
        params == {"ms": f"{MOVEMENT_CHUNK_IDLE_TIMEOUT_MS}ms"}
        for _, params in session.idle_budgets
    ), session.idle_budgets


def test_the_prepare_reads_bound_is_transaction_local_so_no_later_transaction_inherits_it(
    run_task, monkeypatch,
):
    """Both `set_config` calls must pass `is_local = true`. A session-level bound
    outlives the prepare read's transaction: the local restore ends with that
    transaction and puts the cut value back, so every later chunk UPDATE, the
    tail and the pooled connection would run under it."""
    seen = []
    real_execute = _RecordingSession.execute

    async def _execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "set_config('statement_timeout'" in sql:
            seen.append(sql)
        return await real_execute(self, stmt, params)

    monkeypatch.setattr(_RecordingSession, "execute", _execute)
    run_task()

    # bound + restore for seven prepare reads (14), plus transaction-local
    # bounds on A10, A3, bank, and isolated A9 (18 total).
    assert len(seen) == 18, seen
    assert all(sql.endswith(", true)") for sql in seen), seen


# ---------------------------------------------------------------------------
# B-5 (worker audit 2026-11-06): five light runs an hour, one heavy run, and
# the full recompute in chunks that a blocked market row cannot throw away.
# ---------------------------------------------------------------------------


class _LockNotAvailable(Exception):
    """asyncpg's `LockNotAvailableError`, as `is_lock_timeout` reads it."""

    sqlstate = "55P03"


def test_a_light_run_skips_the_snapshot_scans_and_the_full_recompute(run_task):
    result, session = run_task(heavy=False)

    labels = [re.search(r"movement prepare: (\w+)", sql).group(1)
              for _, sql, _ in session.prepares]
    assert labels == ["A", "A2", "A5", "A6"], labels  # the cheap sweeps, in order
    assert not [sql for sql in session.events if "movement recompute" in sql]
    writes = [s for s in session.events if s.startswith("UPDATE futures_outcomes")]
    assert len(writes) == 5, writes  # A, A2, A3, A5, A6 — never A4 or A7
    assert not any("obs.lo" in s for s in writes), writes
    assert "unpriced_opening_ids" in session.events[0], session.events  # A10 runs
    assert len(_dated_basis_statements(session)) == 2, session.calls  # banks run
    assert session.warm_snapshots, "the movers warm never ran"
    assert result["heavy_pass"] is False
    assert result["recompute_candidates"] == 0
    assert result["recompute_lock_skipped"] == 0
    assert result["unobserved_retired"] == 0 and result["contradicted_retired"] == 0
    # Skipped by design, not stopped by the budget: nothing is deferred.
    assert result["retire_deferred"] == {}, result


def test_a_heavy_run_reports_itself_and_its_recompute_candidates(run_task):
    result, _ = run_task()
    assert result["heavy_pass"] is True
    assert result["recompute_candidates"] == 1
    assert result["recompute_lock_skipped"] == 0


def test_the_full_recompute_commits_each_chunk_and_a_blocked_chunk_alone_waits(
    run_task, monkeypatch,
):
    import app.tasks as tasks_mod

    monkeypatch.setattr(tasks_mod, "MOVEMENT_RETIRE_CHUNK", 2)
    real_init = _RecordingSession.__init__
    real_execute = _RecordingSession.execute

    def _init(self, *a, **k):
        real_init(self, *a, **k)
        self.prepared_ids = {label: ids[:1] for label, ids in self.prepared_ids.items()}
        self.prepared_ids["RECOMPUTE"] = [21, 22, 23, 24, 25]

    async def _execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "movement recompute" in sql and (params or {}).get("market_ids") == [23, 24]:
            raise _LockNotAvailable("canceling statement due to lock timeout")
        return await real_execute(self, stmt, params)

    monkeypatch.setattr(_RecordingSession, "__init__", _init)
    monkeypatch.setattr(_RecordingSession, "execute", _execute)
    result, session = run_task()

    chunks = [
        p["market_ids"] for sql, p in session.calls
        if "movement recompute" in sql and "= NULL" not in sql
    ]
    assert chunks == [[21, 22], [25]], chunks  # [23, 24] never reached the log
    assert result["recompute_candidates"] == 5
    assert result["recompute_lock_skipped"] == 2
    # Each chunk is its own transaction under the 500 ms wait bound: the
    # blocked one rolled back alone, and the run still banked and warmed.
    assert "ROLLBACK" in session.events
    assert len(_dated_basis_statements(session)) == 2, session.calls
    assert session.warm_snapshots


def test_the_full_recompute_starts_nothing_past_its_deadline(run_task, monkeypatch):
    import app.tasks as tasks_mod

    from app.tasks import MOVEMENT_RECOMPUTE_DEADLINE_SECONDS

    clock = iter([0.0])
    monkeypatch.setattr(
        tasks_mod, "_movement_run_clock",
        lambda: next(clock, float(MOVEMENT_RECOMPUTE_DEADLINE_SECONDS)),
    )
    result, session = run_task()

    assert session.prepares == [], session.prepares
    assert not [sql for sql in session.events if "movement recompute" in sql]
    assert result["retire_deferred"]["RECOMPUTE"] is None, result
    assert len(_dated_basis_statements(session)) == 2, session.calls
    assert MOVEMENT_RECOMPUTE_DEADLINE_SECONDS < 120  # inside the soft limit


def test_the_beat_runs_light_five_times_and_heavy_once_an_hour():
    from app.tasks import MOVEMENT_HEAVY_MINUTE, celery_app

    beats = celery_app.conf.beat_schedule
    light, heavy = beats["update-max-movement"], beats["update-max-movement-heavy"]
    assert light["task"] == heavy["task"] == "app.tasks.update_max_movement"
    assert light["kwargs"] == {"heavy": False}
    assert heavy["kwargs"] == {"heavy": True}
    assert heavy["schedule"].minute == {MOVEMENT_HEAVY_MINUTE}
    assert light["schedule"].minute == {0, 10, 30, 40, 50}
    # Together still every ten minutes, and never both in one minute.
    assert light["schedule"].minute | heavy["schedule"].minute == set(range(0, 60, 10))
    assert not light["schedule"].minute & heavy["schedule"].minute
    assert light["options"]["queue"] == heavy["options"]["queue"] == "background"
