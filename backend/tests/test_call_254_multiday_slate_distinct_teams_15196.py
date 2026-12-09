"""Guards for Call 254 (#15196): multi-day game slates show distinct teams in their first three rows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.container_machinery import (
    build_container_machinery_producer,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.machinery_auto_promote import evaluate_machinery_promotion_gate
from app.utils.roundup_containers import RoundupRefusal, compose_roundup_feed_item

NOW = datetime(2026, 11, 22, 18, 0, tzinfo=timezone.utc)


def _event(
    eid: int,
    sport_key: str,
    away: str,
    home: str,
    hp: float,
    *,
    hours_ahead: int,
) -> dict:
    ap = round(1.0 - hp, 4)
    h_pct = int(round(hp * 100))
    a_pct = 100 - h_pct
    return {
        "id": eid,
        "sport": sport_key,
        "sport_name": sport_key.upper(),
        "home_team": home,
        "away_team": away,
        "commence_time": (NOW + timedelta(hours=hours_ahead)).isoformat(),
        "status": "scheduled",
        "home_score": None,
        "away_score": None,
        "hero_probability": hp,
        "hero_probability_away": ap,
        "hero_source": "betting",
        "has_sportsbook": True,
        "last_updated": (NOW - timedelta(minutes=15)).isoformat(),
        "current_odds": {
            "home_probability": hp,
            "away_probability": ap,
            "away_rendered_percent": a_pct,
            "home_rendered_percent": h_pct,
        },
        "member_page_numbers": {
            "away_pct": a_pct,
            "home_pct": h_pct,
        },
    }


def _nhl_schedule_tail() -> list[dict]:
    return [
        _event(201, "icehockey_nhl", "Seattle Kraken", "Vancouver Canucks", 0.72, hours_ahead=50),
        _event(202, "icehockey_nhl", "Calgary Flames", "Edmonton Oilers", 0.28, hours_ahead=74),
        _event(203, "icehockey_nhl", "Ottawa Senators", "Montreal Canadiens", 0.74, hours_ahead=98),
    ]


@pytest.mark.asyncio
async def test_call_254_multiday_nhl_slate_shows_distinct_teams_in_first_three_and_passes_gate() -> None:
    definition = load_machinery_definition("data/groupings/candidates/machinery-nhl-this-week.json")
    producer = build_container_machinery_producer(definition)

    # Bruins appear in the two closest games (0.50 and 0.51), while Oilers/Stars and
    # Avalanche/Jets sit right behind them (0.52 and 0.53) across the 7-day window.
    events = [
        _event(101, "icehockey_nhl", "Boston Bruins", "Toronto Maple Leafs", 0.50, hours_ahead=6),
        _event(102, "icehockey_nhl", "Florida Panthers", "Boston Bruins", 0.51, hours_ahead=54),
        _event(103, "icehockey_nhl", "Dallas Stars", "Vegas Golden Knights", 0.52, hours_ahead=30),
        _event(104, "icehockey_nhl", "Winnipeg Jets", "Colorado Avalanche", 0.53, hours_ahead=78),
        *_nhl_schedule_tail(),
    ]
    db = {"events": events, "markets": [], "paired_sets": {}, "market_histories": {}}

    res = await produce_container_machinery(db, definition, now=NOW)
    assert not isinstance(res, RoundupRefusal), res

    closest_sec = res.sections[0]
    assert closest_sec["class"] == "closest_games"
    assert [m["id"] for m in closest_sec["members"]] == [101, 103, 104, 102]
    assert [r["event_id"] for r in res.machinery_card["rows"]] == [101, 103, 104]

    feed_item = compose_roundup_feed_item(producer, res)
    decision = evaluate_machinery_promotion_gate(feed_item, now=NOW)
    assert decision.public is True, f"expected Check 2 to pass naturally: {decision}"


@pytest.mark.asyncio
async def test_call_254_multiday_slate_with_too_few_other_games_still_shows_three_rows() -> None:
    definition = load_machinery_definition("data/groupings/candidates/machinery-nhl-this-week.json")

    # Only 3 coin-flip games exist all week and Boston Bruins play in two of them.
    events = [
        _event(101, "icehockey_nhl", "Boston Bruins", "Toronto Maple Leafs", 0.50, hours_ahead=6),
        _event(102, "icehockey_nhl", "Florida Panthers", "Boston Bruins", 0.51, hours_ahead=54),
        _event(103, "icehockey_nhl", "Dallas Stars", "Vegas Golden Knights", 0.52, hours_ahead=30),
        *_nhl_schedule_tail(),
    ]
    db = {"events": events, "markets": [], "paired_sets": {}, "market_histories": {}}

    res = await produce_container_machinery(db, definition, now=NOW)
    assert not isinstance(res, RoundupRefusal), res

    closest_sec = res.sections[0]
    assert [m["id"] for m in closest_sec["members"]] == [101, 103, 102]
    assert [r["event_id"] for r in res.machinery_card["rows"]] == [101, 103, 102]


@pytest.mark.asyncio
async def test_call_254_single_day_slate_keeps_original_closeness_order() -> None:
    definition = {
        "slug": "machinery-nhl-single-day-test",
        "stage": "preview",
        "look": "bars",
        "membership": "computed-produced",
        "kind": "roundup",
        "kicker": "SPORTS · NHL",
        "name": "NHL Single Day Test",
        "category": "hockey",
        "section_title": "Closest NHL Matchups",
        "rule": {
            "producer": "container_machinery",
            "refusal": "all-or-nothing",
            "materialize": "read-time",
            "card_rows": 3,
            "card_section_key": "closest_games",
            "sections": [
                {
                    "key": "closest_games",
                    "title": "Coin-Flip Matchups",
                    "item_noun": "games",
                    "atom_query": {
                        "kind": "events",
                        "sport_key": "icehockey_nhl",
                        "window_days_ahead": 1,
                        "probability_band": [0.34, 0.66],
                        "order_by": "closeness_to_50",
                        "min_items": 2,
                        "max_items": 4,
                        "initial_visible_limit": 3,
                    },
                }
            ],
        },
    }
    events = [
        _event(301, "icehockey_nhl", "Boston Bruins", "Toronto Maple Leafs", 0.50, hours_ahead=1),
        _event(302, "icehockey_nhl", "Florida Panthers", "Boston Bruins", 0.51, hours_ahead=2),
        _event(303, "icehockey_nhl", "Dallas Stars", "Vegas Golden Knights", 0.52, hours_ahead=3),
        _event(304, "icehockey_nhl", "Winnipeg Jets", "Colorado Avalanche", 0.53, hours_ahead=4),
    ]
    db = {"events": events, "markets": [], "paired_sets": {}, "market_histories": {}}

    res = await produce_container_machinery(db, definition, now=NOW)
    assert not isinstance(res, RoundupRefusal), res
    assert [m["id"] for m in res.sections[0]["members"]] == [301, 302, 303, 304]
    assert [r["event_id"] for r in res.machinery_card["rows"]] == [301, 302, 303]


@pytest.mark.asyncio
async def test_call_254_kickoff_asc_multiday_slate_shows_distinct_teams_in_first_three() -> None:
    definition = load_machinery_definition(
        "data/groupings/candidates/machinery-college-basketball-slate.json"
    )
    events = [
        _event(401, "basketball_ncaab", "Duke Blue Devils", "North Carolina Tar Heels", 0.58, hours_ahead=6),
        _event(402, "basketball_ncaab", "Virginia Cavaliers", "Duke Blue Devils", 0.42, hours_ahead=30),
        _event(403, "basketball_ncaab", "Kansas Jayhawks", "Houston Cougars", 0.55, hours_ahead=54),
        _event(404, "basketball_ncaab", "UConn Huskies", "Villanova Wildcats", 0.61, hours_ahead=78),
    ]
    db = {"events": events, "markets": [], "paired_sets": {}, "market_histories": {}}

    res = await produce_container_machinery(db, definition, now=NOW)
    assert not isinstance(res, RoundupRefusal), res
    assert [m["id"] for m in res.sections[0]["members"]] == [401, 403, 404, 402]
    assert [r["event_id"] for r in res.machinery_card["rows"]] == [401, 403, 404]
