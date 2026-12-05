"""Cold-build speedup and slow-case guard tests for #14811."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import events as events_route

pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")

PAST_NOW = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clear_caches():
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


def _make_event(event_id: int, *, sport_key: str, sport_id: int = 99) -> SimpleNamespace:
    return SimpleNamespace(
        id=event_id,
        sport_id=sport_id,
        sport=SimpleNamespace(key=sport_key, name=sport_key),
        home_team_name="Alpha Bears",
        away_team_name="Beta Wolves",
        home_team_id=501,
        away_team_id=502,
        commence_time=PAST_NOW + timedelta(days=1),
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


def _make_outcomes(count_matched: int, count_unrelated: int, *, sport_id: int = 99):
    market = SimpleNamespace(
        id=8801,
        sport_id=sport_id,
        source="kalshi",
        external_id="mkt-8801",
        name="Championship Winner",
        status="open",
        market_tier=1,
        event_id=None,
        resolution_date=PAST_NOW + timedelta(days=90),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="football",
        market_metadata=None,
    )
    rows = []
    for idx in range(count_matched):
        is_home = idx % 2 == 0
        rows.append(
            SimpleNamespace(
                id=1000 + idx,
                market_id=market.id,
                market=market,
                external_id=f"out-matched-{idx}",
                name="Alpha Bears" if is_home else "Beta Wolves",
                team_id=501 if is_home else 502,
                current_probability=0.25,
                probability_change_24h=0.02,
                opening_probability=0.20,
                rank=None,
                current_yes_bid=0.24,
                current_yes_ask=0.26,
                last_updated=PAST_NOW - timedelta(minutes=5),
                price_changed_at=None,
                resolution_source=None,
                is_winner=None,
                image_url=None,
            )
        )
    for idx in range(count_unrelated):
        rows.append(
            SimpleNamespace(
                id=5000 + idx,
                market_id=market.id,
                market=market,
                external_id=f"out-other-{idx}",
                name=f"Unrelated Club {idx}",
                team_id=9000 + idx,
                current_probability=0.05,
                probability_change_24h=0.0,
                opening_probability=None,
                rank=None,
                current_yes_bid=0.04,
                current_yes_ask=0.06,
                last_updated=PAST_NOW - timedelta(minutes=5),
                price_changed_at=None,
                resolution_source=None,
                is_winner=None,
                image_url=None,
            )
        )
    return rows


@pytest.mark.asyncio
async def test_series_db_probe_discovers_outside_sport_and_skips_empty_sport(monkeypatch):
    """Cached DB probe allows any sport with open series markets and skips Pass 3 when none exist."""
    series_market = SimpleNamespace(
        id=9901,
        sport_id=None,
        source="kalshi",
        external_id="KXTMP-SERIES-9901",
        name="Alpha Bears vs Beta Wolves Series Winner",
        status="open",
        market_tier=5,
        event_id=None,
        resolution_date=PAST_NOW + timedelta(days=30),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="cricket",
        market_metadata=None,
    )
    series_outcome = SimpleNamespace(
        id=99010,
        market_id=9901,
        market=series_market,
        external_id="out-series-9901",
        name="Alpha Bears",
        team_id=501,
        current_probability=0.55,
        probability_change_24h=0.0,
        opening_probability=0.50,
        rank=None,
        current_yes_bid=0.54,
        current_yes_ask=0.56,
        last_updated=PAST_NOW - timedelta(minutes=5),
        price_changed_at=None,
        resolution_source=None,
        is_winner=None,
        image_url=None,
    )

    class _SeriesSession(AsyncSession):
        def __init__(self, bind_obj, *, has_series: bool):
            self._bind_obj = bind_obj
            self._has_series = has_series
            self.series_probe_queries = 0
            self.series_pass3_queries = 0

        def get_bind(self, *_a, **_kw):
            return self._bind_obj

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = [str(v) for v in (stmt.compile().params or {}).values()]
            if "FROM events" in sql:
                ev = _make_event(
                    15195970 if self._has_series else 15195971,
                    sport_key="cricket_test_match" if self._has_series else "americanfootball_ncaaf",
                    sport_id=79 if self._has_series else 77,
                )
                return SimpleNamespace(scalar_one_or_none=lambda: ev)
            if "FROM sports" in sql and "teams" not in sql:
                sk = "cricket_test_match" if self._has_series else "americanfootball_ncaaf"
                sid = 79 if self._has_series else 77
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=sid, key=sk)])
            if "FROM futures_outcomes" in sql:
                if self._has_series:
                    return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [series_outcome]))
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
            if "FROM futures_markets" in sql and "market_tier" not in sql:
                if any("Alpha" in v or "Beta" in v for v in bound):
                    self.series_pass3_queries += 1
                    return SimpleNamespace(all=lambda: [SimpleNamespace(id=9901)] if self._has_series else [])
                self.series_probe_queries += 1
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=9901)] if self._has_series else [])
            if "FROM teams" in sql and "JOIN sports" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM teams" in sql and "roster_players IS NOT NULL" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM teams" in sql:
                team_id = 502 if any("Beta" in v for v in bound) else 501
                return SimpleNamespace(
                    first=lambda tid=team_id: SimpleNamespace(id=tid, alternate_names=[], roster_players=None),
                    all=lambda: [],
                )
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one_or_none=lambda: None)

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", AsyncMock(return_value={99010: 1}))
    with (
        patch.object(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set())),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)),
    ):
        bind_cricket = object()
        s_cricket_1 = _SeriesSession(bind_cricket, has_series=True)
        resp_c1, *_ = await events_route._build_related_futures(15195970, s_cricket_1, debug=False)
        assert s_cricket_1.series_probe_queries == 1
        assert s_cricket_1.series_pass3_queries == 1
        assert [m["market_id"] for m in resp_c1["series_markets"]] == [9901]

        bind_ncaaf = object()
        s_ncaaf_1 = _SeriesSession(bind_ncaaf, has_series=False)
        s_ncaaf_2 = _SeriesSession(bind_ncaaf, has_series=False)
        await events_route._build_related_futures(15195971, s_ncaaf_1, debug=False)
        await events_route._build_related_futures(15195971, s_ncaaf_2, debug=False)
        assert s_ncaaf_1.series_probe_queries == 1
        assert s_ncaaf_1.series_pass3_queries == 0
        assert s_ncaaf_2.series_probe_queries == 0
        assert s_ncaaf_2.series_pass3_queries == 0


@pytest.mark.asyncio
async def test_slow_case_skips_series_scan_and_defers_bookmaker_counts(monkeypatch):
    """Slow-case guard: non-series sports skip series ILIKE, and bookmaker counts run only on matched outcomes."""
    event = _make_event(15195960, sport_key="americanfootball_ncaaf", sport_id=77)
    all_outcomes = _make_outcomes(count_matched=4, count_unrelated=196, sport_id=77)
    executed_sql: list[tuple[str, list[str]]] = []
    seen_bm_oids: list[int] = []

    class _MockDb(AsyncSession):
        def __init__(self):
            self._bind = object()

        def get_bind(self, *_a, **_kw):
            return self._bind

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = [str(v) for v in (stmt.compile().params or {}).values()]
            executed_sql.append((sql, bound))
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "teams" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=77, key="americanfootball_ncaaf")])
            if "FROM futures_outcomes" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: all_outcomes))
            if "GROUP BY" in sql and "futures_markets" in sql:
                return SimpleNamespace(all=lambda: [(1, 1)])
            if "FROM futures_markets" in sql and "market_tier" in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=8801, market_tier=1)])
            if "FROM teams" in sql and "JOIN sports" not in sql and "roster_players IS NOT NULL" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM teams" in sql and "JOIN sports" in sql:
                return SimpleNamespace(
                    all=lambda: [
                        SimpleNamespace(
                            id=501,
                            sport_id=77,
                            name="Alpha Bears",
                            abbreviation="ALP",
                            location="Alpha",
                            alternate_names=[],
                            logo_url_small=None,
                            logo_url=None,
                        ),
                        SimpleNamespace(
                            id=502,
                            sport_id=77,
                            name="Beta Wolves",
                            abbreviation="BET",
                            location="Beta",
                            alternate_names=[],
                            logo_url_small=None,
                            logo_url=None,
                        ),
                    ]
                )
            if "FROM teams" in sql:
                bound = [str(v) for v in (stmt.compile().params or {}).values()]
                team_id = 502 if any("Beta" in v for v in bound) else 501
                return SimpleNamespace(
                    first=lambda tid=team_id: SimpleNamespace(id=tid, alternate_names=[], roster_players=None),
                    all=lambda: [],
                )
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one_or_none=lambda: None)

    async def _fake_count(_db, oids):
        seen_bm_oids.extend(oids)
        return {oid: 7 for oid in oids}

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", _fake_count)
    with (
        patch.object(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set())),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)),
    ):
        resp, _status, _mids, cacheable = await events_route._build_related_futures(
            event.id, _MockDb(), debug=True
        )

    assert cacheable is True
    assert not any(
        s.startswith("SELECT futures_markets.id FROM futures_markets")
        and "%series%" in b
        and any("Alpha" in v or "Beta" in v for v in b)
        for s, b in executed_sql
    )
    assert set(seen_bm_oids) == {1000, 1001, 1002, 1003}
    assert all(f["bookmaker_count"] == 7 for f in resp["home_team_futures"] + resp["away_team_futures"])
    assert "stage_ms" not in resp["_debug"]
    assert "total_ms" not in resp["_debug"]


@pytest.mark.asyncio
async def test_sport_roster_and_family_caches_reuse_plain_data_within_bind_and_isolate_across_binds(
    monkeypatch,
):
    """Consecutive cold event builds in one sport skip re-querying all teams, isolated by engine bind."""
    event = _make_event(15195961, sport_key="americanfootball_ncaaf", sport_id=78)
    player_market = SimpleNamespace(
        id=8801,
        sport_id=78,
        source="kalshi",
        external_id="mkt-8801",
        name="Alpha Bears MVP",
        status="open",
        market_tier=3,
        event_id=None,
        resolution_date=PAST_NOW + timedelta(days=90),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="americanfootball",
        market_metadata=None,
    )
    all_outcomes = [
        SimpleNamespace(
            id=1000,
            market_id=8801,
            market=player_market,
            external_id="out-qb-1",
            name="QB One",
            team_id=501,
            current_probability=0.35,
            probability_change_24h=0.01,
            opening_probability=0.30,
            rank=None,
            current_yes_bid=0.34,
            current_yes_ask=0.36,
            last_updated=PAST_NOW - timedelta(minutes=5),
            price_changed_at=None,
            resolution_source=None,
            is_winner=None,
            image_url=None,
        ),
        *_make_outcomes(count_matched=1, count_unrelated=0, sport_id=78),
    ]
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._SERIES_SPORTS_CACHE.clear()

    class _CountingAsyncSession(AsyncSession):
        def __init__(self, bind_obj):
            self._bind_obj = bind_obj
            self.all_roster_queries = 0
            self.family_queries = 0

        def get_bind(self, *_a, **_kw):
            return self._bind_obj

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "teams" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=78, key="americanfootball_ncaaf")])
            if "FROM futures_outcomes" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: all_outcomes))
            if "GROUP BY" in sql and "futures_markets" in sql:
                return SimpleNamespace(all=lambda: [(3, 1)])
            if "FROM futures_markets" in sql and "market_tier" in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=8801, market_tier=3)])
            if "FROM teams" in sql and "JOIN sports" not in sql and "roster_players IS NOT NULL" in sql:
                self.all_roster_queries += 1
                return SimpleNamespace(
                    all=lambda: [
                        SimpleNamespace(
                            roster_players=[{"name": "QB One", "espn_id": "123", "headshot": "https://img/1.png"}]
                        )
                    ]
                )
            if "FROM teams" in sql and "JOIN sports" in sql:
                self.family_queries += 1
                return SimpleNamespace(
                    all=lambda: [
                        SimpleNamespace(
                            id=501,
                            sport_id=78,
                            name="Alpha Bears",
                            abbreviation="ALP",
                            location="Alpha",
                            alternate_names=[],
                            logo_url_small=None,
                            logo_url=None,
                        )
                    ]
                )
            if "FROM teams" in sql:
                bound = [str(v) for v in (stmt.compile().params or {}).values()]
                team_id = 502 if any("Beta" in v for v in bound) else 501
                return SimpleNamespace(
                    first=lambda tid=team_id: SimpleNamespace(id=tid, alternate_names=[], roster_players=None),
                    all=lambda: [],
                )
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one_or_none=lambda: None)

    bind_a = object()
    bind_b = object()
    sess_a1 = _CountingAsyncSession(bind_a)
    sess_a2 = _CountingAsyncSession(bind_a)
    sess_b1 = _CountingAsyncSession(bind_b)

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", AsyncMock(return_value={1000: 2, 1001: 2}))
    with (
        patch.object(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set())),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)),
    ):
        resp_a1, *_ = await events_route._build_related_futures(event.id, sess_a1, debug=False)
        qb_row_a1 = next(r for r in resp_a1["home_team_futures"] if r["outcome_name"] == "QB One")
        qb_row_a1["matched_player"]["headshot"] = "https://mutated/bad.png"
        resp_a2, *_ = await events_route._build_related_futures(event.id, sess_a2, debug=False)
        qb_row_a2 = next(r for r in resp_a2["home_team_futures"] if r["outcome_name"] == "QB One")
        await events_route._build_related_futures(event.id, sess_b1, debug=False)

    assert qb_row_a2["matched_player"]["headshot"] == "https://img/1.png"
    cached_entry = events_route._SPORT_PLAYER_META_CACHE[(id(bind_a), 78)][1]["qb one"]
    assert cached_entry["headshot"] == "https://img/1.png"
    assert sess_a1.all_roster_queries == 1
    assert sess_a1.family_queries == 1
    assert sess_a2.all_roster_queries == 0
    assert sess_a2.family_queries == 0
    assert sess_b1.all_roster_queries == 1
    assert sess_b1.family_queries == 1


@pytest.mark.asyncio
async def test_series_probe_uses_exact_pass_filters_for_wide_arm_market_cold_and_warm(
    monkeypatch,
):
    """A series market with sport_id outside compatible_sport_ids is still found cold and warm."""
    wide_market = SimpleNamespace(
        id=9902,
        sport_id=999,  # Outside compatible_sport_ids=[1]; admitted via KXNBA% wide arm
        source="kalshi",
        external_id="KXNBASERIES-26-ALPHA-BETA",
        name="Alpha Bears vs Beta Wolves Series Winner",
        status="open",
        market_tier=5,
        event_id=None,
        resolution_date=PAST_NOW + timedelta(days=30),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="basketball",
        market_metadata=None,
    )
    wide_outcome = SimpleNamespace(
        id=99020,
        market_id=9902,
        market=wide_market,
        external_id="out-series-9902",
        name="Alpha Bears",
        team_id=501,
        current_probability=0.58,
        probability_change_24h=0.0,
        opening_probability=0.50,
        rank=None,
        current_yes_bid=0.57,
        current_yes_ask=0.59,
        last_updated=PAST_NOW - timedelta(minutes=5),
        price_changed_at=None,
        resolution_source=None,
        is_winner=None,
        image_url=None,
    )
    event = _make_event(15195972, sport_key="basketball_nba", sport_id=1)

    class _WideArmSeriesSession(AsyncSession):
        def __init__(self, bind_obj):
            self._bind_obj = bind_obj
            self.series_probe_queries = 0
            self.series_pass3_queries = 0

        def get_bind(self, *_a, **_kw):
            return self._bind_obj

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = [str(v) for v in (stmt.compile().params or {}).values()]
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "teams" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1, key="basketball_nba")])
            if "FROM futures_outcomes" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [wide_outcome]))
            if "FROM futures_markets" in sql and "market_tier" not in sql and "EXISTS" not in sql:
                if any("Alpha" in v or "Beta" in v for v in bound):
                    self.series_pass3_queries += 1
                    admitted = any(v == "KXNBA%" for v in bound)
                    return SimpleNamespace(all=lambda: [SimpleNamespace(id=9902)] if admitted else [])
                if any("series" in v.lower() for v in bound):
                    self.series_probe_queries += 1
                    assert "futures_markets.sport_id IS NULL" not in sql
                    admitted = any(v == "KXNBA%" for v in bound) and (
                        "futures_markets.sport_id IS NULL" not in sql
                    )
                    return SimpleNamespace(all=lambda: [SimpleNamespace(id=9902)] if admitted else [])
            if "FROM teams" in sql:
                team_id = 502 if any("Beta" in v for v in bound) else 501
                return SimpleNamespace(
                    first=lambda tid=team_id: SimpleNamespace(id=tid, alternate_names=[], roster_players=None),
                    all=lambda: [],
                )
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one_or_none=lambda: None)

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", AsyncMock(return_value={99020: 1}))
    bind_shared = object()
    sess_cold = _WideArmSeriesSession(bind_shared)
    sess_warm = _WideArmSeriesSession(bind_shared)
    with (
        patch.object(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set())),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.enrich_event_with_context", AsyncMock(return_value=None)),
    ):
        resp_cold, *_ = await events_route._build_related_futures(15195972, sess_cold, debug=False)
        resp_warm, *_ = await events_route._build_related_futures(15195972, sess_warm, debug=False)

    assert sess_cold.series_probe_queries == 1
    assert sess_cold.series_pass3_queries == 1
    assert [m["market_id"] for m in resp_cold["series_markets"]] == [9902]
    assert sess_warm.series_probe_queries == 0
    assert sess_warm.series_pass3_queries == 1
    assert [m["market_id"] for m in resp_warm["series_markets"]] == [9902]
