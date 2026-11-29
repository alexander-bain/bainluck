"""Unit and contract tests for #13573 search < 2s optimizations."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.utils import pregame_projection as pp_mod
from app.utils import serve_fold_absorbed as sfa_mod
from app.utils import unified_game_read as ugr_mod

_T0 = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)


# ── Fix 1: Narrow time-window list predicate + multi-group UNION CTE ──────────


def test_coalesced_list_time_predicate_preserves_up_to_64_windows():
    dates_25 = [_T0 + timedelta(days=i * 2) for i in range(25)]
    dates_50 = [_T0 + timedelta(days=i * 2) for i in range(50)]
    dates_65 = [_T0 + timedelta(days=i * 2) for i in range(65)]

    pred_25 = sfa_mod._coalesced_list_time_predicate(dates_25)
    pred_50 = sfa_mod._coalesced_list_time_predicate(dates_50)
    pred_65 = sfa_mod._coalesced_list_time_predicate(dates_65)

    # 25 and 50 distinct windows keep per-game BETWEEN clauses (>=25 / >=50 clauses + midnights)
    assert len(pred_25.clauses) >= 25
    assert len(pred_50.clauses) >= 50
    # 65 disjoint windows collapse cleanly to 1 envelope + midnight exact matches
    assert len(pred_65.clauses) == 2


@pytest.mark.asyncio
async def test_fetch_external_candidates_batch_uses_union_cte_only_on_pg_multi_group():
    executed_sql: list[str] = []

    class _FakeResult:
        def __init__(self, rows=None):
            self._rows = rows or []

        def all(self):
            return self._rows

        def scalars(self):
            return self

    async def _capture_execute(stmt, *args, **kwargs):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        executed_sql.append(sql)
        if "FROM sports" in sql and "ugr_ext_cand" not in sql:
            return _FakeResult([(1, "basketball_nba"), (2, "icehockey_nhl")])
        return _FakeResult([])

    fake_sync = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        sync_session=SimpleNamespace(bind=fake_sync),
    )

    page = [
        SimpleNamespace(
            id=1,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Los Angeles Lakers",
            away_team_name="Boston Celtics",
            commence_time=_T0,
        ),
        SimpleNamespace(
            id=2,
            sport_id=2,
            sport=SimpleNamespace(key="icehockey_nhl"),
            home_team_name="Los Angeles Kings",
            away_team_name="Boston Bruins",
            commence_time=_T0 + timedelta(days=5),
        ),
    ]
    # Pretend fake_db is AsyncSession for _is_postgres_session check
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db, page, sport_key_fallback=None, include_same_league_external=True
        )

    assert len(executed_sql) == 2
    assert "ugr_ext_cand" in executed_sql[1]
    assert "UNION" in executed_sql[1]
    cte_section = executed_sql[1].split("SELECT events.id, events.")[0]
    arms = [arm for arm in cte_section.split("UNION") if "FROM events" in arm]
    assert len(arms) >= 2
    for arm in arms:
        assert "events.status NOT IN" in arm
        assert "provenance:duplicate-of:" in arm
        assert "win_probability_sources" in arm
        assert "opening_home_probability" in arm

    # Single group falls back cleanly without ugr_ext_cand CTE
    executed_sql.clear()
    single_page = [
        SimpleNamespace(
            id=1,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Los Angeles Lakers",
            away_team_name="Boston Celtics",
            commence_time=_T0,
        )
    ]
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db,
            single_page,
            sport_key_fallback=None,
            include_same_league_external=True,
        )

    assert len(executed_sql) == 2
    assert "ugr_ext_cand" not in executed_sql[1]


# ── Fix 2: #12337 single-clock seek inside PREGAME_PROJECTION_SQL ─────────────


def test_pregame_projection_sql_uses_single_clock_seek_and_preserves_contracts():
    sql = pp_mod.PREGAME_PROJECTION_SQL
    assert "s.captured_at = (" in sql
    assert "ORDER BY s.captured_at DESC, s.id DESC" in sql
    assert "LIMIT 1" in sql
    # Both outer and inner WHERE keep exact `AND s.captured_at < k.cutoff` spelling
    # so `test_pregame_projection_pg_11296.py`'s `.replace(...)` removes both.
    assert sql.count("AND s.captured_at < k.cutoff") == 2
    assert "AND s.captured_at < k.cutoff" not in sql.replace(
        "AND s.captured_at < k.cutoff", ""
    )


# ── Fix 3: Finished TTL 6h + parallel cold odds chunks + pool headroom guard ──


def test_unified_finished_odds_cache_ttl_is_six_hours():
    assert ugr_mod.UNIFIED_ODDS_CACHE_TTL_FINISHED_SECONDS == 6 * 3600


def test_parallel_pool_headroom_ok_respects_reserve_and_missing_pool():
    ok_pool = SimpleNamespace(checkedout=lambda: 2, size=lambda: 10)
    full_pool = SimpleNamespace(checkedout=lambda: 7, size=lambda: 10)
    null_pool = SimpleNamespace()

    assert ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=ok_pool), needed=2, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=full_pool), needed=1, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=null_pool), needed=1, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(None, needed=1, reserve=3)


# ── Fix 4a: Container parent lookup scoped by group_id ────────────────────────


@pytest.mark.asyncio
async def test_search_container_parent_ids_scopes_queries_by_group_id():
    executed_sql: list[str] = []

    class _FakeRows:
        def all(self):
            return []

    class _FakeSavepoint:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _FakeDB:
        async def begin_nested(self):
            return _FakeSavepoint()

        async def execute(self, stmt, *args, **kwargs):
            sql = str(
                stmt.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            )
            executed_sql.append(sql)
            return _FakeRows()

    linked_container = SimpleNamespace(
        id=501,
        source="polymarket",
        group_id="polymarket:grp_a",
        event_id=99,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xleg_1", name="Team A"),
            SimpleNamespace(external_id="0xleg_2", name="Team B"),
        ],
    )
    unlinked_container = SimpleNamespace(
        id=502,
        source="polymarket",
        group_id="polymarket:grp_b",
        event_id=None,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xuleg_1", name="Team C"),
            SimpleNamespace(external_id="0xuleg_2", name="Team D"),
        ],
    )

    out = await events_route._search_container_parent_ids(
        _FakeDB(), [linked_container, unlinked_container], deadline=9e9
    )
    assert out == set()
    # timeout re-arm + linked + timeout re-arm + unlinked
    selects = [s for s in executed_sql if "SELECT" in s.upper()]
    assert len(selects) == 2
    assert "futures_markets.group_id IN ('polymarket:grp_a')" in selects[0]
    assert "futures_markets.external_id IN" in selects[0]
    assert "futures_markets.group_id IN ('polymarket:grp_b')" in selects[1]
    assert "JOIN futures_outcomes" in selects[1]


# ── Fix 4b: Batched withheld prices + monkeypatch bypass + fail-closed timeout ─


@pytest.mark.asyncio
async def test_batch_search_withheld_prices_monkeypatch_bypass_and_timeout_shed():
    m = SimpleNamespace(
        id=701,
        outcomes=[
            SimpleNamespace(id=1, resolution_source="official_api", last_updated=_T0),
            SimpleNamespace(id=2, resolution_source=None, last_updated=_T0),
        ],
    )

    # Monkeypatch detection falls back to per-market lookup
    assert events_route._can_batch_search_withheld_prices() is True
    with patch.object(events_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())):
        assert events_route._can_batch_search_withheld_prices() is False
        assert await events_route._batch_search_withheld_prices(SimpleNamespace(), [m]) == {}

    # Already-shed request fails closed without querying
    shed_out: list = [999]
    withheld = await events_route._batch_search_withheld_prices(
        SimpleNamespace(), [m], shed_out
    )
    assert withheld == {701: {2}}
    assert shed_out == [999, 701]

    # Timeout inside savepoint rolls back and fails closed on ungraded legs only
    class _TimeoutExc(Exception):
        pass

    class _TimeoutSP:
        def __init__(self):
            self.rolled_back = False

        async def commit(self):
            raise AssertionError("commit should not run on timeout")

        async def rollback(self):
            self.rolled_back = True

    sp = _TimeoutSP()

    class _TimeoutDB:
        async def begin_nested(self):
            return sp

    shed_fresh: list = []
    with (
        patch.object(events_route, "_is_query_timeout", return_value=True),
        patch(
            "app.utils.futures_price_screen.withheld_price_outcome_ids_for_markets",
            side_effect=_TimeoutExc("timeout"),
        ),
    ):
        timed = await events_route._batch_search_withheld_prices(
            _TimeoutDB(), [m], shed_fresh
        )

    assert sp.rolled_back is True
    assert timed == {701: {2}}
    assert shed_fresh == [701]


# ── Startup PG pool warm-up ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_warm_search_process_caches_includes_pg_pool():
    with (
        patch.object(events_route, "_rebuild_ei_percentiles", AsyncMock(return_value=None)),
        patch.object(events_route, "_warm_team_lookup_on_startup", AsyncMock(return_value="l2")),
        patch.object(events_route, "_ping_sync_redis_for_startup", return_value="ok"),
        patch.object(events_route, "_read_search_suggestions_state_for_startup", return_value="fresh"),
        patch.object(events_route, "_warm_pg_pool_on_startup", AsyncMock(return_value="ok")),
    ):
        outcomes = await events_route.warm_search_process_caches(timeout_seconds=2.0)

    assert outcomes["pg_pool"] == "ok"
    assert outcomes["ei"] == "ok"


# ── Parallel cleanup & timeout degradation unit proofs ───────────────────────


@pytest.mark.asyncio
async def test_cleanup_search_parallel_tasks_cancels_running_branch():
    never_set = asyncio.Event()
    entered = asyncio.Event()

    async def _blocked_branch():
        entered.set()
        await never_set.wait()

    async def _failing_done_branch():
        raise RuntimeError("already failed")

    running_task = asyncio.create_task(_blocked_branch(), name="search-parallel-test-running")
    failed_task = asyncio.create_task(_failing_done_branch(), name="search-parallel-test-failed")
    await entered.wait()
    await asyncio.sleep(0)

    gate = asyncio.Event()
    box: dict = {}
    await asyncio.wait_for(
        events_route._cleanup_search_parallel_tasks([running_task, failed_task], [(gate, box)]),
        timeout=1.0,
    )

    assert box["abort"] is True
    assert gate.is_set() is True
    assert running_task.done() is True
    assert running_task.cancelled() is True
    assert failed_task.done() is True


@pytest.mark.asyncio
async def test_parallel_futures_timeout_and_refill_timeout_mark_degraded_and_set_timeout():
    class _PgTimeout(Exception):
        sqlstate = "57014"

    class _FakeSavepoint:
        def __init__(self):
            self.rolled_back = False

        async def commit(self):
            return None

        async def rollback(self):
            self.rolled_back = True

    class _FakeSession:
        def __init__(self, *, raise_on_execute=False):
            self.raise_on_execute = raise_on_execute
            self.savepoints: list[_FakeSavepoint] = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def begin_nested(self):
            sp = _FakeSavepoint()
            self.savepoints.append(sp)
            return sp

        async def execute(self, *args, **kwargs):
            if self.raise_on_execute:
                raise _PgTimeout("canceling statement due to statement timeout")
            return SimpleNamespace(scalars=lambda: SimpleNamespace(unique=lambda: SimpleNamespace(all=lambda: [])))

        async def rollback(self):
            return None

    class _DummyQuery:
        def offset(self, n):
            return self

        def limit(self, n):
            return self

    def _base_boxes():
        gate_a = asyncio.Event()
        gate_a.set()
        gate_b = asyncio.Event()
        gate_b.set()
        box_a = {
            "futures_outcome_match": None,
            "futures_query": _DummyQuery(),
            "futures_tier1_arms": [],
            "futures_split_arms": [],
            "futures_candidates_in": [],
            "futures_window_query": lambda fn: _DummyQuery(),
            "futures_slice_query": None,
            "futures_row_is_traded": lambda r: True,
        }
        box_b = {"resolved_sport_category": "basketball", "roster_team_ids": set()}
        return gate_a, box_a, gate_b, box_b

    # Case A: Phase A timeout applies timeout on pf_db, marks degraded=["futures"], returns []
    session_a = _FakeSession()
    timeout_sessions: list = []

    async def _record_timeout(db_arg, deadline_arg, bound_ms=None):
        timeout_sessions.append(db_arg)

    gate_a, box_a, gate_b, box_b = _base_boxes()
    with (
        patch.object(events_route, "AsyncSession", return_value=session_a),
        patch.object(events_route, "_apply_search_statement_timeout", side_effect=_record_timeout),
        patch.object(events_route, "_fetch_futures_window", AsyncMock(side_effect=_PgTimeout("timeout"))),
        patch.object(events_route, "_route_super_bowl_search", AsyncMock(side_effect=lambda _db, rows, _q, _d: rows)),
    ):
        res_a = await events_route._run_parallel_search_futures(
            async_engine=SimpleNamespace(),
            phase_a_ready=gate_a,
            phase_a_box=box_a,
            phase_b_ready=gate_b,
            phase_b_box=box_b,
            early_team_rows=[],
            expanded=["lakers"],
            q_identity="lakers",
            q_raw="lakers",
            deadline=9e9,
        )

    assert res_a is not None
    assert session_a in timeout_sessions
    assert "futures" in res_a.degraded_items
    assert res_a.futures_markets_raw == []

    # Case B: Phase B refill timeout rolls back savepoint and sets refill_degraded=True
    session_b = _FakeSession(raise_on_execute=True)
    timeout_sessions.clear()
    dummy_markets = [SimpleNamespace(id=i) for i in range(events_route._SEARCH_FUTURES_WINDOW)]
    gate_a, box_a, gate_b, box_b = _base_boxes()
    with (
        patch.object(events_route, "AsyncSession", return_value=session_b),
        patch.object(events_route, "_apply_search_statement_timeout", side_effect=_record_timeout),
        patch.object(events_route, "_fetch_futures_window", AsyncMock(return_value=(dummy_markets, "skipped_empty"))),
        patch.object(events_route, "_route_super_bowl_search", AsyncMock(side_effect=lambda _db, rows, _q, _d: rows)),
        patch.object(events_route, "_rerank_search_futures", return_value=dummy_markets),
        patch.object(events_route, "_admit_search_future", return_value=False),
        patch.object(events_route, "_futures_refill_in_hand", return_value=None),
    ):
        res_b = await events_route._run_parallel_search_futures(
            async_engine=SimpleNamespace(),
            phase_a_ready=gate_a,
            phase_a_box=box_a,
            phase_b_ready=gate_b,
            phase_b_box=box_b,
            early_team_rows=[],
            expanded=["lakers"],
            q_identity="lakers",
            q_raw="lakers",
            deadline=9e9,
        )

    assert res_b is not None
    assert len(timeout_sessions) >= 2  # Phase A + Phase B refill both armed statement_timeout on pf_db
    assert len(session_b.savepoints) == 1 and session_b.savepoints[0].rolled_back is True
    assert res_b.refill_degraded is True
