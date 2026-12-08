"""Both-way guards for Call 217 across all 3–5 row group builders (#15084).

PILLAR: DISCOVER · SHIP: a small group on a card never looks like a grouping mistake.

Verifies for league, team, title, and person across all 9 builders:
- Lopsided (count * 2 > n and count < n) -> repaired with truthful card copy
  naming what the rows share, diversified from fallback, or refused.
- Balanced (2+2, 2+2+1), all-same (count == n), and all-distinct (count == 1)
  stay intact.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.utils.big_movers_today import select_big_movers_today
from app.utils.container_machinery import produce_container_machinery
from app.utils.cross_domain_yardsticks import select_cross_domain_yardsticks
from app.utils.discover_bundles import (
    assemble_awards_theme_bundles,
    assemble_deadline_family_bundles,
    assemble_discover_comparison_bundles,
    assemble_story_theme_bundles,
    assemble_swings_theme_bundles,
)
from app.utils.long_shot_movers import select_long_shot_movers
from app.utils.lopsided_group_guard import find_lopsided_trait, repair_lopsided_group
from app.utils.roundup_containers import RoundupMembers, RoundupRefusal
from app.utils.same_deadline_board import select_same_deadline_board
from app.utils.team_active_streaks import select_team_active_streaks
from app.utils.window_events_closest import select_closest_window_events, sports_day_window
from app.utils.window_events_upsets import select_window_events_upsets

NOW = datetime(2025, 11, 13, 16, 0, 0, tzinfo=timezone.utc)
NOW_ISO = NOW.isoformat().replace("+00:00", "Z")


def _binary_market(
    mid: int,
    name: str,
    prob: float,
    *,
    prior_prob: float | None = None,
    category: str = "entertainment",
    sport: str | None = None,
    resolution_date: str = "2025-12-31T23:59:00+00:00",
    group_id: str | None = None,
) -> dict[str, Any]:
    change = (prob - prior_prob) if prior_prob is not None else 0.0
    out: dict[str, Any] = {
        "id": mid,
        "name": name,
        "status": "open",
        "source": "polymarket",
        "category": category,
        "llm_sport_category": category,
        "sport": sport or category,
        "market_type": "yes_no",
        "group_id": group_id or f"grp:{mid}",
        "volume": 50000.0,
        "volume_24h": 5000.0,
        "prices_updated_at": NOW_ISO,
        "price_observed_at": NOW_ISO,
        "last_trade_at": NOW_ISO,
        "resolution_date": resolution_date,
        "outcomes": [
            {
                "id": mid * 10 + 1,
                "name": "Yes",
                "probability": prob,
                "current_probability": prob,
                "prior_24h_probability": prior_prob if prior_prob is not None else prob,
                "probability_change_24h": change,
                "movement": change,
            },
            {
                "id": mid * 10 + 2,
                "name": "No",
                "probability": round(1.0 - prob, 4),
                "current_probability": round(1.0 - prob, 4),
                "prior_24h_probability": round(1.0 - (prior_prob if prior_prob is not None else prob), 4),
                "probability_change_24h": -change,
                "movement": -change,
            },
        ],
    }
    return out


def _feed_item(
    mid: int,
    name: str,
    prob: float,
    *,
    prior_prob: float | None = None,
    category: str = "tech",
    story_key: str | None = None,
    group_id: str | None = None,
    group_type: str | None = None,
    discover_card: dict[str, Any] | None = None,
    score: float = 80.0,
) -> dict[str, Any]:
    m = _binary_market(
        mid,
        name,
        prob,
        prior_prob=prior_prob,
        category=category,
        group_id=group_id,
    )
    m["top_outcomes"] = m["outcomes"]
    m["probability"] = prob
    item: dict[str, Any] = {
        "type": "futures",
        "score": score,
        "data": m,
    }
    if story_key:
        m["story_key"] = story_key
        item["_quality_story_key"] = story_key
    if group_type:
        m["group_type"] = group_type
    if discover_card:
        m["discover_card"] = discover_card
    return item


def _game(
    eid: int,
    home: str,
    away: str,
    sport: str,
    home_prob: float,
    *,
    commence_time: str = "2025-11-14T01:00:00+00:00",
    pregame_home: float | None = None,
    status: str = "scheduled",
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "id": eid,
        "sport": sport,
        "status": status,
        "home_team": home,
        "away_team": away,
        "home_team_name": home,
        "away_team_name": away,
        "home_team_data": {
            "short_name": home.split()[-1],
            "logo_small": "https://cdn.example/home.png",
        },
        "away_team_data": {
            "short_name": away.split()[-1],
            "logo_small": "https://cdn.example/away.png",
        },
        "current_odds": {
            "home_probability": home_prob,
            "away_probability": round(1.0 - home_prob, 4),
            "captured_at": NOW_ISO,
        },
        "commence_time": commence_time,
        "hero_probability": home_prob,
        "hero_probability_away": round(1.0 - home_prob, 4),
        "hero_probability_source": "blend",
        "hero_probability_observed_at": NOW_ISO,
        "odds_updated_at": NOW_ISO,
        "source_mark": {"state": "single", "source": "fanduel"},
        "away_source_mark": {"state": "single", "source": "fanduel"},
    }
    if pregame_home is not None:
        card["pregame_home_win_probability"] = pregame_home
        card["home_win_probability"] = home_prob
        card["home_score"] = 60
        card["away_score"] = 58
        card["status_detail"] = "Q3 5:00"
    return card


# ── 1. Core rule: Alex's examples + boundary counts (3–5 vs 2+2 vs all-same) ────


def test_core_guard_catches_alex_examples_and_preserves_balanced_and_all_same():
    video_game_lopsided = [
        {"id": 1, "name": "Will GTA VI release in Fall 2026?"},
        {"id": 2, "name": "Will GTA VI win Game of the Year?"},
        {"id": 3, "name": "Will Nintendo Switch 2 sell 20M units in year one?"},
    ]
    hit_title = find_lopsided_trait(video_game_lopsided)
    assert hit_title is not None
    assert hit_title.trait == "title"
    assert hit_title.display_name == "GTA VI"
    assert (hit_title.count, hit_title.total) == (2, 3)

    basketball_lopsided = [
        {"id": 11, "name": "Will Lakers win the Western Conference?", "sport": "basketball_nba"},
        {"id": 12, "name": "Will Lakers make the NBA Playoffs?", "sport": "basketball_nba"},
        {"id": 13, "name": "Will Celtics win the Eastern Conference?", "sport": "basketball_nba"},
    ]
    hit_team = find_lopsided_trait(basketball_lopsided)
    assert hit_team is not None
    assert hit_team.trait == "team"
    assert hit_team.display_name == "Lakers"
    assert (hit_team.count, hit_team.total) == (2, 3)

    # All-same -> stays
    all_gta = [
        {"id": 1, "name": "Will GTA VI release in Fall 2026?"},
        {"id": 2, "name": "Will GTA VI win Game of the Year?"},
        {"id": 3, "name": "Will GTA VI cross $2B opening week?"},
    ]
    assert find_lopsided_trait(all_gta) is None

    # Balanced 2 + 2 -> stays
    balanced_two_by_two = [
        {"id": 1, "name": "Will Lakers win tonight?", "sport": "basketball_nba"},
        {"id": 2, "name": "Will Lakers cover?", "sport": "basketball_nba"},
        {"id": 3, "name": "Will Celtics win tonight?", "sport": "basketball_nba"},
        {"id": 4, "name": "Will Celtics cover?", "sport": "basketball_nba"},
    ]
    assert find_lopsided_trait(balanced_two_by_two) is None

    # Generic shared prefix on non-entity questions must NOT falsely trigger
    distinct_people = [
        {"id": 21, "name": "Will Donald Trump attend APEC?"},
        {"id": 22, "name": "Will Donald Trump sign the tax bill?"},
        {"id": 23, "name": "Will Gavin Newsom run for president?"},
    ]
    hit_person = find_lopsided_trait(distinct_people)
    assert hit_person is not None
    assert hit_person.trait == "person"
    assert hit_person.display_name == "Donald Trump"


# ── 2. window_events_closest (league + team) ────────────────────────────────────


def test_window_events_closest_guards_team_trait_both_ways():
    w_start, w_end = sports_day_window(NOW)
    # Call 228: a game row has two teams, so 3 NBA games with 2 Lakers games stay intact (3 rows).
    same_league_schedule = [
        _game(901, "Los Angeles Lakers", "Phoenix Suns", "basketball_nba", 0.52, commence_time="2025-11-14T00:00:00+00:00"),
        _game(902, "Los Angeles Lakers", "Denver Nuggets", "basketball_nba", 0.54, commence_time="2025-11-14T03:00:00+00:00"),
        _game(903, "Boston Celtics", "New York Knicks", "basketball_nba", 0.56, commence_time="2025-11-14T01:00:00+00:00"),
    ]
    res_same_league = select_closest_window_events(
        same_league_schedule,
        now=NOW,
        window_start=w_start,
        window_end=w_end,
        count=3,
        minimum=3,
        footer_template="The 3 closest of {n} games tonight",
    )
    assert isinstance(res_same_league, RoundupMembers)
    assert len(res_same_league.members) == 3
    assert "Lakers" not in (res_same_league.title or "")

    # Lopsided league (2 NBA + 1 NHL) -> narrows to the 2 NBA games and names NBA.
    lopsided_league = [
        _game(901, "Los Angeles Lakers", "Phoenix Suns", "basketball_nba", 0.52, commence_time="2025-11-14T00:00:00+00:00"),
        _game(902, "Boston Celtics", "Denver Nuggets", "basketball_nba", 0.54, commence_time="2025-11-14T03:00:00+00:00"),
        _game(905, "Seattle Kraken", "Anaheim Ducks", "icehockey_nhl", 0.56, commence_time="2025-11-14T01:00:00+00:00"),
    ]
    res_league = select_closest_window_events(
        lopsided_league,
        now=NOW,
        window_start=w_start,
        window_end=w_end,
        count=3,
        minimum=3,
        footer_template="The 3 closest of {n} games tonight",
    )
    assert isinstance(res_league, RoundupMembers)
    assert [m["id"] for m in res_league.members] == [902, 901]
    assert "NBA" in (res_league.title or "")

    # 2 NBA + 2 NHL (2+2) -> stays intact with all 4.
    balanced = lopsided_league + [
        _game(906, "Winnipeg Jets", "Utah Mammoth", "icehockey_nhl", 0.58, commence_time="2025-11-14T02:00:00+00:00"),
    ]
    res_bal = select_closest_window_events(
        balanced,
        now=NOW,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert isinstance(res_bal, RoundupMembers)
    assert len(res_bal.members) == 4


# ── 3. window_events_upsets (league + team) ─────────────────────────────────────


def test_window_events_upsets_repairs_or_refuses_lopsided_and_keeps_balanced():
    # 3 NBA upsets + 1 NHL upset with 1 more NBA in pool -> narrows/refills NBA & names NBA
    upsets_refill = [
        _game(1001, "Boston Celtics", "Indiana Pacers", "basketball_nba", 0.35, pregame_home=0.72, status="live"),
        _game(1002, "Los Angeles Lakers", "Utah Jazz", "basketball_nba", 0.40, pregame_home=0.68, status="live"),
        _game(1003, "Denver Nuggets", "Sacramento Kings", "basketball_nba", 0.42, pregame_home=0.66, status="live"),
        _game(1004, "Edmonton Oilers", "Anaheim Ducks", "icehockey_nhl", 0.45, pregame_home=0.63, status="live"),
        _game(1005, "Milwaukee Bucks", "Atlanta Hawks", "basketball_nba", 0.46, pregame_home=0.62, status="live"),
    ]
    res = select_window_events_upsets(upsets_refill, min_members=3, max_card_rows=4, min_featured_leagues=1)
    assert isinstance(res, RoundupMembers)
    assert "NBA" in (res.title or "")
    assert 1004 not in [r["event_id"] for r in res.rows]

    # 2+2 balanced (2 NBA + 2 NHL) -> keeps all 4 without narrowing
    balanced = upsets_refill[:2] + [
        upsets_refill[3],
        _game(1006, "Toronto Maple Leafs", "Buffalo Sabres", "icehockey_nhl", 0.47, pregame_home=0.64, status="live"),
    ]
    res_bal = select_window_events_upsets(balanced, min_members=3, max_card_rows=4, min_featured_leagues=2)
    assert isinstance(res_bal, RoundupMembers)
    assert len(res_bal.rows) == 4
    assert res_bal.title == "Four upsets in progress"


# ── 4. big_movers_today (league, team, title, person) ───────────────────────────


def test_big_movers_today_guards_title_and_keeps_distinct():
    # 3 video game markets where 2 are GTA VI + 1 Switch 2 (unrepairable at min=3) -> refuses
    lopsided = [
        _binary_market(2001, "Will GTA VI release before December 2026?", 0.62, prior_prob=0.45, category="entertainment"),
        _binary_market(2002, "Will GTA VI win Game of the Year?", 0.70, prior_prob=0.52, category="entertainment"),
        _binary_market(2003, "Will Nintendo Switch 2 outsell PS5 in 2026?", 0.44, prior_prob=0.25, category="tech"),
    ]
    res_refused = select_big_movers_today(lopsided, now=NOW, min_members=3, max_card_rows=4)
    assert isinstance(res_refused, RoundupRefusal)

    # With a 3rd GTA VI market -> narrows to GTA VI & names GTA VI
    with_third_gta = lopsided + [
        _binary_market(2004, "Will GTA VI earn a 95+ Metacritic score?", 0.55, prior_prob=0.46, category="entertainment"),
    ]
    res_narrowed = select_big_movers_today(with_third_gta, now=NOW, min_members=3, max_card_rows=3)
    assert isinstance(res_narrowed, RoundupMembers)
    assert "GTA VI" in (res_narrowed.title or "")
    assert 2003 not in [r["market_id"] for r in res_narrowed.rows]

    # All-distinct topics -> keeps generic title
    distinct = [
        _binary_market(2011, "Will GTA VI release in 2026?", 0.62, prior_prob=0.45, category="entertainment"),
        _binary_market(2012, "Will Gavin Newsom run for president?", 0.50, prior_prob=0.35, category="politics"),
        _binary_market(2013, "Will Boston Celtics win the NBA Finals?", 0.40, prior_prob=0.28, category="sports"),
    ]
    res_ok = select_big_movers_today(distinct, now=NOW, min_members=3, max_card_rows=3)
    assert isinstance(res_ok, RoundupMembers)
    assert res_ok.title == "Today's biggest moves"


# ── 5. long_shot_movers (league, team, title, person) ───────────────────────────


def test_long_shot_movers_guards_team_trait_both_ways():
    # 3 basketball rows where 2 are Lakers + 1 Celtics, plus a 3rd Lakers row in fallback
    lopsided_with_refill = [
        _binary_market(3001, "Will Lakers win the NBA championship?", 0.22, prior_prob=0.09, category="sports", sport="basketball_nba"),
        _binary_market(3002, "Will Lakers reach the NBA Finals?", 0.25, prior_prob=0.11, category="sports", sport="basketball_nba"),
        _binary_market(3003, "Will Celtics win the NBA championship?", 0.28, prior_prob=0.10, category="sports", sport="basketball_nba"),
        _binary_market(3004, "Will Lakers win the Western Conference?", 0.18, prior_prob=0.10, category="sports", sport="basketball_nba"),
    ]
    res = select_long_shot_movers(lopsided_with_refill, now=NOW, min_members=3, max_card_rows=3)
    assert isinstance(res, RoundupMembers)
    assert "Lakers" in (res.title or "")
    assert [r["market_id"] for r in res.rows] == [3002, 3001, 3004]

    # 2+2 (2 Lakers + 2 Celtics) -> stays intact
    balanced = lopsided_with_refill[:3] + [
        _binary_market(3005, "Will Celtics win the Eastern Conference?", 0.30, prior_prob=0.11, category="sports", sport="basketball_nba"),
    ]
    res_bal = select_long_shot_movers(balanced, now=NOW, min_members=3, max_card_rows=4)
    assert isinstance(res_bal, RoundupMembers)
    assert res_bal.title == "Long shots waking up"
    assert len(res_bal.rows) == 4


# ── 6. same_deadline_board (cross-domain diversify or refuse) ───────────────────


def test_same_deadline_board_guards_lopsided_league_and_preserves_balanced():
    # 4 top-ranked items with non-overlapping subjects across 3 categories, where 3 share
    # sport=basketball_nba -> diversifies with politics fallback so <=2 share NBA.
    items = [
        _binary_market(4001, "Will Lakers lead West by December 31, 2025?", 0.85, category="sports", sport="basketball_nba"),
        _binary_market(4002, "Will Celtics finish top seed by December 31, 2025?", 0.78, category="world", sport="basketball_nba"),
        _binary_market(4003, "Will Denver Nuggets stay undefeated at home by December 31, 2025?", 0.72, category="culture", sport="basketball_nba"),
        _binary_market(4004, "Will GTA VI launch trailer two by December 31, 2025?", 0.65, category="tech"),
        _binary_market(4005, "Will Gavin Newsom veto budget bill by December 31, 2025?", 0.55, category="politics"),
    ]
    res = select_same_deadline_board(items, deadline="2025-12-31", now=NOW, min_members=4, card_rows=4, min_categories=3)
    assert isinstance(res, RoundupMembers)
    ids = [r["market_id"] for r in res.rows]
    assert 4005 in ids
    assert 4003 not in ids

    # Without non-NBA fallback -> refuses
    unrepairable = items[:4]
    res_ref = select_same_deadline_board(unrepairable, deadline="2025-12-31", now=NOW, min_members=4, card_rows=4, min_categories=3)
    assert isinstance(res_ref, RoundupRefusal)


# ── 7. cross_domain_yardsticks (cross-domain diversify or refuse) ───────────────


def test_cross_domain_yardsticks_guards_lopsided_person_and_preserves_distinct():
    # 4 domains all ~50%: 3 mention Elon Musk -> unrepairable (cannot narrow cross-domain card) -> refuses
    lopsided = [
        _binary_market(5001, "Will Elon Musk step down from Tesla by 2027?", 0.50, category="tech"),
        _binary_market(5002, "Will Elon Musk fund a Super Bowl ad?", 0.50, category="entertainment"),
        _binary_market(5003, "Will Elon Musk visit Mars Congress hearing?", 0.50, category="politics"),
        _binary_market(5004, "Will Fed cut rates by December?", 0.50, category="economics"),
    ]
    res_ref = select_cross_domain_yardsticks(lopsided, now=NOW, min_domains=3, max_card_rows=4)
    assert isinstance(res_ref, RoundupRefusal)

    # All-distinct entities across 4 domains -> builds intact
    clean = [
        _binary_market(5011, "Will Nintendo Switch 2 surpass Wii U?", 0.50, category="tech"),
        _binary_market(5012, "Will The Odyssey win Best Picture?", 0.50, category="entertainment"),
        _binary_market(5013, "Will Congress pass the budget bill?", 0.50, category="politics"),
        _binary_market(5014, "Will US CPI fall below 2.5%?", 0.50, category="economics"),
    ]
    res_ok = select_cross_domain_yardsticks(clean, now=NOW, min_domains=3, max_card_rows=4)
    assert isinstance(res_ok, RoundupMembers)
    assert len(res_ok.rows) == 4


# ── 8. team_active_streaks (league) ─────────────────────────────────────────────


def test_team_active_streaks_guards_league_lopsided_and_keeps_balanced():
    now_str = "2025-11-15T22:00:00+00:00"
    # 3 NBA + 1 NHL -> narrows to 3 NBA and names NBA
    payload = {
        "team_streaks": [
            {"sport": "basketball_nba", "team": "San Antonio Spurs", "streak_kind": "W", "streak_length": 11},
            {"sport": "basketball_nba", "team": "Los Angeles Lakers", "streak_kind": "W", "streak_length": 7},
            {"sport": "basketball_nba", "team": "Denver Nuggets", "streak_kind": "W", "streak_length": 6},
            {"sport": "icehockey_nhl", "team": "Edmonton Oilers", "streak_kind": "W", "streak_length": 8},
        ],
        "upcoming_events": [
            _game(6001, "Utah Jazz", "San Antonio Spurs", "basketball_nba", 0.2, commence_time=now_str),
            _game(6002, "Phoenix Suns", "Los Angeles Lakers", "basketball_nba", 0.4, commence_time=now_str),
            _game(6003, "Atlanta Hawks", "Denver Nuggets", "basketball_nba", 0.3, commence_time=now_str),
            _game(6004, "Anaheim Ducks", "Edmonton Oilers", "icehockey_nhl", 0.35, commence_time=now_str),
        ],
    }
    res = select_team_active_streaks(payload, now=datetime(2025, 11, 13, 16, 0, tzinfo=timezone.utc), min_members=3, max_card_rows=4)
    assert isinstance(res, RoundupMembers)
    assert "NBA" in (res.title or "")
    assert len(res.rows) == 3

    # 2 NBA + 2 NHL -> keeps all 4 with cross-sport title
    balanced_payload = {
        "team_streaks": [
            {"sport": "basketball_nba", "team": "San Antonio Spurs", "streak_kind": "W", "streak_length": 11},
            {"sport": "basketball_nba", "team": "Los Angeles Lakers", "streak_kind": "W", "streak_length": 7},
            {"sport": "icehockey_nhl", "team": "Edmonton Oilers", "streak_kind": "W", "streak_length": 8},
            {"sport": "icehockey_nhl", "team": "Boston Bruins", "streak_kind": "W", "streak_length": 6},
        ],
        "upcoming_events": [
            _game(6011, "Utah Jazz", "San Antonio Spurs", "basketball_nba", 0.2, commence_time=now_str),
            _game(6012, "Phoenix Suns", "Los Angeles Lakers", "basketball_nba", 0.4, commence_time=now_str),
            _game(6013, "Anaheim Ducks", "Edmonton Oilers", "icehockey_nhl", 0.35, commence_time=now_str),
            _game(6014, "Buffalo Sabres", "Boston Bruins", "icehockey_nhl", 0.4, commence_time=now_str),
        ],
    }
    res_bal = select_team_active_streaks(balanced_payload, now=datetime(2025, 11, 13, 16, 0, tzinfo=timezone.utc), min_members=3, max_card_rows=4)
    assert isinstance(res_bal, RoundupMembers)
    assert res_bal.title == "Four winning streaks on the line"


# ── 9. container_machinery (events + markets) ───────────────────────────────────


@pytest.mark.asyncio
async def test_container_machinery_guards_market_group_title_both_ways():
    defn = {
        "slug": "machinery-video-games",
        "name": "Video Games",
        "kind": "roundup",
        "category": "entertainment",
        "section_title": "Video Game Releases",
        "footer": "Game markets",
        "membership": "machinery",
        "rule": {
            "producer": "container_machinery",
            "sections": [
                {
                    "key": "games",
                    "title": "Video game markets",
                    "kind": "markets",
                    "min_items": 2,
                    "max_items": 3,
                    "initial_visible": 3,
                    "atom_query": {
                        "categories": ["entertainment", "tech"],
                        "require_live": False,
                        "order_by": "lead_prob_desc",
                    },
                }
            ],
        },
    }
    # 2 GTA VI + 1 Switch 2 -> narrowed to 2 GTA VI with "GTA VI" in section title
    lopsided_snapshot = {
        "events": [],
        "markets": [
            _binary_market(7001, "Will GTA VI release in Fall 2026?", 0.80, category="entertainment"),
            _binary_market(7002, "Will GTA VI win Game of the Year?", 0.70, category="entertainment"),
            _binary_market(7003, "Will Nintendo Switch 2 sell 20M units?", 0.60, category="tech"),
        ],
    }
    res = await produce_container_machinery(lopsided_snapshot, defn, now=NOW)
    assert isinstance(res, RoundupMembers)
    sec_title = res.sections[0]["title"]
    assert "GTA VI" in sec_title
    assert [m["id"] for m in res.members] == [7001, 7002]

    # Balanced 2 GTA VI + 2 Switch 2 (count=4) -> stays intact
    balanced_defn = {
        **defn,
        "rule": {
            **defn["rule"],
            "sections": [{**defn["rule"]["sections"][0], "max_items": 4, "initial_visible": 4}],
        },
    }
    balanced_snapshot = {
        "events": [],
        "markets": lopsided_snapshot["markets"] + [
            _binary_market(7004, "Will Nintendo Switch 2 include OLED?", 0.50, category="tech"),
        ],
    }
    res_bal = await produce_container_machinery(balanced_snapshot, balanced_defn, now=NOW)
    assert isinstance(res_bal, RoundupMembers)
    assert len(res_bal.members) == 4


# ── 10. discover_bundles (story, swings, comparison, awards, deadline_family) ───


def test_discover_bundles_all_five_assemblers_enforce_call_217(monkeypatch: pytest.MonkeyPatch):
    # (a) assemble_story_theme_bundles: 3 election rows (2 Donald Trump + 1 Gavin Newsom)
    story_items = [
        _feed_item(8001, "Will Donald Trump win the 2028 presidential election?", 0.80, category="politics", story_key="story:us_2028_election"),
        _feed_item(8002, "Will Donald Trump become the 2028 Republican presidential nominee?", 0.70, category="politics", story_key="story:us_2028_election"),
        _feed_item(8003, "Will Gavin Newsom win the 2028 Democratic presidential nomination?", 0.60, category="politics", story_key="story:us_2028_election"),
    ]
    out_story = assemble_story_theme_bundles(story_items, min_items=2, max_items_per_bundle=3)
    bundles_story = [x for x in out_story if x.get("type") == "bundle"]
    assert len(bundles_story) == 1
    assert "Donald Trump" in bundles_story[0]["headline"]
    assert bundles_story[0]["data"]["member_ids"] == [8001, 8002]

    # If min_items=3 and no 3rd GTA VI exists -> refuses bundle completely (leaves unfolded)
    out_story_refused = assemble_story_theme_bundles(story_items, min_items=3, max_items_per_bundle=3)
    assert all(x.get("type") != "bundle" for x in out_story_refused)

    # (b) assemble_swings_theme_bundles: 3 basketball movers (2 Lakers + 1 Celtics)
    swings_items = [
        _feed_item(8101, "Will Lakers win the West?", 0.65, prior_prob=0.45, category="sports", score=95.0),
        _feed_item(8102, "Will Lakers make playoffs?", 0.70, prior_prob=0.52, category="sports", score=90.0),
        _feed_item(8103, "Will Celtics win the East?", 0.60, prior_prob=0.44, category="sports", score=85.0),
    ]
    out_swings = assemble_swings_theme_bundles(swings_items, min_items=3, max_items_per_bundle=3)
    assert all(x.get("type") != "bundle" for x in out_swings)

    # (c) assemble_discover_comparison_bundles: 3 Rotten Tomatoes rows (2 Dune: Part Three? or 2 Toy Story 5)
    comp_items = [
        _feed_item(
            8201,
            'Will "Toy Story 5" Rotten Tomatoes score top 90%?',
            0.50,
            category="entertainment",
            discover_card={
                "suggested_format": "threshold_heatmap",
                "comparison_theme": "rotten_tomatoes_scores",
                "threshold_points": [{"threshold": 90, "probability": 0.5}],
            },
        ),
        _feed_item(
            8202,
            'Will "Toy Story 5" Rotten Tomatoes audience score exceed 85%?',
            0.60,
            category="entertainment",
            discover_card={
                "suggested_format": "threshold_heatmap",
                "comparison_theme": "rotten_tomatoes_scores",
                "threshold_points": [{"threshold": 85, "probability": 0.6}],
            },
        ),
        _feed_item(
            8203,
            'Will "Avengers: Doomsday" Rotten Tomatoes score top 80%?',
            0.70,
            category="entertainment",
            discover_card={
                "suggested_format": "threshold_heatmap",
                "comparison_theme": "rotten_tomatoes_scores",
                "threshold_points": [{"threshold": 80, "probability": 0.7}],
            },
        ),
    ]
    out_comp = assemble_discover_comparison_bundles(comp_items, min_items=3, max_items_per_bundle=3)
    assert all(x.get("type") != "bundle" for x in out_comp)

    # (d) assemble_awards_theme_bundles: 3 award rows (2 Donald Trump + 1 Gavin Newsom) at min_items=3 -> refused
    awards_items = [
        _feed_item(8301, "Person of the Year: Donald Trump win?", 0.5, category="entertainment", group_id="aw:1"),
        _feed_item(8302, "Person of the Year: Donald Trump speech?", 0.6, category="entertainment", group_id="aw:1"),
        _feed_item(8303, "Person of the Year: Gavin Newsom win?", 0.3, category="entertainment", group_id="aw:1"),
    ]
    # `_grouped_members` holds all 3 on the survivor item
    awards_items[0]["data"]["_grouped_members"] = [dict(x["data"]) for x in awards_items]
    out_awards = assemble_awards_theme_bundles([awards_items[0]], min_items=3)
    assert all(x.get("type") != "bundle" for x in out_awards)

    # (e) assemble_deadline_family_bundles: uniform GTA VI dates keep bundle; lopsided 2+1 refuses
    import app.utils.discover_bundles as db_mod

    def _make_dl_item(mid: int, name: str, dt_str: str, prob: float) -> dict[str, Any]:
        it = _feed_item(
            mid,
            name,
            prob,
            category="tech",
            group_id="kalshi:gta6",
            group_type="kalshi_event",
        )
        it["data"]["source"] = "kalshi"
        it["data"]["deadline_member"] = {
            "market_id": mid,
            "outcome_id": mid * 10 + 1,
            "name": name,
            "source": "kalshi",
            "group_id": "kalshi:gta6",
            "deadline_at": dt_str,
            "probability": prob,
            "verified_family_count": 3,
            "provider_market_count": 3,
        }
        return it

    dl_uniform = [
        _make_dl_item(8401, "Will GTA VI release by June 30, 2025?", "2025-06-30T00:00:00Z", 0.30),
        _make_dl_item(8402, "Will GTA VI release by September 30, 2025?", "2025-09-30T00:00:00Z", 0.50),
        _make_dl_item(8403, "Will GTA VI release by December 31, 2025?", "2025-12-31T00:00:00Z", 0.80),
    ]
    monkeypatch.setattr(
        db_mod,
        "verify_and_select_deadline_family",
        lambda contracts, now=None: (
            {
                "story_key": "deadline_family:kalshi:gta6",
                "group_id": "kalshi:gta6",
                "title": "GTA VI release deadlines",
                "shared_question": "When will GTA VI release?",
                "representative_market_id": contracts[0]["market_id"],
                "representative_outcome_id": contracts[0]["outcome_id"],
                "selection_reason": "highest_move",
                "verified_family_count": len(contracts),
                "provider_market_count": len(contracts),
                "members": list(contracts),
            },
            None,
        ),
    )
    out_dl_ok = assemble_deadline_family_bundles(dl_uniform, now=NOW)
    assert any(x.get("type") == "bundle" for x in out_dl_ok)

    dl_lopsided = [
        _make_dl_item(8411, "Will GTA VI release by June 30, 2025?", "2025-06-30T00:00:00Z", 0.30),
        _make_dl_item(8412, "Will GTA VI ship DLC by September 30, 2025?", "2025-09-30T00:00:00Z", 0.50),
        _make_dl_item(8413, "Will Switch 2 release by December 31, 2025?", "2025-12-31T00:00:00Z", 0.80),
    ]
    out_dl_bad = assemble_deadline_family_bundles(dl_lopsided, min_items=3, now=NOW)
    assert all(x.get("type") != "bundle" for x in out_dl_bad)


@pytest.mark.asyncio
async def test_container_machinery_field_races_leading_same_film_not_flagged_lopsided():
    # Box-office showdown mixes head-to-head and multi-movie field races where leading outcome
    # (`subject`) may repeat without the market questions being about that one film.
    defn = {
        "slug": "machinery-2026-box-office-showdown",
        "name": "Box Office Showdown",
        "kind": "roundup",
        "category": "entertainment",
        "section_title": "Box Office Contenders",
        "footer": "",
        "membership": "machinery",
        "rule": {
            "producer": "container_machinery",
            "sections": [
                {
                    "key": "box_office",
                    "title": "Box Office Contenders",
                    "kind": "markets",
                    "min_items": 3,
                    "max_items": 3,
                    "initial_visible": 3,
                    "atom_query": {
                        "categories": ["entertainment"],
                        "require_live": False,
                        "order_by": "lead_prob_desc",
                    },
                }
            ],
        },
    }
    m1 = _binary_market(9101, "Will Dune 3 or Avengers: Doomsday gross more?", 0.98)
    m1["outcomes"][0]["name"] = "Avengers: Doomsday"
    m2 = _binary_market(9102, "Highest grossing movie of the year?", 0.91)
    m2["outcomes"][0]["name"] = "Spider-Man: Brand New Day"
    m3 = _binary_market(9103, "Which movie has biggest opening weekend?", 0.90)
    m3["outcomes"][0]["name"] = "Avengers: Doomsday"
    res = await produce_container_machinery({"events": [], "markets": [m1, m2, m3]}, defn, now=NOW)
    assert isinstance(res, RoundupMembers)
    assert [m["id"] for m in res.members] == [9101, 9102, 9103]


def test_call_217_does_not_misclassify_leading_outcome_or_shorthand_person():
    from app.utils.lopsided_group_guard import find_lopsided_trait

    # 1. max_outcomes=1 box-office rows append ": <leader>" to display `title`, while `raw_title`
    # holds the true question -> judge by `raw_title`/`card.name`, not the repeated winner.
    box_office_rows = [
        {
            "market_id": 114149,
            "title": "Bigger opening weekend than Dune 3: Avengers: Doomsday",
            "raw_title": "Will Dune 3 or Avengers: Doomsday gross more on opening weekend?",
            "card": {"name": "Will Dune 3 or Avengers: Doomsday gross more on opening weekend?"},
        },
        {
            "market_id": 113355,
            "title": "Top-grossing movie of 2026: Spider-Man: Brand New Day",
            "raw_title": "Highest grossing movie in 2026?",
            "card": {"name": "Highest grossing movie in 2026?"},
        },
        {
            "market_id": 113356,
            "title": "Biggest 2026 opening weekend: Avengers: Doomsday",
            "raw_title": "Which movie has biggest opening weekend in 2026?",
            "card": {"name": "Which movie has biggest opening weekend in 2026?"},
        },
    ]
    assert find_lopsided_trait(box_office_rows) is None

    # 2. Multi-outcome golf tournaments carry the favorite's headshot in `art.canonical_name`,
    # which is NOT the market's subject.
    golf_rows = [
        {
            "market_id": 61056094,
            "raw_title": "2027 The Masters Champion",
            "title": "2027 The Masters Champion",
            "art": {"kind": "headshot", "canonical_name": "Scottie Scheffler"},
        },
        {
            "market_id": 176,
            "raw_title": "Will Scottie Scheffler win the grand slam before 2028?",
            "title": "Will Scottie Scheffler win the grand slam before 2028?",
        },
        {
            "market_id": 11224673,
            "raw_title": "Will LIV Golf announce shutdown in 2026?",
            "title": "Will LIV Golf announce shutdown in 2026?",
        },
    ]
    assert find_lopsided_trait(golf_rows) is None

    # 3. Shorthand "Elon" in "Will Elon purchase Ryanair?" resolves to the same Elon Musk person key
    # as "Will Elon Musk visit Mars in his lifetime?", making a 3-row Elon card 3/3 uniform.
    elon_rows = [
        {"market_id": 108218, "raw_title": "Will Elon Musk visit Mars in his lifetime?"},
        {"market_id": 109412, "raw_title": "Will Elon purchase Ryanair?"},
        {"market_id": 109633, "raw_title": "Next Superman film: Will Elon Musk be cast?"},
    ]
    assert find_lopsided_trait(elon_rows) is None


@pytest.mark.asyncio
async def test_container_machinery_events_schedule_keeps_three_games_when_team_repeats_call_228():
    defn = {
        "slug": "machinery-college-basketball-slate",
        "name": "College Basketball Slate",
        "kind": "roundup",
        "category": "basketball",
        "section_title": "Upcoming Matchups",
        "footer": "",
        "membership": "machinery",
        "rule": {
            "producer": "container_machinery",
            "sections": [
                {
                    "key": "upcoming_matchups",
                    "title": "Upcoming Matchups",
                    "kind": "events",
                    "min_items": 3,
                    "max_items": 8,
                    "initial_visible": 3,
                    "atom_query": {
                        "kind": "events",
                        "sport_key": "basketball_ncaab",
                        "order_by": "kickoff_asc",
                        "min_items": 3,
                        "max_items": 8,
                    },
                }
            ],
        },
    }
    events = [
        _game(9201, "Houston Cougars", "Duke Blue Devils", "basketball_ncaab", 0.54, commence_time="2025-11-14T00:00:00+00:00"),
        _game(9202, "Kansas Jayhawks", "Florida Gators", "basketball_ncaab", 0.63, commence_time="2025-11-14T06:00:00+00:00"),
        _game(9203, "Duke Blue Devils", "Florida Gators", "basketball_ncaab", 0.71, commence_time="2025-11-14T16:00:00+00:00"),
    ]
    res = await produce_container_machinery({"events": events, "markets": []}, defn, now=NOW)
    assert isinstance(res, RoundupMembers)
    assert [m["id"] for m in res.members] == [9201, 9202, 9203]
    assert res.sections[0]["title"] == "Upcoming Matchups"
