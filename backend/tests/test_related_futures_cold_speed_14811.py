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
    yield
    events_route._related_futures_cache.clear()
    events_route._RELATED_FUTURES_INFLIGHT.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()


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


def test_series_eligibility_skips_non_series_sports():
    assert events_route._related_futures_sport_has_series("basketball_nba") is True
    assert events_route._related_futures_sport_has_series("icehockey_nhl") is True
    assert events_route._related_futures_sport_has_series("baseball_mlb") is True
    assert events_route._related_futures_sport_has_series("americanfootball_ncaaf") is False
    assert events_route._related_futures_sport_has_series("basketball_ncaab") is False
    assert events_route._related_futures_sport_has_series("soccer_epl") is False


@pytest.mark.asyncio
async def test_slow_case_skips_series_scan_and_defers_bookmaker_counts(monkeypatch):
    """Slow-case guard: non-series sports skip series ILIKE, and bookmaker counts run only on matched outcomes."""
    event = _make_event(15195960, sport_key="americanfootball_ncaaf", sport_id=77)
    all_outcomes = _make_outcomes(count_matched=4, count_unrelated=196, sport_id=77)
    executed_sql: list[str] = []
    seen_bm_oids: list[int] = []

    class _MockDb:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            executed_sql.append(sql)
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
    assert not any("LIKE :name_" in s and "futures_markets" in s and "series" in s.lower() for s in executed_sql)
    assert set(seen_bm_oids) == {1000, 1001, 1002, 1003}
    assert all(f["bookmaker_count"] == 7 for f in resp["home_team_futures"] + resp["away_team_futures"])
    assert "stage_ms" in resp["_debug"]
    assert "total_ms" in resp["_debug"]


@pytest.mark.asyncio
async def test_sport_roster_and_family_caches_reuse_plain_data_within_bind_and_isolate_across_binds(
    monkeypatch,
):
    """Consecutive cold event builds in one sport skip re-querying all teams, isolated by engine bind."""
    event = _make_event(15195961, sport_key="americanfootball_ncaaf", sport_id=78)
    all_outcomes = _make_outcomes(count_matched=2, count_unrelated=0, sport_id=78)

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
                return SimpleNamespace(all=lambda: [(1, 1)])
            if "FROM futures_markets" in sql and "market_tier" in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=8801, market_tier=1)])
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
        await events_route._build_related_futures(event.id, sess_a1, debug=False)
        await events_route._build_related_futures(event.id, sess_a2, debug=False)
        await events_route._build_related_futures(event.id, sess_b1, debug=False)

    assert sess_a1.all_roster_queries == 1
    assert sess_a1.family_queries == 1
    assert sess_a2.all_roster_queries == 0
    assert sess_a2.family_queries == 0
    assert sess_b1.all_roster_queries == 1
    assert sess_b1.family_queries == 1
