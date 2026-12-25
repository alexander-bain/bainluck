"""CAL-P003 — the NEVER-GRADED Polymarket cohort admitted to the CLOB rail.

Production measurement 2026-08-07 that motivates these tests: 273,438 resolved
Polymarket outcomes (~133,576 markets) carry NO resolution_source at all, so
`is_winner` is still the column DEFAULT False. precompute_calibration reads that
as UNKNOWN truth (`is_no_winner_market`) and holds them off the published curve —
246,489 of them (90.1%) already have a calibration price, i.e. they are priced
forecasts we simply never graded.

The CLOB drain could already grade them (same venue, same mapper), but its
candidate predicate silently excluded the entire class: `bool_or(resolution_source
= ANY('pass2_loser','all_losers'))` over all-NULL sources evaluates to NULL, never
TRUE, so the HAVING drops every row. These tests pin the fix, and pin that the
existing cohort's predicate did not move.
"""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.tasks import clob_resolve
from app.tasks.clob_resolve import (
    _COHORT_DROPPED,
    _COHORT_NEVER_GRADED,
    _WRITE_SOURCE_NEVER_GRADED,
    _cohort_having,
    _cohort_params,
    _load_cohort,
    _load_cohort_stratified,
)
from app.utils.resolution_authority import (
    CALIBRATION_TRUTH_ELIGIBLE_SOURCES,
    authority_tier,
    is_calibration_truth_eligible,
)


# ---------------------------------------------------------------------------
# The cohort predicate
# ---------------------------------------------------------------------------


def test_never_graded_predicate_requires_every_outcome_sourceless():
    """bool_and(... IS NULL): a partially-graded market is NOT this cohort.

    bool_or would admit a market where one outcome was already authoritatively
    graded, and the drain would then rewrite alongside a standing authority.
    """
    having = _cohort_having(_COHORT_NEVER_GRADED)
    assert "bool_and(fo.resolution_source IS NULL)" in having
    assert "bool_or(fo.resolution_source" not in having


def test_never_graded_predicate_still_only_looks_at_uncrowned_markets():
    """Shared with the dropped cohort: never touch a market that has a winner."""
    assert "bool_or(fo.is_winner) IS NOT TRUE" in _cohort_having(_COHORT_NEVER_GRADED)


def test_dropped_cohort_predicate_is_unchanged():
    """Regression guard: admitting a new cohort must not move the existing one."""
    having = _cohort_having(_COHORT_DROPPED)
    assert "bool_or(fo.resolution_source = ANY(:srcs))" in having
    assert "bool_and" not in having


def test_unknown_cohort_falls_back_to_dropped_not_to_the_wider_class():
    """Fail CLOSED: a typo must never silently widen the write population."""
    assert _cohort_having("nonsense") == _cohort_having(_COHORT_DROPPED)


def test_srcs_bind_param_present_exactly_when_the_sql_references_it():
    """A `:srcs` in the SQL with no bind (or vice versa) raises at execute time."""
    for cohort in (_COHORT_DROPPED, _COHORT_NEVER_GRADED, "nonsense"):
        sql = _cohort_having(cohort)
        params = _cohort_params(cohort)
        assert (":srcs" in sql) == ("srcs" in params), cohort


def test_never_graded_cohort_takes_no_srcs_param():
    assert _cohort_params(_COHORT_NEVER_GRADED) == {}


# ---------------------------------------------------------------------------
# The cohort is reachable from both loaders (the drain's and Batch-0's)
# ---------------------------------------------------------------------------


def test_both_loaders_accept_a_cohort_and_default_to_dropped():
    """Default-unchanged: every existing caller keeps the old population."""
    for fn in (_load_cohort, _load_cohort_stratified):
        sig = inspect.signature(fn)
        assert sig.parameters["cohort"].default == _COHORT_DROPPED, fn.__name__


def test_loaders_build_their_having_from_the_shared_helper():
    """Producer/Batch-0 drift is the failure mode: one predicate, two callers."""
    for fn in (_load_cohort, _load_cohort_stratified):
        src = inspect.getsource(fn)
        assert "_cohort_having(cohort)" in src, fn.__name__
        assert "_cohort_params(cohort)" in src, fn.__name__


# ---------------------------------------------------------------------------
# Write-source registration (binding spec lines 22/23/25)
# ---------------------------------------------------------------------------


def test_new_write_source_is_tier3_authoritative():
    assert authority_tier(_WRITE_SOURCE_NEVER_GRADED) == 3


def test_new_write_source_may_grade_the_curve():
    """Spec line 23 — the whole point is re-entering the curve. Sources fail
    CLOSED, so an unregistered name would be silently curve-ineligible."""
    assert is_calibration_truth_eligible(_WRITE_SOURCE_NEVER_GRADED)
    assert _WRITE_SOURCE_NEVER_GRADED in CALIBRATION_TRUTH_ELIGIBLE_SOURCES


def test_new_write_source_is_distinct_from_the_existing_clob_sources():
    """Spec line 25 — this cohort must be revertible in ONE predicate without
    also reverting the #989 cohort."""
    assert _WRITE_SOURCE_NEVER_GRADED not in ("clob_authoritative", "clob_ordinal")


# ---------------------------------------------------------------------------
# Batch-0 stays dry-run until the cohort is blessed (Amendment-1 precedent)
# ---------------------------------------------------------------------------


def test_never_graded_cohort_is_reachable_only_by_explicit_argument():
    """CAL-P065 (#1912) — the deliberate, test-visible act this test asked for.

    It used to read:

        drain_src = inspect.getsource(clob_resolve.clob_resolve_drain)
        assert _COHORT_NEVER_GRADED not in drain_src
        assert _WRITE_SOURCE_NEVER_GRADED not in drain_src

    and it said of itself: *"If a later queue wires it up, this test is the
    deliberate, test-visible act that records it."* This is that queue.

    Worth recording HOW it behaved when the wiring actually landed, because it
    is the argument for the whole behavioral-specimen turn. The drain gained a
    ``cohort`` parameter that reaches the never-graded population — the exact
    change the test existed to catch — and the test **passed anyway**. It greps
    for the string VALUES (``"never_graded"``, ``"clob_never_graded"``), which
    a parameter named ``cohort`` never spells. It would equally have failed on
    a comment that merely mentioned the words. A source-string test is blind to
    the change it was written for and loud about changes that do not matter.

    So the property is now stated as behaviour: the default is the dropped
    cohort, the wider cohort requires someone to ASK for it by name, and an
    unrecognised value falls back closed. The write half is guarded by the
    specimen suite (``tests/test_pm_market_ownership.py``), which drives the
    real function and asserts on the UPDATE it issues.
    """
    from app.tasks import clob_resolve

    sig = inspect.signature(clob_resolve.clob_resolve_drain)
    assert sig.parameters["cohort"].default == _COHORT_DROPPED

    # Reachable — but only by naming it.
    assert _cohort_having(_COHORT_NEVER_GRADED) != _cohort_having(_COHORT_DROPPED)
    assert "bool_and(fo.resolution_source IS NULL)" in _cohort_having(
        _COHORT_NEVER_GRADED
    )

    # And the 25,264-market write stays an attended apply: the never-graded
    # write source is not in the drain's default tiers, so no beat can reach it.
    assert _WRITE_SOURCE_NEVER_GRADED not in clob_resolve._DEFAULT_WRITE_TIERS


def test_batch0_writes_nothing():
    from app.tasks import clob_resolve

    src = inspect.getsource(clob_resolve.clob_never_graded_batch0)
    assert "UPDATE" not in src.upper()
    assert "session.commit" not in src


def test_batch0_uses_the_stratified_loader_on_the_new_cohort():
    """Amendment-1 condition 1: the sample must span ingestion vintages, or the
    yield estimate is just a reading of the newest poller version."""
    from app.tasks import clob_resolve

    src = inspect.getsource(clob_resolve.clob_never_graded_batch0)
    assert "_load_cohort_stratified" in src
    assert "cohort=_COHORT_NEVER_GRADED" in src


# ---------------------------------------------------------------------------
# #1912 — the scheduled writer, driven end to end over an in-memory table
# ---------------------------------------------------------------------------


class _Out:
    def __init__(self, rows=(), scalar=None, rowcount=0):
        self._rows, self._scalar, self.rowcount = list(rows), scalar, rowcount

    def all(self):
        return self._rows

    def scalar(self):
        return self._scalar


class _Table:
    """Markets and their legs. Answers the drain's own statements.

    The page's filters are read off the statement AND its binds: a page with no
    window bind is not filtered by date, one with no HAVING for ungraded legs is
    not filtered by grade. So dropping either rule in the source changes who is
    picked here.
    """

    def __init__(self):
        self.markets, self.legs, self._pending = {}, {}, []
        self.before_write = None

    def add(self, mid, age_days, legs, name="Will the Otters win the Lantern Cup?"):
        cid = f"0x{mid:040x}"
        now = datetime.now(timezone.utc)
        self.markets[mid] = SimpleNamespace(
            id=mid, cond_id=cid, market_name=name, created_at=now,
            resolution_date=now - timedelta(days=age_days), event_linked=False,
        )
        self.legs[mid] = [
            {"id": mid * 10 + i, "market_id": mid, "name": leg_name,
             "external_id": f"{cid}{suffix}", "won": won, "src": src}
            for i, (leg_name, suffix, won, src) in enumerate(legs)
        ]
        return cid

    def grades(self, mid):
        return [(leg["won"], leg["src"]) for leg in self.legs[mid]]

    def _page(self, sql, p):
        rows = []
        for m in sorted(self.markets.values(), key=lambda m: -m.id):
            legs = self.legs[m.id]
            if any(leg["won"] for leg in legs):
                continue
            if "bool_and(fo.resolution_source IS NULL)" in sql:
                if any(leg["src"] is not None for leg in legs):
                    continue
            elif not any(leg["src"] in p["srcs"] for leg in legs):
                continue
            if "fm.resolution_date >= :resolved_since" in sql and (
                m.resolution_date < p["resolved_since"]
            ):
                continue
            if "fm.resolution_date <= :resolved_until" in sql and (
                m.resolution_date > p["resolved_until"]
            ):
                continue
            if "before" in p and m.id >= p["before"]:
                continue
            rows.append(m)
        return rows[: p["lim"]]

    async def execute(self, stmt, params=None):
        sql, p = " ".join(str(stmt).split()), dict(params or {})
        if "statement_timeout" in sql:
            return _Out()
        if "count(*)" in sql:
            return _Out(scalar=7)
        if sql.startswith("UPDATE futures_outcomes"):
            if self.before_write:
                self.before_write()
            hit = [
                leg for legs in self.legs.values() for leg in legs
                if leg["id"] in (p["win_id"], p["lose_id"])
                and ("resolution_source IS NULL" not in sql or leg["src"] is None)
                and ("is_winner IS NOT TRUE" not in sql or leg["won"] is not True)
            ]
            self._pending = [(leg, leg["id"] == p["win_id"], p["src"]) for leg in hit]
            return _Out(rowcount=len(hit))
        if "FROM futures_outcomes" in sql:
            return _Out([SimpleNamespace(**leg) for mid in p["ids"]
                         for leg in self.legs[mid]])
        return _Out(self._page(sql, p))

    async def commit(self):
        for leg, won, src in self._pending:
            leg["won"], leg["src"] = won, src
        self._pending = []

    async def rollback(self):
        self._pending = []


class _Clob:
    """The venue. `winner` is a token label, or None for a void."""

    def __init__(self):
        self.answers, self.asked = {}, []

    def settle(self, cid, winner, question="Will the Otters win the Lantern Cup?"):
        self.answers[cid] = {"question": question, "tokens": [
            {"outcome": "Yes", "winner": winner == "Yes"},
            {"outcome": "No", "winner": winner == "No"},
        ]}

    async def get_clob_market_by_condition(self, cid):
        self.asked.append(cid)
        return self.answers.get(cid)

    async def close(self):
        pass


class _Redis:
    def __init__(self, down=False):
        self.kv, self.down = {}, down

    def get(self, key):
        if self.down:
            raise ConnectionError("down")
        return self.kv.get(key)

    def set(self, key, value):
        self.kv[key] = value

    def delete(self, key):
        self.kv.pop(key, None)


UNGRADED = [("Yes", "_yes", False, None), ("No", "_no", False, None)]
HEURISTIC = [("Yes", "_yes", False, "pass2_loser"), ("No", "_no", False, "pass2_loser")]


@pytest.fixture
def rail(monkeypatch):
    table, clob, redis = _Table(), _Clob(), _Redis()

    class _Ctx:
        async def __aenter__(self):
            return table

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr("app.tasks.base.get_task_session", lambda *a, **k: _Ctx())
    monkeypatch.setattr(
        "app.services.polymarket_api.PolymarketAPIService", lambda *a, **k: clob)
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda *a, **k: redis)
    return SimpleNamespace(table=table, clob=clob, redis=redis)


def _writer(**kw):
    return clob_resolve.clob_resolve_drain(
        **{"limit": 300, "cohort": _COHORT_NEVER_GRADED, **kw})


@pytest.mark.asyncio
async def test_a_market_that_settled_last_week_is_graded_under_its_own_label(rail):
    rail.clob.settle(rail.table.add(101, 7, UNGRADED), "No")

    out = await _writer()

    assert rail.table.grades(101) == [
        (False, "clob_never_graded"), (True, "clob_never_graded")]
    assert (out["written"], out["written_total"]) == (1, 1)
    assert rail.redis.kv[clob_resolve._NEVER_GRADED_WRITTEN_KEY] == "1"


@pytest.mark.asyncio
async def test_only_the_last_thirty_days_and_only_wholly_ungraded_markets(rail):
    """The control: everything the writer must leave alone, in one table."""
    keep = {
        102: (60, UNGRADED),    # the old backlog: the attended repair's
        103: (-20, UNGRADED),   # its resolution date has not come yet
        104: (7, [("Yes", "_yes", True, None), ("No", "_no", False, None)]),
        105: (7, [("Yes", "_yes", False, "api_settlement"), ("No", "_no", False, None)]),
        106: (7, HEURISTIC),    # the dropped cohort: the other drain's
    }
    for mid, (age, legs) in keep.items():
        rail.clob.settle(rail.table.add(mid, age, legs), "Yes")
    before = {mid: rail.table.grades(mid) for mid in keep}
    rail.clob.settle(rail.table.add(101, 7, UNGRADED), "Yes")

    out = await _writer()

    assert rail.clob.asked == [rail.table.markets[101].cond_id]
    assert {mid: rail.table.grades(mid) for mid in keep} == before
    assert out["written"] == 1


@pytest.mark.asyncio
async def test_a_void_and_an_unclear_answer_stay_ungraded(rail):
    rail.clob.settle(rail.table.add(101, 3, UNGRADED), None)
    rail.clob.settle(
        rail.table.add(102, 3, UNGRADED), "Yes", question="Will it snow in July?")

    out = await _writer()

    assert out["void"] == 1 and out["integrity_skipped"] == 1 and out["written"] == 0
    assert rail.table.grades(101) == rail.table.grades(102) == [(False, None)] * 2


@pytest.mark.asyncio
async def test_a_leg_graded_while_we_asked_is_not_written_over(rail):
    rail.clob.settle(rail.table.add(101, 3, UNGRADED), "Yes")
    leg = rail.table.legs[101][1]
    rail.table.before_write = lambda: leg.update(won=True, src="api_settlement")

    out = await _writer()

    assert rail.table.grades(101) == [(False, None), (True, "api_settlement")]
    assert out["changed_meanwhile"] == 1 and out["written"] == 0


@pytest.mark.asyncio
async def test_a_market_with_a_third_leg_is_not_written(rail):
    rail.clob.settle(
        rail.table.add(101, 3, UNGRADED + [("Draw", "", False, None)]), "Yes")
    out = await _writer()
    assert out["not_a_pair"] == 1
    assert rail.table.grades(101) == [(False, None)] * 3


@pytest.mark.asyncio
async def test_it_stops_at_the_first_batch_cap_and_keeps_its_place(rail):
    for mid in (101, 102, 103):
        rail.clob.settle(rail.table.add(mid, 3, UNGRADED), "Yes")
    cap = clob_resolve._NEVER_GRADED_FIRST_BATCH_CAP
    rail.redis.kv[clob_resolve._NEVER_GRADED_WRITTEN_KEY] = str(cap - 1)

    first = await _writer()
    assert (first["written"], first["held_by_cap"]) == (1, 2)
    assert first["written_total"] == cap
    assert clob_resolve._CURSOR_KEY_NEVER_GRADED not in rail.redis.kv

    rail.clob.asked.clear()
    second = await _writer()
    assert rail.clob.asked == [] and second["written"] == 0
    assert second["terminal_reason"] == f"first_batch_cap_reached={cap}"


@pytest.mark.asyncio
async def test_without_the_count_nothing_is_asked_or_written(rail):
    rail.clob.settle(rail.table.add(101, 3, UNGRADED), "Yes")
    rail.redis.down = True
    out = await _writer()
    assert rail.clob.asked == [] and out["written"] == 0 and out["errors"]
    assert rail.table.grades(101) == [(False, None)] * 2


@pytest.mark.asyncio
async def test_the_old_drain_keeps_its_set_its_cursor_and_its_label(rail):
    """The dropped cohort has no window: a 60-day-old market is still its work."""
    rail.clob.settle(rail.table.add(101, 60, HEURISTIC), "Yes")
    rail.clob.settle(rail.table.add(102, 3, UNGRADED), "Yes")
    rail.redis.kv[clob_resolve._CURSOR_KEY_NEVER_GRADED] = "55"

    out = await clob_resolve.clob_resolve_drain(limit=1)

    assert rail.table.grades(101) == [
        (True, "clob_authoritative"), (False, "clob_authoritative")]
    assert rail.table.grades(102) == [(False, None)] * 2
    assert rail.redis.kv[clob_resolve._CURSOR_KEY] == "101"
    assert rail.redis.kv[clob_resolve._CURSOR_KEY_NEVER_GRADED] == "55"
    assert out["owned_backlog"] == 7


@pytest.mark.asyncio
async def test_a_dry_run_writes_nothing_and_does_not_move_the_writers_place(rail):
    rail.clob.settle(rail.table.add(101, 3, UNGRADED), "Yes")
    out = await _writer(dry_run=True, limit=1)
    assert out["resolved_direct"] == 1 and out["written"] == 0
    assert rail.table.grades(101) == [(False, None)] * 2
    assert clob_resolve._CURSOR_KEY_NEVER_GRADED not in rail.redis.kv


def test_the_schedule_runs_the_never_graded_writer_four_times_a_day(monkeypatch):
    import app.tasks as tasks

    entry = tasks.celery_app.conf.beat_schedule["clob-never-graded-forward"]
    assert entry["task"] == "app.tasks.clob_never_graded_forward"
    assert entry["kwargs"] == {"limit": 300, "dry_run": False}
    assert entry["options"]["queue"] == "background"
    assert len(entry["schedule"].hour) * len(entry["schedule"].minute) == 4

    seen = {}
    monkeypatch.setattr(
        clob_resolve, "clob_resolve_drain", lambda **kw: seen.update(kw) or kw)
    monkeypatch.setattr(tasks, "_tracked_run", lambda name, run: name)
    assert tasks.clob_never_graded_forward.run() == "clob_never_graded_forward"
    assert seen["cohort"] == _COHORT_NEVER_GRADED
    assert seen["write_tiers"] == clob_resolve._DEFAULT_WRITE_TIERS
