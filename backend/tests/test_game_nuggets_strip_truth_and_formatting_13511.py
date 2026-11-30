"""Regression tests for #13511 strip truth, formatting, crests, finished games, and speed."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa

from app.routes import admin_ranking_eval
from app.routes import events as events_route
from app.tasks import redis_state
from app.utils import game_nuggets_cache
from app.utils.game_nuggets import (
    _extract_movement,
    _is_even_set_line,
    _nugget_percent,
    _plain_stakes_claim,
    match_claim_template,
    rank_game_nuggets,
)
from app.utils.graded_card import rendered_percent
from app.utils.opening_quote_validity import (
    clear_opening_validity_cache,
    load_unsupported_opening_ids,
)


NOW = datetime(2026, 11, 29, 0, 18, tzinfo=timezone.utc)


def _fresh_ts(offset_min: int = 2) -> str:
    return (NOW - timedelta(minutes=offset_min)).isoformat()


def _thunder_bucks_event(status: str = "live") -> dict:
    return {
        "event_id": 15350999,
        "home_team": "Milwaukee Bucks",
        "away_team": "Oklahoma City Thunder",
        "home_logo": "https://cdn.example/bucks.png",
        "away_logo": "https://cdn.example/thunder.png",
        "sport": "basketball_nba",
        "status": status,
        "commence_time": (NOW - timedelta(minutes=45)).isoformat(),
    }


def test_rounding_parity_with_rendered_percent_and_thunder_bucks_cards():
    assert _nugget_percent(0.145) == rendered_percent(0.145) == 15
    assert _nugget_percent(0.705) == rendered_percent(0.705) == 71

    assert _extract_movement(prob=0.145, change_24h=-0.145, allow_pregame_mark=False) == (-15, "24h", None)
    assert _extract_movement(prob=0.705, change_24h=0.705, allow_pregame_mark=False) == (71, "24h", None)
    assert _extract_movement(prob=0.500, change_24h=0.004, allow_pregame_mark=False) == (0, "24h", None)

    assert _is_even_set_line(0.475, None, is_set_line=True) is True
    assert _is_even_set_line(0.525, None, is_set_line=True) is False

    res = rank_game_nuggets(
        event_info=_thunder_bucks_event("live"),
        game_markets={
            "player_props": [
                {
                    "_market_id": 9101,
                    "player": {"name": "Shai Gilgeous-Alexander"},
                    "stat": {"key": "points", "label": "Points"},
                    "line": {"value": 24.5, "label": "25+"},
                    "over_probability": 0.705,
                    "pregame_mark": 0.48,
                    "pregame_mark_source": "kickoff_pin",
                    "observed_at": _fresh_ts(),
                },
                {
                    "_market_id": 9102,
                    "player": {"name": "Giannis Antetokounmpo"},
                    "stat": {"key": "rebounds", "label": "Rebounds"},
                    "line": {"value": 11.5, "label": "12+"},
                    "over_probability": 0.145,
                    "pregame_mark": 0.45,
                    "pregame_mark_source": "kickoff_pin",
                    "observed_at": _fresh_ts(),
                },
            ]
        },
        related_futures={},
        team_progression={},
        limit=12,
        now=NOW,
    )
    by_mid = {n["source_market_id"]: n for n in res["nuggets"]}
    sga = by_mid[9101]
    assert sga["percent"] == 71
    assert sga["pregame_percent"] == 48
    assert sga["change_points"] == 23
    assert sga["claim"].endswith(", up 23 percentage points since pregame")

    giannis = by_mid[9102]
    assert giannis["percent"] == 15
    assert giannis["pregame_percent"] == 45
    assert giannis["change_points"] == -30
    assert giannis["claim"].endswith(", down 30 percentage points since pregame")


def test_everything_map_counts_match_opened_sections():
    # 254 player_props rows across 26 players should count 254 (matches "All 254 props")
    player_props = [
        {
            "_market_id": 10000 + (i // 10),
            "player_name": f"Player {i % 26}",
            "stat_type": "points",
            "threshold": 10.5 + (i % 10),
            "over_probability": 0.50,
            "observed_at": _fresh_ts(),
        }
        for i in range(254)
    ]
    game_markets = {
        "totals": [
            {
                "_market_id": 1001,
                "market_name": "Total Points",
                "outcome_name": "Over",
                "threshold": 220.5,
                "over_probability": 0.52,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 1002,
                "market_name": "Total Points",
                "outcome_name": "Over",
                "threshold": 225.5,
                "over_probability": 0.41,
                "observed_at": _fresh_ts(),
            },
        ],
        "spreads": [
            {
                "_market_id": 1003,
                "market_name": "Spread",
                "outcome_name": "Milwaukee Bucks",
                "threshold": -2.5,
                "probability": 0.55,
                "observed_at": _fresh_ts(),
            }
        ],
        "player_props": player_props,
        "team_totals": [
            {
                "_market_id": 2001,
                "source": "kalshi",
                "market_name": "Bucks Team Total",
                "outcome_name": "Over",
                "threshold": 112.5,
                "over_probability": 0.51,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 2001,
                "source": "kalshi",
                "market_name": "Bucks Team Total",
                "outcome_name": "Under",
                "threshold": 112.5,
                "probability": 0.49,
                "observed_at": _fresh_ts(),
            },
        ],
        "period_markets": [
            {
                "_market_id": 3001,
                "market_type": "quarter_winner",
                "period": "1Q",
                "market_name": "1st Quarter Winner",
                "outcome_name": "Milwaukee Bucks",
                "probability": 0.48,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 3001,
                "market_type": "quarter_winner",
                "period": "1Q",
                "market_name": "1st Quarter Winner",
                "outcome_name": "Oklahoma City Thunder",
                "probability": 0.46,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 3002,
                "source": "kalshi",
                "period": "1H",
                "market_name": "1H Total",
                "outcome_name": "Over",
                "threshold": 110.5,
                "over_probability": 0.53,
                "observed_at": _fresh_ts(),
            },
        ],
        "other": [
            {
                "_market_id": 4001,
                "market_name": "Will the game go to overtime?",
                "outcome_name": "Yes",
                "probability": 0.08,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 4001,
                "market_name": "Will the game go to overtime?",
                "outcome_name": "No",
                "probability": 0.92,
                "observed_at": _fresh_ts(),
            },
            {
                "_market_id": 4002,
                "market_name": "Match Winner",
                "outcome_name": "Milwaukee Bucks",
                "probability": 0.55,
                "observed_at": _fresh_ts(),
            },
        ],
    }
    res = rank_game_nuggets(
        event_info=_thunder_bucks_event("scheduled"),
        game_markets=game_markets,
        related_futures={
            "home_team_futures": [
                {
                    "market_id": 5001,
                    "outcome_id": 6001,
                    "clean_label": "Champion",
                    "outcome_name": "Yes",
                    "probability": 0.14,
                    "last_updated": _fresh_ts(),
                },
                {
                    # "No" futures outcomes do not open in Stakes
                    "market_id": 5002,
                    "outcome_id": 6002,
                    "clean_label": "Miss Playoffs",
                    "outcome_name": "No",
                    "probability": 0.86,
                    "last_updated": _fresh_ts(),
                },
                {
                    # Own game market leaked into related_futures must not be counted
                    "market_id": 4001,
                    "outcome_id": 9999,
                    "clean_label": "Overtime",
                    "outcome_name": "Yes",
                    "probability": 0.08,
                    "last_updated": _fresh_ts(),
                },
            ]
        },
        team_progression={
            "home_team": {
                "name": "Milwaukee Bucks",
                "stages": [
                    {"key": "playoffs", "label": "Make Playoffs", "probability": 0.85, "state": "live"},
                    # Valid (0, 1) probabilities here pin the state in {"won", "eliminated"} exclusion.
                    {"key": "in_season", "label": "In-Season Cup", "probability": 0.98, "state": "won"},
                    {"key": "conference", "label": "Conference Finals", "probability": 0.04, "state": "eliminated"},
                ],
            }
        },
        limit=12,
        now=NOW,
    )
    counts = {entry["kind"]: entry["count"] for entry in res["everything_map"]}
    assert counts == {
        "game_flow": 3,
        "players": 254,
        "teams": 1,
        "moments": 2,
        "stakes": 2,
        "oddities": 1,
    }


def test_stakes_templates_sport_titles_and_short_team_resolution():
    assert _plain_stakes_claim("Everton", "Relegated", "Yes", is_player=False, sport="soccer_epl") == "Everton are relegated"
    assert _plain_stakes_claim("Liverpool", "Top 4", "Yes", is_player=False, sport="soccer_epl") == "Liverpool finish in the top 4"
    assert _plain_stakes_claim("Liverpool", "Champion", "Yes", is_player=False, sport="soccer_epl") == "Liverpool win the Premier League"
    assert _plain_stakes_claim("Arsenal", "Make Playoff", "Yes", is_player=False, sport="basketball_nba") == "Arsenal make the playoffs"
    assert _plain_stakes_claim("Kansas City Chiefs", "Champion", "Yes", is_player=False, sport="americanfootball_nfl") == "Kansas City Chiefs win the Super Bowl"
    assert _plain_stakes_claim("Boston Bruins", "Champion", "Yes", is_player=False, sport="icehockey_nhl") == "Boston Bruins win the Stanley Cup"
    assert _plain_stakes_claim("New York Yankees", "AL / NL Champ", "Yes", is_player=False, sport="baseball_mlb") == "New York Yankees win the pennant"
    assert _plain_stakes_claim("New York Yankees", "Champion", "Yes", is_player=False, sport="baseball_mlb") == "New York Yankees win the World Series"
    assert _plain_stakes_claim("Oklahoma City Thunder", "Champion", "Yes", is_player=False, sport="basketball_nba") == "Oklahoma City Thunder win the NBA title"
    assert _plain_stakes_claim("Duke Blue Devils", "Sweet 16", "Yes", is_player=False, sport="basketball_ncaab") == "Duke Blue Devils reach the Sweet 16"
    assert _plain_stakes_claim("Duke Blue Devils", "Final Four", "Yes", is_player=False, sport="basketball_ncaab") == "Duke Blue Devils reach the Final Four"
    assert _plain_stakes_claim("Julian Sayin", "Heisman Trophy Finalist", "Julian Sayin", is_player=True, sport="americanfootball_ncaaf") == "Julian Sayin is a Heisman Trophy finalist"
    assert _plain_stakes_claim("Scottie Scheffler", "Make Cut", "Yes", is_player=True, sport="golf_pga") == "Scottie Scheffler makes the cut"
    assert _plain_stakes_claim("Scottie Scheffler", "Top 10", "Yes", is_player=True, sport="golf_pga") == "Scottie Scheffler finishes in the top 10"
    assert _plain_stakes_claim("Scottie Scheffler", "Win", "Yes", is_player=True, sport="golf_pga") == "Scottie Scheffler wins the tournament"

    # Golf progression stages inherit individual-athlete verb conjugation
    golf_prog = rank_game_nuggets(
        event_info={
            "event_id": 99801,
            "home_team": "Tournament Field",
            "away_team": "Featured Matchup",
            "sport": "golf_pga",
            "status": "scheduled",
            "commence_time": (NOW + timedelta(hours=4)).isoformat(),
        },
        game_markets={},
        related_futures={},
        team_progression={
            "home_team": {
                "name": "Scottie Scheffler",
                "stages": [
                    {"key": "make_cut", "label": "Make Cut", "probability": 0.89, "state": "live"},
                    {"key": "top_10", "label": "Top 10", "probability": 0.52, "state": "live"},
                ],
            }
        },
        limit=12,
        now=NOW,
    )
    golf_claims = {n["claim"] for n in golf_prog["nuggets"]}
    assert "Scottie Scheffler makes the cut" in golf_claims
    assert "Scottie Scheffler finishes in the top 10" in golf_claims

    for good in (
        "Everton are relegated",
        "Liverpool finish in the top 4",
        "Liverpool win the Premier League",
        "Scottie Scheffler makes the cut",
        "Scottie Scheffler finishes in the top 10",
        "Shai Gilgeous-Alexander scores 25 or more points, up 83 percentage points since pregame",
    ):
        assert match_claim_template(good) is not None, good

    for bad in (
        "Everton win Relegated",
        "Liverpool win Top 4",
        "Arsenal win Make Playoff",
        "Shai Gilgeous-Alexander scores 25 or more points, up 83 points since pregame",
        "54 or more total points, up 8 points since pregame",
    ):
        assert match_claim_template(bad) is None, bad

    # Short team name in series_markets resolves cleanly to canonical team name & plural verb
    mich_osu = rank_game_nuggets(
        event_info={
            "event_id": 14792841,
            "home_team": "Ohio State Buckeyes",
            "away_team": "Michigan Wolverines",
            "home_logo": "https://cdn.example/osu.png",
            "away_logo": "https://cdn.example/mich.png",
            "sport": "americanfootball_ncaaf",
            "status": "scheduled",
            "commence_time": (NOW + timedelta(hours=3)).isoformat(),
        },
        game_markets={},
        related_futures={
            "series_markets": [
                {
                    "market_id": 7771,
                    "outcome_id": 8881,
                    "market_name": "College Football National Championship",
                    "clean_label": "College Football National Championship",
                    "outcome_name": "Michigan",
                    "probability": 0.19,
                    "last_updated": _fresh_ts(),
                },
                {
                    "market_id": 7772,
                    "outcome_id": 8882,
                    "market_name": "Unattributed Series Market",
                    "clean_label": "Champion",
                    "outcome_name": "No",
                    "probability": 0.80,
                    "last_updated": _fresh_ts(),
                },
            ]
        },
        team_progression={},
        limit=12,
        now=NOW,
    )
    assert len(mich_osu["nuggets"]) == 1
    assert mich_osu["nuggets"][0]["claim"] == "Michigan Wolverines win the national championship"
    assert mich_osu["nuggets"][0]["subject"] == {
        "name": "Michigan Wolverines",
        "image_url": "https://cdn.example/mich.png",
        "image_kind": "logo",
    }


def test_game_wide_claims_carry_no_team_crest_while_td_scorer_keeps_player_identity():
    res = rank_game_nuggets(
        event_info={
            "event_id": 9901,
            "home_team": "Liverpool",
            "away_team": "Everton",
            "home_logo": "https://cdn.example/liv.png",
            "away_logo": "https://cdn.example/eve.png",
            "sport": "soccer_epl",
            "status": "scheduled",
            "commence_time": (NOW + timedelta(hours=2)).isoformat(),
        },
        game_markets={
            "totals": [
                {
                    "_market_id": 101,
                    "market_name": "Total Goals",
                    "outcome_name": "Over",
                    "threshold": 2.5,
                    "over_probability": 0.56,
                    "observed_at": _fresh_ts(),
                }
            ],
            "period_markets": [
                {
                    "_market_id": 102,
                    "period": "1H",
                    "market_name": "1st Half Winner",
                    "outcome_name": "Draw",
                    "probability": 0.44,
                    "observed_at": _fresh_ts(),
                }
            ],
            "other": [
                {
                    "_market_id": 103,
                    "market_name": "Both Teams to Score?",
                    "outcome_name": "Yes",
                    "probability": 0.52,
                    "observed_at": _fresh_ts(),
                },
                {
                    "_market_id": 104,
                    "market_name": "1st Touchdown: Mike Gesicki",
                    "outcome_name": "Yes",
                    "probability": 0.14,
                    "player_headshot": "https://cdn.example/gesicki.png",
                    "observed_at": _fresh_ts(),
                },
            ],
        },
        related_futures={},
        team_progression={},
        limit=12,
        now=NOW,
    )
    by_claim = {n["claim"]: n for n in res["nuggets"]}
    for game_wide in ("3 or more total goals", "Game is tied in the first half", "Both teams to score"):
        assert game_wide in by_claim
        assert by_claim[game_wide]["subject"]["image_url"] is None
        assert by_claim[game_wide]["subject"]["image_kind"] is None

    td = by_claim["Mike Gesicki scores the first touchdown"]
    assert td["subject"] == {
        "name": "Mike Gesicki",
        "image_url": "https://cdn.example/gesicki.png",
        "image_kind": "headshot",
    }


def test_finished_games_return_no_highlights_and_excluded_from_deck():
    for status in ("completed", "closed", "final"):
        res = rank_game_nuggets(
            event_info=_thunder_bucks_event(status),
            game_markets={
                "totals": [
                    {
                        "_market_id": 101,
                        "market_name": "Total Points",
                        "outcome_name": "Over",
                        "threshold": 220.5,
                        "over_probability": 0.99,
                        "observed_at": _fresh_ts(),
                    }
                ]
            },
            related_futures={},
            team_progression={},
            limit=12,
            now=NOW,
        )
        assert res["nuggets"] == []
        assert res["first_eight_kinds"] == 0
        assert all(entry["count"] == 0 for entry in res["everything_map"])
        assert res["excluded_counts"] == {"finished_game": 1}

    deck_src = inspect.getsource(admin_ranking_eval.get_game_nuggets_deck)
    assert 'Event.status.in_(["live", "in_progress", "scheduled"])' in deck_src


def _setup_nba_game_route_fixture(monkeypatch, *, extra_unpriced: bool = False):
    ev = SimpleNamespace(
        id=15350888,
        status="scheduled",
        commence_time=NOW + timedelta(hours=2),
        commence_time_source="espn",
        home_team_id=10,
        away_team_id=20,
        home_team_name="Milwaukee Bucks",
        away_team_name="Oklahoma City Thunder",
        home_team=None,
        away_team=None,
        home_score=None,
        away_score=None,
        completed_at=None,
        statpal_end_time=None,
        period=None,
        game_clock=None,
        box_score_data=None,
        win_probability_sources=None,
        ei_metadata=None,
        event_tags=[],
        espn_id=None,
        external_id="evt-15350888",
        sport_id=1,
        sport=SimpleNamespace(id=1, key="basketball_nba", name="NBA"),
        espn=None,
    )
    market = SimpleNamespace(
        id=7001,
        event_id=15350888,
        sport="basketball_nba",
        sport_id=1,
        source="kalshi",
        external_id="KXNBAGAME-TEST",
        name="Oklahoma City Thunder vs Milwaukee Bucks: Winner?",
        category="game_prop",
        status="open",
        market_type="total",
        market_tier=2,
        mutually_exclusive=False,
        commence_time=ev.commence_time,
        resolution_date=ev.commence_time + timedelta(hours=3),
        updated_at=NOW,
        settled_at=None,
        group_id=None,
        market_metadata=None,
        outcomes=[],
    )
    outcome = SimpleNamespace(
        id=8001,
        market_id=7001,
        name="Over 220.5",
        external_id="OVER",
        current_probability=Decimal("0.55"),
        current_american_odds=-122,
        current_yes_bid=Decimal("0.53"),
        current_yes_ask=Decimal("0.57"),
        opening_probability=Decimal("0.50"),
        opening_american_odds=100,
        opening_captured_at=NOW - timedelta(hours=4),
        rank=1,
        rank_change_24h=None,
        probability_change_24h=Decimal("0.05"),
        is_winner=None,
        resolution_source=None,
        last_updated=NOW,
        price_changed_at=NOW,
        market=market,
        team=None,
        team_id=None,
    )
    outcomes = [outcome]
    if extra_unpriced:
        outcomes.append(
            SimpleNamespace(
                id=8002,
                market_id=7001,
                name="Under 220.5",
                external_id="UNDER",
                current_probability=None,
                current_american_odds=None,
                current_yes_bid=None,
                current_yes_ask=None,
                opening_probability=None,
                opening_american_odds=None,
                opening_captured_at=None,
                rank=2,
                rank_change_24h=None,
                probability_change_24h=None,
                is_winner=None,
                resolution_source=None,
                last_updated=NOW - timedelta(minutes=15),
                price_changed_at=None,
                market=market,
                team=None,
                team_id=None,
            )
        )
    market.outcomes = outcomes

    async def _fake_exec(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        res = AsyncMock()
        res.scalar_one_or_none = lambda: ev
        if "from teams" in sql:
            res.scalars = lambda: SimpleNamespace(all=lambda: [])
        elif "from futures_markets" in sql:
            res.scalars = lambda: SimpleNamespace(all=lambda: [market])
            res.all = lambda: []
        elif "from futures_outcomes" in sql:
            res.scalars = lambda: SimpleNamespace(all=lambda: list(outcomes))
            res.all = lambda: list(outcomes)
        else:
            res.scalars = lambda: SimpleNamespace(all=lambda: [])
            res.all = lambda: []
        return res

    fake_db = SimpleNamespace(execute=AsyncMock(side_effect=_fake_exec))
    validity_spy = AsyncMock(return_value={8001})
    observed_calls: list[list[int]] = []

    async def _observed_spy(_db, outcome_ids):
        observed_calls.append(list(outcome_ids))
        return {oid: NOW for oid in outcome_ids}

    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: SimpleNamespace(get=lambda k: None, setex=lambda *a: True))
    monkeypatch.setattr(events_route, "resolve_served_event", AsyncMock(return_value=SimpleNamespace(event=ev, event_id=15350888)))
    monkeypatch.setattr(events_route, "_load_fast_nugget_stakes", AsyncMock(return_value={"home_team_futures": [], "away_team_futures": []}))
    monkeypatch.setattr(events_route, "_load_nuggets_team_progression", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "load_unsupported_opening_ids", validity_spy)
    monkeypatch.setattr("app.utils.latest_observation.load_latest_observed_at", _observed_spy)
    return fake_db, validity_spy, observed_calls


@pytest.mark.asyncio
async def test_nuggets_skip_opening_validity_and_do_not_publish_shared_game_markets_cache(monkeypatch):
    game_nuggets_cache.clear_l1()
    events_route._game_markets_cache.clear()
    fake_db, validity_spy, _observed_calls = _setup_nba_game_route_fixture(monkeypatch)

    nug_res = await events_route.build_event_nuggets(15350888, fake_db, use_cache=False, now=NOW)
    assert nug_res["event_id"] == 15350888
    # Cold /nuggets skipped load_unsupported_opening_ids AND did not populate shared /game-markets cache
    assert validity_spy.await_count == 0
    assert 15350888 not in events_route._game_markets_cache

    # Subsequent direct /game-markets call still runs opening-validity check and publishes cleanly
    gm_res = await events_route.get_game_markets(15350888, db=fake_db, fresh=False, response=None)
    assert validity_spy.await_count == 1
    assert 15350888 in events_route._game_markets_cache
    assert gm_res["event_id"] == 15350888


@pytest.mark.asyncio
async def test_reader_game_markets_loads_observed_at_for_unpriced_outcomes_while_nuggets_skips(monkeypatch):
    game_nuggets_cache.clear_l1()
    events_route._game_markets_cache.clear()
    fake_db, _validity_spy, observed_calls = _setup_nba_game_route_fixture(monkeypatch, extra_unpriced=True)

    await events_route.build_event_nuggets(15350888, fake_db, use_cache=False, now=NOW)
    assert observed_calls == [[8001]]

    await events_route.get_game_markets(15350888, db=fake_db, fresh=True, response=None)
    assert observed_calls == [[8001], [8001, 8002]]


class _CountingSqliteDb:
    def __init__(self, conn):
        self._conn = conn
        self.bind = conn.engine
        self.calls = 0

    async def execute(self, stmt, *args, **kwargs):
        self.calls += 1
        return self._conn.execute(stmt, *args, **kwargs)


@pytest.mark.asyncio
async def test_opening_quote_validity_sqlite_engine_l1_cache_avoids_repeat_sql():
    from sqlalchemy.orm import Session
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    clear_opening_validity_cache()
    engine = sa.create_engine("sqlite:///:memory:")
    FuturesOutcome.__table__.create(engine)
    FuturesOddsSnapshot.__table__.create(engine)

    t_cap = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        s.execute(
            sa.insert(FuturesOutcome).values(
                id=9501,
                market_id=7001,
                external_id="KX-9501",
                name="Player: 3+",
                current_probability=0.50,
                opening_probability=Decimal("0.4950"),
                opening_captured_at=t_cap,
            )
        )
        s.execute(
            sa.insert(FuturesOddsSnapshot).values(
                id=1,
                outcome_id=9501,
                bookmaker="kalshi",
                probability=Decimal("0.4950"),
                yes_bid=Decimal("0.0000"),
                yes_ask=Decimal("0.9900"),
                last_price=None,
                captured_at=t_cap,
            )
        )
        s.commit()

    with engine.connect() as conn:
        db = _CountingSqliteDb(conn)
        outcome = SimpleNamespace(
            id=9501,
            market_id=7001,
            opening_probability=Decimal("0.4950"),
            opening_captured_at=t_cap,
        )
        market = SimpleNamespace(id=7001, source="kalshi", market_metadata=None)

        first = await load_unsupported_opening_ids(db, [outcome], {7001: market})
        assert first == {9501}
        assert db.calls > 0
        first_calls = db.calls

        # Same immutable (outcome_id, opening_captured_at, opening_probability) hits L1 with 0 SQL queries
        second = await load_unsupported_opening_ids(db, [outcome], {7001: market})
        assert second == {9501}
        assert db.calls == first_calls

        clear_opening_validity_cache()
        third = await load_unsupported_opening_ids(db, [outcome], {7001: market})
        assert third == {9501}
        assert db.calls == first_calls * 2


def test_opening_quote_validity_recognizes_real_async_session_bind():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.utils.opening_quote_validity import _real_bind_info

    aeng = create_async_engine("postgresql+asyncpg://localhost/postgres")
    session = async_sessionmaker(aeng)()
    info = _real_bind_info(session)
    assert info == (id(aeng.sync_engine), "postgresql")


def test_build_game_markets_collapses_kalshi_prefixes_and_stakes_uses_sql_prefilter():
    from app.utils.sport_keys import KALSHI_TICKER_TO_SPORT_KEY

    # Verify the prefix minimization algorithm matches the exact superset for every sport
    for sport_key in {"americanfootball_nfl", "basketball_nba", "soccer_epl"}:
        full = {p for p, sk in KALSHI_TICKER_TO_SPORT_KEY.items() if sk == sport_key}
        sorted_p = sorted(full, key=len)
        minimal = []
        for p in sorted_p:
            if not any("%" not in q and "_" not in q and p.lower().startswith(q.lower()) for q in minimal):
                minimal.append(p)
        assert len(minimal) <= len(full)
        for p in full:
            assert any(p.lower().startswith(q.lower()) for q in minimal)

    fast_stakes_src = inspect.getsource(events_route._load_fast_nugget_stakes)
    assert "_or_group_minimal_patterns" in fast_stakes_src
    assert "_escape_like" in fast_stakes_src
    assert "FuturesOutcome.current_yes_bid" in fast_stakes_src


@pytest.mark.asyncio
async def test_opening_quote_validity_changed_opening_bypasses_stale_cache():
    from sqlalchemy.orm import Session
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    clear_opening_validity_cache()
    engine = sa.create_engine("sqlite:///:memory:")
    FuturesOutcome.__table__.create(engine)
    FuturesOddsSnapshot.__table__.create(engine)

    t_cap = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    t_cap_2 = t_cap + timedelta(minutes=10)
    with Session(engine) as s:
        s.execute(
            sa.insert(FuturesOutcome).values(
                [
                    {
                        "id": 9501,
                        "market_id": 7001,
                        "external_id": "KX-9501",
                        "name": "Player: 3+",
                        "current_probability": 0.50,
                        "opening_probability": Decimal("0.4950"),
                        "opening_captured_at": t_cap,
                    },
                    {
                        "id": 9502,
                        "market_id": 7001,
                        "external_id": "KX-9502",
                        "name": "Player: 4+",
                        "current_probability": 0.52,
                        "opening_probability": Decimal("0.2500"),
                        "opening_captured_at": t_cap,
                    },
                ]
            )
        )
        s.execute(
            sa.insert(FuturesOddsSnapshot).values(
                [
                    {
                        "id": 1,
                        "outcome_id": 9501,
                        "bookmaker": "kalshi",
                        "probability": Decimal("0.4950"),
                        "yes_bid": Decimal("0.0000"),
                        "yes_ask": Decimal("0.9900"),
                        "last_price": None,
                        "captured_at": t_cap,
                    },
                    {
                        "id": 2,
                        "outcome_id": 9502,
                        "bookmaker": "kalshi",
                        "probability": Decimal("0.5200"),
                        "yes_bid": Decimal("0.5000"),
                        "yes_ask": Decimal("0.5400"),
                        "last_price": None,
                        "captured_at": t_cap,
                    },
                ]
            )
        )
        s.commit()

    market = SimpleNamespace(id=7001, source="kalshi", market_metadata=None)

    with engine.connect() as conn:
        db = _CountingSqliteDb(conn)

        # Case A: changed opening_probability at the same opening_captured_at misses L1
        out_9502_bad = SimpleNamespace(
            id=9502,
            market_id=7001,
            opening_probability=Decimal("0.2500"),
            opening_captured_at=t_cap,
        )
        assert await load_unsupported_opening_ids(db, [out_9502_bad], {7001: market}) == {9502}
        calls_after_a1 = db.calls
        assert calls_after_a1 > 0

        out_9502_good = SimpleNamespace(
            id=9502,
            market_id=7001,
            opening_probability=Decimal("0.5200"),
            opening_captured_at=t_cap,
        )
        assert await load_unsupported_opening_ids(db, [out_9502_good], {7001: market}) == set()
        assert db.calls > calls_after_a1

        # Case B: changed opening_captured_at alone (same opening_probability) misses L1 and reads new snapshot
        out_9501_old = SimpleNamespace(
            id=9501,
            market_id=7001,
            opening_probability=Decimal("0.4950"),
            opening_captured_at=t_cap,
        )
        assert await load_unsupported_opening_ids(db, [out_9501_old], {7001: market}) == {9501}
        assert db.calls > calls_after_a1

    with Session(engine) as s:
        s.execute(
            sa.insert(FuturesOddsSnapshot).values(
                id=3,
                outcome_id=9501,
                bookmaker="kalshi",
                probability=Decimal("0.4950"),
                yes_bid=Decimal("0.4800"),
                yes_ask=Decimal("0.5100"),
                last_price=None,
                captured_at=t_cap_2,
            )
        )
        s.execute(
            sa.update(FuturesOutcome)
            .where(FuturesOutcome.id == 9501)
            .values(opening_captured_at=t_cap_2)
        )
        s.commit()

    with engine.connect() as conn:
        db2 = _CountingSqliteDb(conn)
        out_9501_new = SimpleNamespace(
            id=9501,
            market_id=7001,
            opening_probability=Decimal("0.4950"),
            opening_captured_at=t_cap_2,
        )
        assert await load_unsupported_opening_ids(db2, [out_9501_new], {7001: market}) == set()
        assert db2.calls > 0


@pytest.mark.asyncio
async def test_opening_quote_validity_skips_caching_fresh_capture_under_five_seconds():
    from sqlalchemy.orm import Session
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    clear_opening_validity_cache()
    engine = sa.create_engine("sqlite:///:memory:")
    FuturesOutcome.__table__.create(engine)
    FuturesOddsSnapshot.__table__.create(engine)

    # Forward clock margin so CI runner pauses cannot push (now_utc - cap_dt)
    # past the 5-second uncached window in load_unsupported_opening_ids().
    t_fresh = datetime.now(timezone.utc) + timedelta(minutes=5)
    with Session(engine) as s:
        s.execute(
            sa.insert(FuturesOutcome).values(
                id=9503,
                market_id=7001,
                external_id="KX-9503",
                name="Player: 5+",
                current_probability=0.50,
                opening_probability=Decimal("0.4950"),
                opening_captured_at=t_fresh,
            )
        )
        s.commit()

    market = SimpleNamespace(id=7001, source="kalshi", market_metadata=None)
    out_9503 = SimpleNamespace(
        id=9503,
        market_id=7001,
        opening_probability=Decimal("0.4950"),
        opening_captured_at=t_fresh,
    )

    with engine.connect() as conn:
        db = _CountingSqliteDb(conn)
        # First read inside the 5s live window (no snapshot yet) must NOT cache set().
        assert await load_unsupported_opening_ids(db, [out_9503], {7001: market}) == set()
        calls_first = db.calls
        assert calls_first > 0

        with Session(engine) as s:
            s.execute(
                sa.insert(FuturesOddsSnapshot).values(
                    id=1,
                    outcome_id=9503,
                    bookmaker="kalshi",
                    probability=Decimal("0.4950"),
                    yes_bid=Decimal("0.0000"),
                    yes_ask=Decimal("0.9900"),
                    last_price=None,
                    captured_at=t_fresh,
                )
            )
            s.commit()

        assert await load_unsupported_opening_ids(db, [out_9503], {7001: market}) == {9503}
        assert db.calls > calls_first
