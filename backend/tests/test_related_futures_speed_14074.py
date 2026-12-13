"""Guard tests for #14074: /related-futures cold-build speedups without payload changes."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import events as events_route
from app.services import league_context
from app.tasks import redis_state

pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")

NOW = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clear_rf_caches():
    events_route._related_futures_cache.clear()
    events_route._RELATED_FUTURES_INFLIGHT.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._SERIES_SPORTS_CACHE.clear()
    yield
    events_route._related_futures_cache.clear()
    events_route._RELATED_FUTURES_INFLIGHT.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._SERIES_SPORTS_CACHE.clear()


def _make_outcome(
    *,
    oid: int,
    market: SimpleNamespace,
    name: str,
    team_id: int,
    prob: float = 0.42,
):
    return SimpleNamespace(
        id=oid,
        market_id=market.id,
        market=market,
        external_id=f"ext-{oid}",
        name=name,
        team_id=team_id,
        current_probability=prob,
        probability_change_24h=0.01,
        opening_probability=prob - 0.01,
        rank=1,
        current_yes_bid=prob - 0.01,
        current_yes_ask=prob + 0.01,
        last_updated=NOW - timedelta(minutes=2),
        price_changed_at=None,
        resolution_source=None,
        is_winner=None,
        image_url=None,
    )


@pytest.mark.asyncio
async def test_build_related_futures_skips_bookmaker_scan_on_single_venue_game_props_and_scopes_withheld(
    monkeypatch,
):
    event = SimpleNamespace(
        id=15184651,
        sport_id=1,
        sport=SimpleNamespace(key="americanfootball_nfl", name="NFL"),
        home_team_name="Kansas City Chiefs",
        away_team_name="Cincinnati Bengals",
        home_team_id=101,
        away_team_id=102,
        commence_time=NOW + timedelta(hours=3),
        completed_at=None,
        status="scheduled",
        box_score_data=None,
        win_probability_sources=None,
        home_score=None,
        away_score=None,
        espn_win_prob_home=None,
        period=None,
        game_clock=None,
    )
    odds_season_mkt = SimpleNamespace(
        id=1001,
        sport_id=1,
        source="odds_api",
        external_id="odds-sb",
        name="Super Bowl Winner",
        status="open",
        market_tier=1,
        event_id=None,
        resolution_date=NOW + timedelta(days=60),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="championship",
        market_metadata=None,
    )
    kalshi_prop_mkt = SimpleNamespace(
        id=2001,
        sport_id=1,
        source="kalshi",
        external_id="KX-PROP-2001",
        name="Kansas City vs Cincinnati: Receiving Yards",
        status="open",
        market_tier=5,
        event_id=15184651,
        resolution_date=NOW + timedelta(hours=6),
        mutually_exclusive=False,
        settled_at=None,
        group_id=None,
        category="championship",
        market_metadata=None,
    )
    pm_prop_mkt = SimpleNamespace(
        id=2002,
        sport_id=1,
        source="polymarket",
        external_id="pm-prop-2002",
        name="Chiefs vs. Bengals - Player Props",
        status="open",
        market_tier=5,
        event_id=15184651,
        resolution_date=NOW + timedelta(hours=6),
        mutually_exclusive=False,
        settled_at=None,
        group_id=None,
        category="championship",
        market_metadata=None,
    )
    outcomes = [
        _make_outcome(oid=10001, market=odds_season_mkt, name="Kansas City Chiefs", team_id=101, prob=0.22),
        _make_outcome(oid=20001, market=kalshi_prop_mkt, name="Kansas City Chiefs WR Over 60.5", team_id=101, prob=0.55),
        _make_outcome(oid=20002, market=pm_prop_mkt, name="Cincinnati Bengals WR Over 59.5", team_id=102, prob=0.61),
    ]

    class _MockDb(AsyncSession):
        def __init__(self):
            self._bind = object()

        def get_bind(self, *_a, **_kw):
            return self._bind

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "teams" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1, key="americanfootball_nfl")])
            if "FROM futures_markets" in sql and "GROUP BY" in sql:
                return SimpleNamespace(all=lambda: [(1, 1)])
            if "FROM futures_markets" in sql and "market_tier" in sql and "group_id" not in sql:
                bound = [str(v) for v in (stmt.compile().params or {}).values()]
                if any("15184651" in b for b in bound):
                    return SimpleNamespace(all=lambda: [SimpleNamespace(id=2001), SimpleNamespace(id=2002)])
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1001, market_tier=1)])
            if "FROM futures_markets" in sql and "EXISTS" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM futures_outcomes" in sql and "GROUP BY" not in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: outcomes))
            if "FROM teams" in sql:
                return SimpleNamespace(first=lambda: None, all=lambda: [])
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one_or_none=lambda: None)

    seen_bm_oids: list[int] = []
    seen_scoped_withheld: list[dict[int, set[int]] | None] = []

    async def _fake_count(_db, oids):
        seen_bm_oids.extend(oids)
        return {10001: 9}

    async def _fake_withheld(_db, _mids, *, live_play=False, only_outcome_ids_by_market=None):
        seen_scoped_withheld.append(only_outcome_ids_by_market)
        return set()

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", _fake_count)
    with (
        patch.object(events_route, "_related_futures_withheld_ids", _fake_withheld),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)),
    ):
        resp, _status, _mids, cacheable = await events_route._build_related_futures(
            event.id, _MockDb(), debug=True
        )

    assert cacheable is True
    # Only the multi-bookmaker odds_api season row queries futures_odds_snapshots;
    # single-venue Tier-5 game props skip the probe and default cleanly to 1.
    assert seen_bm_oids == [10001]
    assert seen_scoped_withheld == [{1001: {10001}, 2001: {20001}, 2002: {20002}}]
    by_oid = {
        r["outcome_id"]: r for r in resp["home_team_futures"] + resp["away_team_futures"]
    }
    assert by_oid[10001]["bookmaker_count"] == 9
    assert by_oid[20001]["bookmaker_count"] == 1
    assert by_oid[20002]["bookmaker_count"] == 1


@pytest.mark.asyncio
async def test_related_futures_withheld_ids_forwards_only_outcome_ids_by_market(monkeypatch):
    board = SimpleNamespace(
        id=5501,
        source="polymarket",
        status="open",
        market_type="prop",
        market_metadata=None,
        updated_at=NOW,
        outcomes=[
            SimpleNamespace(id=55010, last_updated=NOW),
            SimpleNamespace(id=55011, last_updated=NOW),
        ],
    )
    for o in board.outcomes:
        o.market = board

    class _MockDb:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [board]), all=lambda: [])

    captured_kwargs: dict = {}

    async def _fake_batch(_db, market_list, **kwargs):
        captured_kwargs.update(kwargs)
        return {5501: {55010}}

    monkeypatch.setattr(events_route, "_can_batch_related_futures_withheld", lambda *_a: True)
    with (
        patch("app.utils.futures_price_screen.withheld_price_outcome_ids_for_markets", side_effect=_fake_batch),
        patch.object(events_route, "_fleet_newest_observation", AsyncMock(return_value=NOW)),
    ):
        scoped = await events_route._related_futures_withheld_ids(
            _MockDb(), [5501], only_outcome_ids_by_market={5501: {55010}}
        )

    assert captured_kwargs == {"only_outcome_ids_by_market": {5501: {55010}}}
    assert 55010 in scoped


@pytest.mark.asyncio
async def test_enrich_event_with_context_uses_loaded_sport_and_cached_primary_grid(monkeypatch):
    class _FakeRedis:
        def __init__(self):
            self.store: dict[str, tuple[int, str]] = {}

        def get(self, key):
            entry = self.store.get(key)
            return entry[1] if entry else None

        def setex(self, key, ttl, value):
            self.store[key] = (ttl, value)
            return True

    fake_redis = _FakeRedis()
    fake_redis.setex(
        "bainluck:category:playoffs:nba",
        3600,
        json.dumps(
            {
                "columns": [{"key": "championship", "label": "Champion"}],
                "teams": [
                    {
                        "name": "Boston Celtics",
                        "team_id": 10,
                        "short_name": "BOS",
                        "stages": [
                            {
                                "key": "championship",
                                "label": "Champion",
                                "probability": 0.28,
                                "state": "live",
                            }
                        ],
                    }
                ],
            }
        ),
    )
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: fake_redis)
    monkeypatch.setattr(
        league_context,
        "_compute_league_context",
        AsyncMock(side_effect=AssertionError("should not recompute when primary grid is cached")),
    )

    event = SimpleNamespace(
        id=99,
        sport_id=1,
        sport=SimpleNamespace(key="basketball_nba"),
        home_team_name="Boston Celtics",
        away_team_name="Miami Heat",
        home_team_id=10,
        away_team_id=20,
    )
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=AssertionError("should not query Sport.key when sport loaded"))
    )

    ctx = await league_context.enrich_event_with_context(event, db)
    assert ctx is not None
    assert ctx["league_slug"] == "nba"
    assert ctx["home_team"]["cells"]["championship"] == 0.28
    assert "bainluck:league_context:nba" in fake_redis.store
