"""Unit tests for #13573 Item 3: search collections + headline contender + container parent scoping."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models.models import FuturesMarket
from app.routes import events as events_route
from app.services import container_discovery as discovery
from app.utils import open_futures_outcomes as ofo


def _sql(stmt) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _state():
    return {
        "watermark": 900,
        "reader_floor": 800,
        "pass_at": time.time(),
        "cycle_complete": True,
        "version": 2,
    }


def test_search_count_sql_ranks_before_counting_markets():
    sql = discovery._search_count_sql(
        ["c.publication_state = 'published'"],
        by_events=True,
        by_markets=True,
        by_sport=True,
    )
    assert sql.startswith("WITH hub AS")
    assert "array_agg(DISTINCT edges.child_id) FILTER (" in sql
    assert "edges AS MATERIALIZED" in sql
    assert "ranked AS MATERIALIZED" in sql
    assert "EXISTS (SELECT 1 FROM futures_markets fm WHERE fm.id = ANY(:market_ids) AND fm.id = ANY(members.market_ids))" in sql
    assert "LIMIT :limit" in sql
    limit_idx = sql.index("LIMIT :limit")
    count_idx = sql.index("COUNT(fm.id) AS question_count")
    assert limit_idx < count_idx
    assert "WHERE fm.id = ANY(ranked.market_ids)" in sql
    assert "cardinality(members.market_ids) / 2" not in sql


def test_headline_contender_narrows_open_outcomes_by_market_tier_volume_and_hoist(monkeypatch):
    holder = {"state": _state()}
    monkeypatch.setattr(ofo, "_fetch_state", lambda: holder["state"])
    ofo._memo["at"] = None
    try:
        open_now = [FuturesMarket.status == "open"]
        pats = [r"\mallen\M"]

        tier1_sql = _sql(events_route._headline_contender_statement(pats, open_now, limit=10))
        assert "JOIN futures_markets AS futures_markets_" in tier1_sql
        assert ".volume >= 10000" in tier1_sql
        assert ".market_tier = 1" in tier1_sql
        assert ".status = 'open'" in tier1_sql

        # Any-tier keeps volume/open guards on the market join while dropping market_tier = 1 there.
        any_tier_stmt = events_route._headline_contender_statement(
            pats, open_now, limit=10, any_tier=True
        )
        any_tier_sql = _sql(any_tier_stmt)
        assert "JOIN futures_markets AS futures_markets_1" in any_tier_sql
        assert "futures_markets_1.market_tier = 1" not in any_tier_sql
        assert "futures_markets_1.volume >= 10000" in any_tier_sql

        # Explicit hoist_ids scopes both open_futures_outcomes join and futures_outcomes arm.
        hoist_sql = _sql(
            events_route._headline_contender_statement(
                pats, open_now, limit=10, hoist_ids=[111, 222]
            )
        )
        assert ".id IN (111, 222)" in hoist_sql
        assert "futures_outcomes.market_id IN (111, 222)" in hoist_sql

        # Without a servable copy, outcome_ids_named_for_markets falls back cleanly while preserving hoist_ids.
        holder["state"] = None
        ofo._memo["at"] = None
        assert ofo.outcome_ids_named_for_markets(
            FuturesMarket.status == "open",
            market_where=lambda fm: (fm.volume >= 10000,),
        ) is None
        fallback_sql = _sql(
            events_route._headline_contender_statement(
                pats, open_now, limit=10, hoist_ids=[111, 222]
            )
        )
        assert "open_futures_outcomes" not in fallback_sql
        assert "futures_outcomes.market_id IN (111, 222)" in fallback_sql
    finally:
        ofo._memo["at"] = None


@pytest.mark.asyncio
async def test_search_container_parent_ids_keeps_group_scope_when_mixed_with_ungrouped(
    monkeypatch,
):
    executed_sql: list[str] = []

    class _Savepoint:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _FakeDB:
        async def begin_nested(self):
            return _Savepoint()

        async def execute(self, stmt, *args, **kwargs):
            sql = _sql(stmt)
            executed_sql.append(sql)
            if "JOIN futures_outcomes" in sql:
                return SimpleNamespace(
                    all=lambda: [
                        (10, "polymarket:grp_u", "0xu1", "Team C"),
                        (10, "polymarket:grp_u", "0xu1", "Team D"),
                        (11, "polymarket:grp_u", "0xu2", "Team C"),
                        (11, "polymarket:grp_u", "0xu2", "Team D"),
                        (20, None, "0xu_ungrouped_1", "Team X"),
                        (20, None, "0xu_ungrouped_1", "Team Y"),
                        (21, None, "0xu_ungrouped_2", "Team X"),
                        (21, None, "0xu_ungrouped_2", "Team Y"),
                    ]
                )
            if "SELECT futures_markets.id" in sql:
                return SimpleNamespace(
                    all=lambda: [
                        (1, "polymarket:grp_g", "0xg1"),
                        (2, "polymarket:grp_g", "0xg2"),
                        (3, None, "0xg_ungrouped_1"),
                        (4, None, "0xg_ungrouped_2"),
                    ]
                )
            return SimpleNamespace(all=lambda: [])

    monkeypatch.setattr(
        events_route,
        "_search_container_parent_candidates",
        lambda _markets: {
            501: ("polymarket:grp_g", {"0xg1", "0xg2"}),
            502: (None, {"0xg_ungrouped_1", "0xg_ungrouped_2"}),
        },
    )
    monkeypatch.setattr(
        events_route,
        "_search_unlinked_container_parent_candidates",
        lambda _markets: {
            503: ("polymarket:grp_u", {"0xu1", "0xu2"}),
            504: (None, {"0xu_ungrouped_1", "0xu_ungrouped_2"}),
        },
    )

    out = await events_route._search_container_parent_ids(
        _FakeDB(), [SimpleNamespace(id=501)], deadline=9e9
    )
    assert out == {501, 502, 503, 504}
    selects = [s for s in executed_sql if "SELECT" in s]
    assert len(selects) == 2
    assert "futures_markets.group_id IN ('polymarket:grp_g') AND futures_markets.external_id IN" in selects[0]
    assert "'0xg_ungrouped_1'" in selects[0]
    assert "futures_markets.group_id IN ('polymarket:grp_u') AND futures_markets.external_id IN" in selects[1]
    assert "'0xu_ungrouped_1'" in selects[1]


def test_brief_title_sql_materializes_parts_and_avoids_duplicate_exists():
    sql = discovery._brief_title_sql(
        ["c.publication_state = 'published'", "c.parent_container_id IS NULL"]
    )
    assert sql.startswith("WITH hub AS MATERIALIZED")
    assert "parts AS MATERIALIZED" in sql
    assert "has_live_member AS" in sql
    assert "JOIN has_live_member ON has_live_member.hub_id = hub.id" in sql
    assert "TRUE AS has_member" in sql
    assert sql.count("edge.child_type='market' AND EXISTS") == 1


def test_multi_term_outcome_match_uses_open_outcomes_and_falls_back(monkeypatch):
    holder = {"state": _state()}
    monkeypatch.setattr(ofo, "_fetch_state", lambda: holder["state"])
    ofo._memo["at"] = None
    try:
        from sqlalchemy import select as sa_select

        active_sql = _sql(
            sa_select(FuturesMarket.id).where(
                events_route._multi_term_outcome_match(
                    [("patrick", None), ("mahomes", None)]
                )
            )
        )
        assert "FROM open_futures_outcomes" in active_sql
        assert "open_futures_outcomes.market_id = futures_markets.id" in active_sql
        assert "futures_outcomes.id > 800" in active_sql
        # Pre-floor correlated whole-table futures_outcomes scan must not appear when active.
        assert active_sql.count("FROM futures_outcomes") == active_sql.count("futures_outcomes.id > 800")

        holder["state"] = None
        ofo._memo["at"] = None
        fallback_sql = _sql(
            sa_select(FuturesMarket.id).where(
                events_route._multi_term_outcome_match(
                    [("patrick", None), ("mahomes", None)]
                )
            )
        )
        assert "open_futures_outcomes" not in fallback_sql
        assert "FROM futures_outcomes" in fallback_sql
    finally:
        ofo._memo["at"] = None


@pytest.mark.asyncio
async def test_fetch_futures_window_slices_outcome_arm_only_when_slice_query_present():
    class _ScalarRes:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def unique(self):
            return self

        def all(self):
            return list(self._rows)

    class _SP:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    def _row(mid: int):
        return SimpleNamespace(id=mid, volume=100, outcomes=[], sport=None)

    executed: list[str] = []

    class _FakeDB:
        async def begin_nested(self):
            return _SP()

        async def execute(self, stmt, *args, **kwargs):
            tag = str(stmt)
            if tag.startswith("SET LOCAL"):
                return _ScalarRes([])
            executed.append(tag)
            if tag == "outcome-slice":
                return _ScalarRes([101, 102])
            if tag.startswith("over-ids:"):
                return _ScalarRes([_row(1)] if executed[-2] == "tier1-slice" else [_row(101), _row(102)])
            if tag == "tier1-slice":
                return _ScalarRes([1])
            if tag in ("tier1-arm", "tier1") or tag.startswith("tier1-full"):
                return _ScalarRes([_row(1)])
            if tag == "outcome-full":
                return _ScalarRes([_row(101), _row(102)])
            return _ScalarRes([])

    def _window_stub(cond):
        if cond == "tier1-arm":
            return "tier1-full"
        if cond == "outcome":
            return "outcome-full"
        return SimpleNamespace(limit=lambda _n: f"over-ids:{cond}")

    # With slice_query: outcome_arm uses outcome-slice -> over-ids instead of outcome-full.
    rows, arm_state = await events_route._fetch_futures_window(
        _FakeDB(),
        _window_stub,
        lambda arms: arms[0],
        ["tier1-arm"],
        "outcome",
        deadline=9e9,
        slice_query=lambda arms: "outcome-slice" if arms == ["outcome"] else "tier1-slice",
    )
    assert arm_state == "merged"
    assert "outcome-slice" in executed
    assert "outcome-full" not in executed
    assert {r.id for r in rows} == {1, 101, 102}

    # Without slice_query: keeps single outcome-full execution.
    executed.clear()
    rows2, arm_state2 = await events_route._fetch_futures_window(
        _FakeDB(),
        _window_stub,
        lambda arms: arms[0],
        ["tier1-arm"],
        "outcome",
        deadline=9e9,
        slice_query=None,
    )
    assert arm_state2 == "merged"
    assert executed == ["tier1-full", "outcome-full"]


@pytest.mark.asyncio
async def test_parallel_futures_phase_b_prefetches_containers_and_withheld_after_refill(
    monkeypatch,
):
    import asyncio
    from contextlib import asynccontextmanager

    def _mkt(mid: int, name: str):
        return SimpleNamespace(
            id=mid,
            name=name,
            source="kalshi",
            market_type="futures",
            sport=SimpleNamespace(key="basketball_nba"),
            sport_id=2,
            event_id=None,
            volume=1000,
            volume_24h=500,
            open_interest=100,
            market_tier=1,
            llm_sport_category="basketball",
            outcomes=[SimpleNamespace(id=mid * 10, name="Boston Celtics", current_probability=0.4)],
            group_id=None,
            external_id=f"KX-{mid}",
        )

    primary = [_mkt(i, f"Primary {i}") for i in range(1, 1 + events_route._SEARCH_FUTURES_WINDOW)]
    spare = [_mkt(500 + i, f"Spare {i}") for i in range(1, 5)]

    class _SP:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _RefillStmt:
        def offset(self, _n):
            return self

        def limit(self, _n):
            return "refill-sql"

    class _PFDB:
        async def begin_nested(self):
            return _SP()

        async def execute(self, stmt, *args, **kwargs):
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(
                    unique=lambda: SimpleNamespace(all=lambda: list(spare))
                )
            )

    @asynccontextmanager
    async def _fake_async_session(*args, **kwargs):
        yield _PFDB()

    monkeypatch.setattr(events_route, "AsyncSession", _fake_async_session)
    monkeypatch.setattr(events_route, "_apply_search_statement_timeout", lambda *_a, **_kw: _coro(None))
    monkeypatch.setattr(events_route, "_route_super_bowl_search", lambda _db, rows, _q, _d: _coro(rows))
    monkeypatch.setattr(events_route, "_can_batch_search_withheld_prices", lambda: True)

    captured_container_mids: list[list[int]] = []
    captured_withheld_mids: list[list[int]] = []

    async def _fake_parents(_db, mkts, _d, **_kw):
        captured_container_mids.append([m.id for m in mkts])
        return {mkts[-1].id}

    async def _fake_withheld(_db, mkts, _shed):
        captured_withheld_mids.append([m.id for m in mkts])
        return {m.id: set() for m in mkts}

    monkeypatch.setattr(events_route, "_search_container_parent_ids", _fake_parents)
    monkeypatch.setattr(events_route, "_batch_search_withheld_prices", _fake_withheld)

    for outcome_arm_state, spare_arg in [("absent", spare), ("merged", [])]:
        captured_container_mids.clear()
        captured_withheld_mids.clear()

        async def _fake_fetch(*_a, _state=outcome_arm_state, _sp=spare_arg, **_kw):
            return ([*primary, *_sp], _state)

        monkeypatch.setattr(events_route, "_fetch_futures_window", _fake_fetch)
        # Force refill branch (`probe_answers < _SEARCH_FUTURES_PAGE`) by marking primary teamless.
        monkeypatch.setattr(events_route, "_admit_search_future", lambda m, *_a: True)
        monkeypatch.setattr(
            events_route,
            "_is_teamless_sport",
            lambda m, _cats: m.id <= events_route._SEARCH_FUTURES_WINDOW,
        )

        ev_a = asyncio.Event()
        ev_a.set()
        ev_b = asyncio.Event()
        ev_b.set()
        box_a = {
            "futures_outcome_match": None,
            "futures_query": _RefillStmt(),
            "futures_tier1_arms": ["t1"],
            "futures_split_arms": [],
            "futures_candidates_in": lambda a: a,
            "futures_window_query": lambda c: c,
            "futures_slice_query": None,
            "futures_row_is_traded": lambda _m: True,
        }
        box_b = {"resolved_sport_category": "basketball", "roster_team_ids": []}
        res = await events_route._run_parallel_search_futures(
            async_engine=object(),
            phase_a_ready=ev_a,
            phase_a_box=box_a,
            phase_b_ready=ev_b,
            phase_b_box=box_b,
            early_team_rows=[SimpleNamespace(sport_key="basketball_nba")],
            expanded=[("celtics", None)],
            q_identity="celtics",
            q_raw="celtics",
            deadline=9e9,
        )
        assert res is not None
        assert res.container_parent_ids is not None
        assert res.withheld_by_market is not None
        assert all(m.id in res.container_checked_ids for m in spare)
        assert all(m.id in captured_container_mids[0] for m in spare)
        assert all(m.id in captured_withheld_mids[0] for m in spare)


@pytest.mark.asyncio
async def test_fetch_futures_window_outcome_arm_falls_back_when_full_slice_yields_short_page_14102():
    """#14102 / #14058: when the outcome arm's 200-ID slice fills but leaves <20
    survivors, `_fetch_futures_window` falls back to the unsliced outcome query."""

    class _ScalarRes:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def unique(self):
            return self

        def all(self):
            return list(self._rows)

    class _SP:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    def _row(mid: int):
        return SimpleNamespace(id=mid, volume=100, outcomes=[], sport=None)

    executed: list[str] = []
    full_slice_ids = list(range(1000, 1000 + events_route._SEARCH_OPEN_NOW_SLICE))

    class _FakeDB:
        async def begin_nested(self):
            return _SP()

        async def execute(self, stmt, *args, **kwargs):
            tag = str(stmt)
            if tag.startswith("SET LOCAL"):
                return _ScalarRes([])
            executed.append(tag)
            if tag == "outcome-slice":
                return _ScalarRes(full_slice_ids)
            if tag.startswith("over-ids:"):
                # Return only 1 row (< _SEARCH_FUTURES_WINDOW=20) on the outcome slice
                # while tier1 comes back empty.
                return _ScalarRes([_row(1001)])
            if tag == "outcome-full":
                return _ScalarRes([_row(1001), _row(2002), _row(2003)])
            return _ScalarRes([])

    def _window_stub(cond):
        if cond == "tier1-arm":
            return "tier1-full"
        if cond == "outcome":
            return "outcome-full"
        return SimpleNamespace(limit=lambda _n: f"over-ids:{cond}")

    rows, arm_state = await events_route._fetch_futures_window(
        _FakeDB(),
        _window_stub,
        lambda arms: arms[0],
        ["tier1-arm"],
        "outcome",
        deadline=9e9,
        slice_query=lambda arms: "outcome-slice" if arms == ["outcome"] else "tier1-slice",
    )
    assert arm_state == "merged"
    assert "outcome-slice" in executed
    assert "outcome-full" in executed, (
        f"full slice with short page skipped unsliced outcome fallback: {executed}"
    )
    assert {r.id for r in rows} == {1001, 2002, 2003}


@pytest.mark.asyncio
async def test_run_parallel_search_futures_skips_prefetch_after_degraded_refill_14102(
    monkeypatch,
):
    """#14102 / #14058: when the refill query times out (`refill_degraded=True`),
    Phase B skips both container-parent and withheld-price prefetches."""
    import asyncio
    from contextlib import asynccontextmanager

    def _mkt(mid: int, name: str):
        return SimpleNamespace(
            id=mid,
            name=name,
            source="kalshi",
            market_type="futures",
            sport=SimpleNamespace(key="basketball_nba"),
            sport_id=2,
            event_id=None,
            volume=1000,
            volume_24h=500,
            open_interest=100,
            market_tier=1,
            llm_sport_category="basketball",
            outcomes=[SimpleNamespace(id=mid * 10, name="Boston Celtics", current_probability=0.4)],
            group_id=None,
            external_id=f"KX-{mid}",
        )

    primary = [_mkt(i, f"Primary {i}") for i in range(1, 1 + events_route._SEARCH_FUTURES_WINDOW)]

    class _QueryCanceledError(Exception):
        sqlstate = "57014"

    class _SP:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _RefillStmt:
        def offset(self, _n):
            return self

        def limit(self, _n):
            return "refill-sql"

    class _TimeoutPFDB:
        async def begin_nested(self):
            return _SP()

        async def execute(self, stmt, *args, **kwargs):
            if str(stmt) == "refill-sql":
                raise _QueryCanceledError("statement timeout")
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(
                    unique=lambda: SimpleNamespace(all=lambda: [])
                )
            )

    @asynccontextmanager
    async def _fake_async_session(*args, **kwargs):
        yield _TimeoutPFDB()

    monkeypatch.setattr(events_route, "AsyncSession", _fake_async_session)
    monkeypatch.setattr(events_route, "_apply_search_statement_timeout", lambda *_a, **_kw: _coro(None))
    monkeypatch.setattr(events_route, "_route_super_bowl_search", lambda _db, rows, _q, _d: _coro(rows))
    monkeypatch.setattr(events_route, "_can_batch_search_withheld_prices", lambda: True)

    async def _fake_fetch(*_a, **_kw):
        # "merged" forces DB refill path (in_hand is None) rather than skipping.
        return (list(primary), "merged")

    monkeypatch.setattr(events_route, "_fetch_futures_window", _fake_fetch)
    monkeypatch.setattr(events_route, "_admit_search_future", lambda m, *_a: True)
    # Mark all primary rows teamless so probe_answers < _SEARCH_FUTURES_PAGE triggers refill.
    monkeypatch.setattr(events_route, "_is_teamless_sport", lambda *_a: True)

    container_calls = 0
    withheld_calls = 0

    async def _fail_if_called_parents(*_a, **_kw):
        nonlocal container_calls
        container_calls += 1
        return set()

    async def _fail_if_called_withheld(*_a, **_kw):
        nonlocal withheld_calls
        withheld_calls += 1
        return {}

    monkeypatch.setattr(events_route, "_search_container_parent_ids", _fail_if_called_parents)
    monkeypatch.setattr(events_route, "_batch_search_withheld_prices", _fail_if_called_withheld)

    ev_a = asyncio.Event()
    ev_a.set()
    ev_b = asyncio.Event()
    ev_b.set()
    box_a = {
        "futures_outcome_match": None,
        "futures_query": _RefillStmt(),
        "futures_tier1_arms": ["t1"],
        "futures_split_arms": [],
        "futures_candidates_in": lambda a: a,
        "futures_window_query": lambda c: c,
        "futures_slice_query": None,
        "futures_row_is_traded": lambda _m: True,
    }
    box_b = {"resolved_sport_category": "basketball", "roster_team_ids": []}
    res = await events_route._run_parallel_search_futures(
        async_engine=object(),
        phase_a_ready=ev_a,
        phase_a_box=box_a,
        phase_b_ready=ev_b,
        phase_b_box=box_b,
        early_team_rows=[SimpleNamespace(sport_key="basketball_nba")],
        expanded=[("celtics", None)],
        q_identity="celtics",
        q_raw="celtics",
        deadline=9e9,
    )
    assert res is not None
    assert res.refill_degraded is True
    assert container_calls == 0, "container prefetch ran after degraded refill"
    assert withheld_calls == 0, "withheld prefetch ran after degraded refill"


async def _coro(val):
    return val
