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


# ── Phase 2 (#13573 < 2.0s): container_discovery, search_collections, UGR overlap/ext, roster, containers ──


def test_container_discovery_title_pattern_split_and_member_union_sql():
    from app.services import container_discovery as cd

    all_name, name_only_1, is_all_1 = cd._split_title_query_patterns(("super", "bowl"))
    assert is_all_1 is True
    assert name_only_1 == all_name

    sql_name_only = cd._discovery_sql(
        by_slug=False,
        by_prefix=False,
        by_season=False,
        by_events=False,
        by_query=True,
        title_only=True,
        all_tokens_name_only=True,
    )
    assert "OR EXISTS (SELECT 1 FROM containers schedule_part" not in sql_name_only
    assert "~* ALL(:query_patterns)" in sql_name_only

    all_mix, name_only_2, is_all_2 = cd._split_title_query_patterns(("nba", "mar", "2026"))
    assert is_all_2 is False
    assert len(all_mix) == 3
    assert name_only_2 == ["(^|[^[:alpha:]])nba"]

    sql_mixed = cd._discovery_sql(
        by_slug=False,
        by_prefix=False,
        by_season=False,
        by_events=False,
        by_query=True,
        title_only=True,
        has_name_only_patterns=True,
        all_tokens_name_only=False,
    )
    assert "~* ALL(:name_only_patterns)" in sql_mixed
    assert "OR EXISTS (SELECT 1 FROM containers schedule_part" in sql_mixed

    sql_union = cd._discovery_sql(
        by_slug=False,
        by_prefix=False,
        by_season=False,
        by_events=True,
        by_markets=True,
        title_only=False,
    )
    assert " UNION SELECT DISTINCT COALESCE(member_part.parent_container_id" in sql_union
    assert ") OR (" not in sql_union


@pytest.mark.asyncio
async def test_discover_collections_uses_cached_schema_when_unpatched_and_honors_monkeypatch(
    monkeypatch,
):
    from app.services import container_discovery as cd
    from app.utils.container_corrections import CorrectionSchema

    monkeypatch.setenv("CONTAINER_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")

    class _FakeDb:
        async def execute(self, _stmt, _params=None):
            return SimpleNamespace(fetchall=lambda: [])

    cached_calls: list[object] = []

    async def _fake_cached_schema(session):
        cached_calls.append(session)
        return CorrectionSchema(ledger=True, columns=True)

    monkeypatch.setattr(cd, "_schema_for_published_read", _fake_cached_schema)
    await cd.discover_collections(_FakeDb(), event_ids=[1])
    assert len(cached_calls) == 1

    monkeypatched_calls: list[object] = []

    async def _custom_schema(session):
        monkeypatched_calls.append(session)
        return CorrectionSchema(ledger=False, columns=False)

    monkeypatch.setattr(cd, "correction_schema_present", _custom_schema)
    res = await cd.discover_collections(_FakeDb(), event_ids=[1])
    assert len(monkeypatched_calls) == 1
    assert len(cached_calls) == 1
    assert res.reason == cd.REASON_SCHEMA_ABSENT


@pytest.mark.asyncio
async def test_attach_search_collections_overlaps_theme_refs_with_discover(monkeypatch):
    from app.utils import search_collections as sc

    monkeypatch.setattr(sc, "search_collections_enabled", lambda: True)

    discover_entered = asyncio.Event()
    theme_entered = asyncio.Event()

    async def _fake_discover(_db, **kwargs):
        discover_entered.set()
        await asyncio.wait_for(theme_entered.wait(), timeout=1.0)
        return SimpleNamespace(
            collections=[{"slug": "nba-2026", "name": "NBA 2026", "question_count": 3, "game_count": 2}],
            truncated=False,
            reason=None,
        )

    async def _fake_theme_refs(payload):
        theme_entered.set()
        await asyncio.wait_for(discover_entered.wait(), timeout=1.0)
        fams = [{**fam, "collection_ref": {"slug": "politics-2026"}} for fam in payload.get("futures_families", [])]
        return {**payload, "futures_families": fams}

    monkeypatch.setattr(sc.container_discovery, "discover_collections", _fake_discover)
    monkeypatch.setattr(sc, "_attach_theme_family_refs", _fake_theme_refs)

    class _DummyDb:
        async def rollback(self):
            pass

    out = await sc.attach_search_collections(
        _DummyDb(),
        {
            "query": "nba",
            "results": [{"id": 10}],
            "futures_families": [{"slug": "fed", "markets": []}],
        },
    )
    assert [c["slug"] for c in out["collections"]] == ["nba-2026"]
    assert out["futures_families"][0]["collection_ref"] == {"slug": "politics-2026"}


@pytest.mark.asyncio
async def test_attach_search_collections_pg_savepoint_and_non_async_rollback(monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.utils import search_collections as sc

    monkeypatch.setattr(sc, "search_collections_enabled", lambda: True)
    monkeypatch.setattr(sc, "_attach_theme_family_refs", AsyncMock(side_effect=lambda p: p))

    # Case 1: PostgreSQL AsyncSession sets LOCAL timeout inside savepoint and does NOT call rollback() when active
    executed: list[tuple[str, object]] = []
    sp_exits: list[object] = []

    class _FakeSp:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, *_rest):
            sp_exits.append(exc_type)
            return False

    class _FakePgAsyncSession(AsyncSession):
        def __init__(self):
            self.rollbacks = 0
            self.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        @property
        def is_active(self):
            return True

        def begin_nested(self):
            return _FakeSp()

        async def execute(self, stmt, params=None):
            executed.append((str(stmt), params))
            return SimpleNamespace(first=lambda: ("5000ms",))

        async def rollback(self):
            self.rollbacks += 1

    monkeypatch.setattr("app.utils.roundup_containers.ROUNDUP_PRODUCERS", {})
    pg_db = _FakePgAsyncSession()
    monkeypatch.setattr(
        sc.container_discovery,
        "discover_collections",
        AsyncMock(side_effect=RuntimeError("statement cancelled")),
    )
    out_pg = await sc.attach_search_collections(pg_db, {"query": "lakers", "results": [{"id": 1}]})
    assert pg_db.rollbacks == 0
    assert sp_exits == [RuntimeError]
    assert "current_setting('statement_timeout')" in executed[0][0]
    assert "set_config('statement_timeout'" in executed[0][0]
    assert "collections" in out_pg.get("degraded", [])

    # Case 2: non-AsyncSession double still calls rollback() on error/timeout
    class _SimpleMockSession:
        def __init__(self):
            self.rollbacks = 0

        async def rollback(self):
            self.rollbacks += 1

    simple_db = _SimpleMockSession()
    out_simple = await sc.attach_search_collections(simple_db, {"query": "lakers", "results": [{"id": 1}]})
    assert simple_db.rollbacks == 1
    assert "collections" in out_simple.get("degraded", [])


@pytest.mark.asyncio
async def test_fetch_external_candidates_batch_per_sport_bbox_and_no_inner_sport_join():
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
            return _FakeResult(
                [(1, "basketball_nba"), (2, "basketball_other"), (3, "icehockey_nhl")]
            )
        return _FakeResult([])

    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        sync_session=SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))),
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
            sport_id=3,
            sport=SimpleNamespace(key="icehockey_nhl"),
            home_team_name="Edmonton Oilers",
            away_team_name="Boston Bruins",
            commence_time=_T0 + timedelta(days=5),
        ),
    ]
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db, page, sport_key_fallback=None, include_same_league_external=True
        )

    assert len(executed_sql) == 2
    cte_section = executed_sql[1].split("SELECT sports.id")[0]
    arms = [arm for arm in cte_section.split("UNION") if "FROM events" in arm]
    # 3 distinct sport_ids -> 3 per-sport UNION arms, zero inner JOIN sports, each bounded by BETWEEN
    assert len(arms) == 3
    for arm in arms:
        assert "JOIN sports" not in arm
        assert "events.sport_id = " in arm
        assert "events.sport_id IN" not in arm
        assert "events.commence_time BETWEEN" in arm


@pytest.mark.asyncio
async def test_load_unified_game_reads_overlaps_page_odds_and_cancels_on_error(monkeypatch):
    ugr_mod.clear_unified_odds_snapshot_cache()
    ugr_mod.clear_unified_external_twins_cache()
    monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "1")
    monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "0")
    monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_ENV, "0")

    def _ev(eid: int, status: str = "live"):
        return SimpleNamespace(
            id=eid,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name=f"Home {eid}",
            away_team_name=f"Away {eid}",
            commence_time=_T0 - timedelta(minutes=20),
            status=status,
            win_probability_sources={"betting": {"value": 0.6}},
            opening_home_probability=0.55,
            opening_away_probability=0.45,
        )

    e1, e2, e_twin = _ev(10, "live"), _ev(11, "live"), _ev(999, "live")
    snap10 = ugr_mod._CachedOddsSnapshot(id=1, event_id=10, bookmaker="fanduel", captured_at=_T0 - timedelta(minutes=2), home_win_probability=0.61, away_win_probability=0.39)
    snap11 = ugr_mod._CachedOddsSnapshot(id=2, event_id=11, bookmaker="draftkings", captured_at=_T0 - timedelta(minutes=2), home_win_probability=0.58, away_win_probability=0.42)
    snap999 = ugr_mod._CachedOddsSnapshot(id=3, event_id=999, bookmaker="betmgm", captured_at=_T0 - timedelta(minutes=1), home_win_probability=0.60, away_win_probability=0.40)

    from sqlalchemy.ext.asyncio import AsyncSession

    ext_entered = asyncio.Event()
    pf_entered = asyncio.Event()
    caller_odds_calls: list[list[int]] = []
    pf_odds_calls: list[list[int]] = []

    class _FakeExtraSession(AsyncSession):
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    fake_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
        pool=SimpleNamespace(checkedout=lambda: 0, size=lambda: 10),
    )

    class _CallerDb:
        bind = fake_engine

    async def _fake_ext(_db, _evs, **_kw):
        ext_entered.set()
        await asyncio.wait_for(pf_entered.wait(), timeout=1.0)
        return [e_twin], True

    async def _fake_fetch_odds(session, ids, _qfn, **_kw):
        if isinstance(session, _CallerDb):
            caller_odds_calls.append(list(ids))
            return [snap999] if 999 in ids else []
        pf_entered.set()
        await asyncio.wait_for(ext_entered.wait(), timeout=1.0)
        pf_odds_calls.append(list(ids))
        return [s for s in (snap10, snap11) if s.event_id in ids]

    def _fake_fold(evs):
        # Absorb e_twin (999) into e1 (10)
        survivor_of = {999: 10} if any(int(x.id) == 999 for x in evs) else {}
        return ugr_mod.FoldResult(
            events=[e1, e2],
            merged_sources={},
            dropped_ids=[999] if survivor_of else [],
            survivor_of=survivor_of,
            merged_opening={},
            flipped_loser_ids=set(),
        )

    caller_db = _CallerDb()
    with (
        patch.object(ugr_mod, "_is_postgres_session", return_value=True),
        patch.object(ugr_mod, "resolve_postgres_async_engine", return_value=fake_engine),
        patch.object(ugr_mod, "AsyncSession", _FakeExtraSession),
        patch.object(ugr_mod, "_fetch_external_candidates_batch", side_effect=_fake_ext),
        patch.object(ugr_mod, "_fetch_odds_snapshots", side_effect=_fake_fetch_odds),
        patch.object(ugr_mod._pd_mod, "folded_card_numbers_batch", AsyncMock(return_value={})),
    ):
        batch = await ugr_mod.load_unified_game_reads(
            caller_db,
            [e1, e2],
            fold_fn=_fake_fold,
            now=_T0,
        )

    # Initial page odds ran concurrently with Step 1; caller db fetched ONLY the newly absorbed twin 999
    assert pf_odds_calls == [[10, 11]]
    assert caller_odds_calls == [[999]]
    assert batch.by_id[10].bookmaker_count == 2  # fanduel (10) + betmgm (999)

    # Error in Step 1 cancels unfinished page_odds_task cleanly
    cancelled_flag = {"done": False}
    started_flag = asyncio.Event()

    async def _slow_pf(_session, _ids, _qfn, **_kw):
        started_flag.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled_flag["done"] = True
            raise

    async def _boom_ext(_db, _evs, **_kw):
        await asyncio.wait_for(started_flag.wait(), timeout=1.0)
        raise RuntimeError("ext failed")

    with (
        patch.object(ugr_mod, "_is_postgres_session", return_value=True),
        patch.object(ugr_mod, "resolve_postgres_async_engine", return_value=fake_engine),
        patch.object(ugr_mod, "AsyncSession", _FakeExtraSession),
        patch.object(ugr_mod, "_fetch_external_candidates_batch", side_effect=_boom_ext),
        patch.object(ugr_mod, "_fetch_odds_snapshots", side_effect=_slow_pf),
    ):
        with pytest.raises(RuntimeError, match="ext failed"):
            await ugr_mod.load_unified_game_reads(caller_db, [e1, e2], now=_T0)
    assert cancelled_flag["done"] is True


@pytest.mark.asyncio
async def test_ugr_ext_l1_l2_twin_cache_policy_and_cross_query_cluster_parity(monkeypatch):
    ugr_mod.clear_unified_odds_snapshot_cache()
    ugr_mod.clear_unified_external_twins_cache()
    monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_ENV, "1")
    monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_SHARED_ENV, "1")

    def _ev(eid: int, *, status: str = "completed", age_h: float = 6.0):
        return SimpleNamespace(
            id=eid,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Los Angeles Lakers",
            away_team_name="Boston Celtics",
            commence_time=_T0 - timedelta(hours=age_h),
            status=status,
            win_probability_sources={"betting": {"value": 0.6}, "kalshi": {"value": 0.62}},
            opening_home_probability=0.55,
            opening_away_probability=0.45,
        )

    e_old = _ev(1001, status="completed", age_h=6.0)
    e_recent = _ev(1002, status="completed", age_h=1.0)  # <2h -> bypassed
    e_other = _ev(1003, status="scheduled", age_h=-4.0)
    e_twin = _ev(2001, status="completed", age_h=6.0)

    assert ugr_mod._event_external_twins_cache_policy(e_old, clock_now=_T0, ev_count=2) is not None
    assert ugr_mod._event_external_twins_cache_policy(e_recent, clock_now=_T0, ev_count=2) is None
    assert ugr_mod._event_external_twins_cache_policy(e_old, clock_now=_T0, ev_count=1) is None

    fake_redis_store: dict[str, str] = {}

    class _FakeRedis:
        def mget(self, keys):
            return [fake_redis_store.get(k) for k in keys]

        def pipeline(self, transaction=False):
            class _Pipe:
                def __init__(self):
                    self.ops = []

                def set(self, k, v, ex=None):
                    self.ops.append((k, v))

                def execute(self):
                    for k, v in self.ops:
                        fake_redis_store[k] = v

            return _Pipe()

    ext_batch_calls: list[list[int]] = []
    pk_fetch_calls: list[list[int]] = []

    async def _fake_ext_batch(_db, evs, **_kw):
        ext_batch_calls.append([int(x.id) for x in evs])
        return ([e_twin] if any(int(x.id) == 1001 for x in evs) else []), True

    async def _fake_pk_fetch(_db, ids):
        pk_fetch_calls.append(list(ids))
        return [e_twin] if 2001 in ids else []

    def _pair_fold(evs):
        ids = {int(x.id) for x in evs}
        surv = {2001: 1001} if {1001, 2001}.issubset(ids) else {}
        return ugr_mod.FoldResult(
            events=[e for e in evs if int(e.id) not in surv],
            merged_sources={},
            dropped_ids=list(surv),
            survivor_of=surv,
            merged_opening={},
            flipped_loser_ids=set(),
        )

    fake_db = SimpleNamespace(execute=AsyncMock(), begin_nested=AsyncMock())
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **kw: _FakeRedis())
    monkeypatch.setattr(ugr_mod, "fold_twin_events", _pair_fold)

    with (
        patch.object(ugr_mod, "_is_postgres_session", return_value=True),
        patch.object(ugr_mod, "_fetch_external_candidates_batch", side_effect=_fake_ext_batch),
        patch.object(ugr_mod, "_fetch_events_by_ids_for_fold", side_effect=_fake_pk_fetch),
        patch.object(ugr_mod._pd_mod, "folded_card_numbers_batch", AsyncMock(return_value={})),
    ):
        # 1st read: both e_old and e_other miss; e_old -> [2001] stored in L1 + L2
        b1 = await ugr_mod.load_unified_game_reads(
            fake_db, [e_old, e_other], include_odds=False, fold_fn=_pair_fold, now=_T0
        )
        assert len(ext_batch_calls) == 1
        assert set(ext_batch_calls[0]) == {1001, 1003}
        assert pk_fetch_calls == []
        assert [int(r.id) for r in b1.by_id[1001].absorbed_rows] == [2001]
        assert any(k.startswith("ugr_ext:v1:1001:") for k in fake_redis_store)

        # 2nd read on cleared L1 (Redis L2 hit!): skips e_old in _fetch_external_candidates_batch, loads 2001 by PK
        ugr_mod.clear_unified_external_twins_cache()
        b2 = await ugr_mod.load_unified_game_reads(
            fake_db, [e_old, e_other], include_odds=False, fold_fn=_pair_fold, now=_T0
        )
        assert len(ext_batch_calls) == 2
        assert ext_batch_calls[1] == [1003]
        assert pk_fetch_calls == [[2001]]
        assert [int(r.id) for r in b2.by_id[1001].absorbed_rows] == [2001]

        # Kill switch disables twin caching completely
        monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_ENV, "0")
        await ugr_mod.load_unified_game_reads(
            fake_db, [e_old, e_other], include_odds=False, fold_fn=_pair_fold, now=_T0
        )
        assert set(ext_batch_calls[-1]) == {1001, 1003}


@pytest.mark.asyncio
async def test_roster_index_search_events_startup_warm_and_bind_isolation(monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    monkeypatch.setattr(events_route, "_roster_index", {})
    monkeypatch.setattr(events_route, "_roster_index_expires_at", 0.0)
    monkeypatch.setattr(events_route, "_roster_index_bind_token", 0)

    # 1. Bind-token scoping reloads automatically across distinct AsyncEngines
    eng_a = SimpleNamespace(id="eng-a")
    eng_b = SimpleNamespace(id="eng-b")

    class _EngSession(AsyncSession):
        def __init__(self, eng, rows):
            self._eng = eng
            self._rows = rows
            self.executes = 0

        def get_bind(self, *_a, **_kw):
            return self._eng

        async def execute(self, _stmt):
            self.executes += 1
            return SimpleNamespace(all=lambda: self._rows)

    sess_a = _EngSession(eng_a, [(10, "connor mcdavid")])
    sess_b = _EngSession(eng_b, [(20, "auston matthews")])
    assert await events_route._roster_player_team_ids(sess_a, "connor mcdavid") == (10,)
    assert await events_route._roster_player_team_ids(sess_a, "missing player") == ()
    assert sess_a.executes == 1
    assert await events_route._roster_player_team_ids(sess_b, "auston matthews") == (20,)
    assert sess_b.executes == 1

    # 2. _warm_roster_index_on_startup skips non-PG and warms PG
    events_route._roster_index = {}
    events_route._roster_index_expires_at = 0.0
    events_route._roster_index_bind_token = 0

    non_pg = SimpleNamespace(sync_engine=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    with patch("app.services.database.engine", non_pg):
        assert await events_route._warm_roster_index_on_startup() == "skipped"

    pg_eng = SimpleNamespace(sync_engine=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))

    class _WarmSession(AsyncSession):
        def __init__(self, **_kw):
            self.executes = 0

        def get_bind(self, *_a, **_kw):
            return pg_eng

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def execute(self, _stmt):
            self.executes += 1
            return SimpleNamespace(all=lambda: [(99, "nikola jokic")])

    with (
        patch("app.services.database.engine", pg_eng),
        patch("sqlalchemy.ext.asyncio.AsyncSession", _WarmSession),
    ):
        assert await events_route._warm_roster_index_on_startup() == "ok"
    assert events_route._roster_index.get("nikola jokic") == (99,)

    # 3. _roster_player_team_ids used inside search_events pays 0 queries on miss and PK-only on hit
    events_route._roster_index = {"nikola jokic": (99,)}
    events_route._roster_index_expires_at = events_route.time.monotonic() + 600.0
    events_route._roster_index_bind_token = 0

    executed_pk_sql: list[str] = []

    class _SearchDb:
        async def execute(self, stmt):
            executed_pk_sql.append(str(stmt))
            return SimpleNamespace(
                all=lambda: [SimpleNamespace(id=99, name="Denver Nuggets", sport_key="basketball_nba")]
            )

    miss_ids = await events_route._roster_player_team_ids(_SearchDb(), "nonexistent player")
    assert miss_ids == ()
    assert executed_pk_sql == []


@pytest.mark.asyncio
async def test_futures_containers_checks_only_delta_unchecked_markets():
    import inspect

    m_checked = SimpleNamespace(
        id=101,
        source="polymarket",
        group_id="polymarket:grp_checked",
        event_id=91,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xchk_1", name="Team A"),
            SimpleNamespace(external_id="0xchk_2", name="Team B"),
        ],
    )
    m_unchecked = SimpleNamespace(
        id=202,
        source="polymarket",
        group_id="polymarket:grp_unchecked",
        event_id=92,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xnew_1", name="Team C"),
            SimpleNamespace(external_id="0xnew_2", name="Team D"),
        ],
    )

    executed_sql: list[str] = []

    class _Savepoint:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _DeltaDb:
        async def begin_nested(self):
            return _Savepoint()

        async def execute(self, stmt, *_a, **_kw):
            sql = str(
                stmt.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            )
            executed_sql.append(sql)
            if "SELECT" in sql.upper():
                return SimpleNamespace(
                    all=lambda: [
                        (301, "polymarket:grp_unchecked", "0xnew_1"),
                        (302, "polymarket:grp_unchecked", "0xnew_2"),
                    ]
                )
            return SimpleNamespace(all=lambda: [])

    # Case 1: every market already checked -> 0 DB queries, returns precomputed_parent_ids
    out_all_checked = await events_route._search_container_parent_ids(
        _DeltaDb(),
        [m_checked, m_unchecked],
        deadline=9e9,
        precomputed_parent_ids={101},
        checked_ids={101, 202},
    )
    assert out_all_checked == {101}
    assert executed_sql == []

    # Case 2: only m_unchecked (202) misses checked_ids -> DB queries ONLY grp_unchecked and merges {101} | {202}
    out_delta = await events_route._search_container_parent_ids(
        _DeltaDb(),
        [m_checked, m_unchecked],
        deadline=9e9,
        precomputed_parent_ids={101},
        checked_ids={101},
    )
    assert out_delta == {101, 202}
    selects = [s for s in executed_sql if "SELECT" in s.upper()]
    assert len(selects) == 1
    assert "polymarket:grp_unchecked" in selects[0]
    assert "polymarket:grp_checked" not in selects[0]

    # Case 3: route wiring passes precomputed_parent_ids and checked_ids in the single AST call
    route_src = inspect.getsource(events_route.search_events)
    assert "precomputed_parent_ids=_pf_container_ids" in route_src
    assert "checked_ids=_pf_container_checked" in route_src
