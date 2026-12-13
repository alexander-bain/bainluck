"""Tests for /api/events/{id}/related-futures and /api/events/faceted speed (#14074)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import events as events_route


def test_related_futures_cache_bounds_prevent_early_thrashing():
    # #13532 pins per-event L1 to 10 (L2 Redis handles misses); sport-wide metadata cap is raised.
    assert events_route._RELATED_FUTURES_MAX_SIZE == 10
    assert events_route._RELATED_FUTURES_SPORT_CACHE_MAX_ENTRIES >= 64


@pytest.mark.asyncio
async def test_series_discovery_bounds_event_id_null_and_finished_recency(monkeypatch):
    events_route._SERIES_SPORTS_CACHE.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    monkeypatch.setattr(events_route, "_related_futures_cache", {})
    monkeypatch.setattr(events_route, "season_market_discovery_read", None, raising=False)

    probe_sqls: list[str] = []
    series_sqls: list[str] = []

    class _FakeSeriesSession(AsyncSession):
        def __init__(self, bind_obj, event_obj):
            self._bind_obj = bind_obj
            self._event_obj = event_obj

        def get_bind(self, *_a, **_kw):
            return self._bind_obj

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = [str(v) for v in (stmt.compile().params or {}).values()]
            if sql.startswith("SELECT futures_outcomes."):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: self._event_obj)
            if "FROM sports" in sql and "teams" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1, key="basketball_nba")])
            if "FROM futures_markets" in sql and "market_tier" not in sql and "EXISTS" not in sql:
                if any("Alpha" in v or "Beta" in v for v in bound):
                    series_sqls.append(sql)
                    return SimpleNamespace(all=lambda: [])
                elif any("series" in v.lower() for v in bound):
                    probe_sqls.append(sql)
                    return SimpleNamespace(all=lambda: [SimpleNamespace(id=9902)])
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(
                all=lambda: [],
                first=lambda: None,
                scalars=lambda: SimpleNamespace(all=lambda: []),
                scalar_one_or_none=lambda: None,
            )

    monkeypatch.setattr(
        "app.utils.season_market_discovery.read", lambda *a, **kw: [101]
    )
    now_utc = datetime.now(timezone.utc)
    finished_event = SimpleNamespace(
        id=901,
        sport_id=1,
        sport=SimpleNamespace(id=1, key="basketball_nba"),
        status="completed",
        home_team_name="Alpha Club",
        away_team_name="Beta Club",
        commence_time=now_utc - timedelta(days=3),
        completed_at=now_utc - timedelta(days=3) + timedelta(hours=2),
    )
    sess = _FakeSeriesSession(object(), finished_event)
    with patch("app.utils.league_scope.exclusion_condition", return_value=None):
        await events_route._build_related_futures(901, sess, debug=False)

    assert len(probe_sqls) == 1
    assert len(series_sqls) == 1
    for sql in probe_sqls + series_sqls:
        assert "futures_markets.event_id IS NULL" in sql
        assert "futures_markets.updated_at >=" in sql

    live_event = SimpleNamespace(
        id=902,
        sport_id=1,
        sport=SimpleNamespace(id=1, key="basketball_nba"),
        status="scheduled",
        home_team_name="Alpha Club",
        away_team_name="Beta Club",
        commence_time=now_utc + timedelta(days=7),
        completed_at=None,
    )
    probe_sqls.clear()
    series_sqls.clear()
    live_sess = _FakeSeriesSession(object(), live_event)
    with patch("app.utils.league_scope.exclusion_condition", return_value=None):
        await events_route._build_related_futures(902, live_sess, debug=False)

    assert len(probe_sqls) == 1
    assert len(series_sqls) == 1
    for sql in probe_sqls + series_sqls:
        assert "futures_markets.event_id IS NULL" in sql
        assert "futures_markets.updated_at >=" not in sql


@pytest.mark.asyncio
async def test_faceted_search_caches_coalesces_reuses_facets_and_evicts(monkeypatch):
    events_route._reset_faceted_cache_for_tests()
    bind_obj = object()
    facet_sql_calls = 0
    count_calls = 0

    class _FacetedSession(AsyncSession):
        def __init__(self, bind):
            self._bind = bind

        def get_bind(self, *_a, **_kw):
            return self._bind

        async def execute(self, stmt, params=None):
            nonlocal facet_sql_calls, count_calls
            sql = str(stmt)
            if "jsonb_array_elements_text" in sql:
                facet_sql_calls += 1
                await asyncio.sleep(0.01)
                return SimpleNamespace(all=lambda: [("sport", "sport:nba", 3)])
            if "count(" in sql.lower():
                count_calls += 1
                return SimpleNamespace(scalar=lambda: 1)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    fake_unified = SimpleNamespace(events=[], by_id={})
    with (
        patch("app.utils.unified_game_read.load_unified_game_reads", AsyncMock(return_value=fake_unified)),
        patch.object(events_route, "_load_gei_percentiles", AsyncMock(return_value={})),
        patch.object(events_route, "_build_team_lookup", AsyncMock(return_value={})),
    ):
        db = _FacetedSession(bind_obj)
        first, second = await asyncio.gather(
            events_route.faceted_search(
                tags=None, sport="nba", event_status=None, stakes=None,
                narrative=None, audience=None, days=7, page=1, per_page=25, db=db
            ),
            events_route.faceted_search(
                tags=None, sport="nba", event_status=None, stakes=None,
                narrative=None, audience=None, days=7, page=1, per_page=25, db=db
            ),
        )
        assert count_calls == 1
        assert facet_sql_calls == 1
        assert first["facets"] == {"sport": [{"tag": "sport:nba", "count": 3}]}
        assert second["facets"] == first["facets"]

        # Mutate returned dict; cached entry must stay clean.
        first["facets"]["sport"].append({"tag": "mutated", "count": 99})
        third = await events_route.faceted_search(
            tags=None, sport="nba", event_status=None, stakes=None,
            narrative=None, audience=None, days=7, page=1, per_page=25, db=db
        )
        assert count_calls == 1
        assert len(third["facets"]["sport"]) == 1

        # Page 2 reuses cached facets without re-running facet_sql.
        page2 = await events_route.faceted_search(
            tags=None, sport="nba", event_status=None, stakes=None,
            narrative=None, audience=None, days=7, page=2, per_page=25, db=db
        )
        assert count_calls == 2
        assert facet_sql_calls == 1
        assert page2["page"] == 2

        # bind_token == 0 bypasses L1 cache cleanly.
        unpooled = _FacetedSession(None)
        await events_route.faceted_search(
            tags=None, sport="nba", event_status=None, stakes=None,
            narrative=None, audience=None, days=7, page=1, per_page=25, db=unpooled
        )
        assert count_calls == 3
        assert facet_sql_calls == 2

        # LRU eviction keeps cache size bounded at _FACETED_CACHE_MAX_ENTRIES.
        for p in range(3, events_route._FACETED_CACHE_MAX_ENTRIES + 10):
            await events_route.faceted_search(
                tags=None, sport="nba", event_status=None, stakes=None,
                narrative=None, audience=None, days=7, page=p, per_page=25, db=db
            )
        assert len(events_route._FACETED_SEARCH_CACHE) == events_route._FACETED_CACHE_MAX_ENTRIES

    events_route._reset_faceted_cache_for_tests()
