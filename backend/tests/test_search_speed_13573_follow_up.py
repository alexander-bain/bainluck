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
