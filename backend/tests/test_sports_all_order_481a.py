"""Regression tests for Ruling 481: A — live games ordered by size first, closeness second."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.sports_all_order import order_sports_all_feed, size_band_from_score

NOW = datetime(2026, 11, 29, 23, 41, 0, tzinfo=timezone.utc)


def _live_card(
    event_id: int,
    *,
    sport: str,
    home_team: str,
    away_team: str,
    fav_prob: float | None,
    score: float,
    status: str = "live",
    commence_offset: timedelta = timedelta(hours=-1),
) -> dict:
    data: dict = {
        "id": event_id,
        "sport": sport,
        "status": status,
        "home_team": home_team,
        "away_team": away_team,
        "commence_time": (NOW + commence_offset).isoformat(),
    }
    if fav_prob is not None:
        data["current_odds"] = {
            "home_probability": fav_prob,
            "away_probability": round(1.0 - fav_prob, 4),
        }
    return {
        "type": "event",
        "score": score,
        "_rank_score": score,
        "data": data,
    }


def test_sunday_slate_no_small_college_above_live_nfl_or_nba():
    """Matches Nov 29 23:41Z production failure where NCAAB/WNCAAB sat above live NBA/NFL."""
    items = [
        _live_card(15355707, sport="basketball_nba", home_team="New York Knicks", away_team="Atlanta Hawks", fav_prob=0.73, score=98.0),
        _live_card(15355718, sport="basketball_nba", home_team="Toronto Raptors", away_team="Denver Nuggets", fav_prob=0.50, score=98.0),
        _live_card(15355582, sport="basketball_ncaab", home_team="Fresno St Bulldogs", away_team="South Dakota St Jackrabbits", fav_prob=0.51, score=80.0),
        _live_card(15349218, sport="basketball_wncaab", home_team="Arkansas State Red Wolves", away_team="Central Arkansas Bears", fav_prob=0.53, score=77.0),
        _live_card(15355767, sport="basketball_nba", home_team="Portland Trail Blazers", away_team="New Orleans Pelicans", fav_prob=0.82, score=69.0),
        _live_card(15176005, sport="americanfootball_nfl", home_team="Arizona Cardinals", away_team="Washington Commanders", fav_prob=0.86, score=63.0),
        _live_card(15355476, sport="icehockey_nhl", home_team="Boston Bruins", away_team="Vancouver Canucks", fav_prob=0.66, score=62.0),
        _live_card(15356017, sport="basketball_wncaab", home_team="Tennessee Volunteers", away_team="Houston Cougars", fav_prob=0.90, score=30.0),
        _live_card(14780584, sport="americanfootball_nfl", home_team="Los Angeles Chargers", away_team="New England Patriots", fav_prob=0.99, score=74.0),
    ]

    ordered = order_sports_all_feed(items, now=NOW)
    ids = [card["data"]["id"] for card in ordered]

    # Top pro (NBA/NFL, in-doubt) sorted strictly by closeness: 50% -> 73% -> 82% -> 86%.
    assert ids[:4] == [15355718, 15355707, 15355767, 15176005]
    # Next: NHL (high pro), then Power-4 WNCAAB (Tennessee/Houston), then small-college NCAAB/WNCAAB.
    assert ids[4:8] == [15355476, 15356017, 15355582, 15349218]
    # Decided >=95% live NFL (Patriots @ Chargers) remains in the decided band (256: B).
    assert ids[8] == 14780584


def test_within_same_size_band_closest_live_game_leads_regardless_of_rank_score():
    items = [
        _live_card(1, sport="basketball_nba", home_team="Heat", away_team="Bucks", fav_prob=0.80, score=99.0),
        _live_card(2, sport="americanfootball_nfl", home_team="Chiefs", away_team="Bills", fav_prob=0.62, score=55.0),
        _live_card(3, sport="basketball_nba", home_team="Celtics", away_team="Lakers", fav_prob=0.51, score=45.0),
    ]
    ordered = order_sports_all_feed(items, now=NOW)
    assert [card["data"]["id"] for card in ordered] == [3, 2, 1]


def test_256b_bands_stay_intact_around_live_size_sort():
    items = [
        _live_card(1, sport="basketball_nba", home_team="Team A", away_team="Team B", fav_prob=0.96, score=90.0),
        _live_card(2, sport="basketball_ncaab", home_team="Small 1", away_team="Small 2", fav_prob=0.55, score=40.0),
        _live_card(3, sport="basketball_nba", home_team="Team C", away_team="Team D", fav_prob=0.55, score=60.0, status="scheduled", commence_offset=timedelta(hours=2)),
        _live_card(4, sport="americanfootball_nfl", home_team="Team E", away_team="Team F", fav_prob=1.0, score=85.0, status="completed", commence_offset=timedelta(hours=-3)),
    ]
    ordered = order_sports_all_feed(items, now=NOW)
    # In-doubt live (2) -> decided >=95% live (1) -> imminent <=6h (3) -> recent final (4)
    assert [card["data"]["id"] for card in ordered] == [2, 1, 3, 4]


def test_caller_game_size_scores_override_fallback_bands():
    items = [
        _live_card(101, sport="basketball_ncaab", home_team="Kansas", away_team="Duke", fav_prob=0.52, score=50.0),
        _live_card(102, sport="basketball_nba", home_team="Team X", away_team="Team Y", fav_prob=0.52, score=90.0),
    ]
    assert size_band_from_score(88.0) == 5
    assert size_band_from_score(74.0) == 4
    ordered = order_sports_all_feed(items, now=NOW, game_size_scores={101: 88.0, 102: 74.0})
    assert [card["data"]["id"] for card in ordered] == [101, 102]


def test_unified_scale_mixes_supplied_scores_and_fallback_and_promotes_uconn_gonzaga():
    """Fable #14006 forward note: supplied 0..100 scores and fallback share one 1..5 band scale."""
    uconn_card = _live_card(
        201,
        sport="basketball_ncaab",
        home_team="UConn Huskies",
        away_team="Rider Broncs",
        fav_prob=0.80,
        score=40.0,
    )
    uconn_card["data"]["pregame_bookmaker_count"] = 18
    uconn_card["data"]["has_espn"] = True

    small_college_card = _live_card(
        202,
        sport="basketball_ncaab",
        home_team="Texas State Bobcats",
        away_team="Nicholls St Colonels",
        fav_prob=0.51,
        score=90.0,
    )
    small_college_card["data"]["pregame_bookmaker_count"] = 18
    small_college_card["data"]["has_kalshi"] = True
    small_college_card["data"]["has_polymarket"] = True

    # Supplied score 68.0 (Band 4 NHL) vs fallback NFL (baseline 90.0 -> Band 5) + fallback UConn (Band 3) + fallback small college (Band 2).
    nfl_card = _live_card(
        203,
        sport="americanfootball_nfl",
        home_team="Arizona Cardinals",
        away_team="Washington Commanders",
        fav_prob=0.86,
        score=50.0,
    )
    nhl_card = _live_card(
        204,
        sport="icehockey_nhl",
        home_team="Boston Bruins",
        away_team="Vancouver Canucks",
        fav_prob=0.55,
        score=60.0,
    )

    ordered = order_sports_all_feed(
        [small_college_card, nhl_card, uconn_card, nfl_card],
        now=NOW,
        game_size_scores={204: 68.0},
    )
    # Unified bands: NFL (fallback 90 -> 5) -> NHL (supplied 68 -> 4) -> UConn (signals -> 3) -> small college (signals -> 2).
    assert [card["data"]["id"] for card in ordered] == [203, 204, 201, 202]


def test_small_college_state_regional_names_stay_below_nfl_nba_and_power4():
    """Sunday Nov 29 regression: regional/state teams matching Power-4 substrings must not promote."""
    items = [
        _live_card(1, sport="basketball_wncaab", home_team="Arkansas State Red Wolves", away_team="Central Arkansas Bears", fav_prob=0.51, score=90.0),
        _live_card(2, sport="basketball_ncaab", home_team="North Texas Mean Green", away_team="Drake Bulldogs", fav_prob=0.51, score=90.0),
        _live_card(3, sport="basketball_ncaab", home_team="New Orleans Privateers", away_team="Florida Gulf Coast Eagles", fav_prob=0.51, score=90.0),
        _live_card(4, sport="basketball_ncaab", home_team="Texas State Bobcats", away_team="Nicholls St Colonels", fav_prob=0.51, score=90.0),
        _live_card(5, sport="basketball_wncaab", home_team="Tennessee Volunteers", away_team="Houston Cougars", fav_prob=0.80, score=30.0),
        _live_card(6, sport="americanfootball_nfl", home_team="Arizona Cardinals", away_team="Washington Commanders", fav_prob=0.86, score=60.0),
    ]
    ordered = order_sports_all_feed(items, now=NOW)
    assert [card["data"]["id"] for card in ordered] == [6, 5, 1, 2, 3, 4]


def test_production_st_abbreviation_and_hyphenated_school_spellings():
    """Rows 9-14 from production Sunday slate: 'St'/'St.' and '-' spellings keep exact size band."""
    items = [
        _live_card(1, sport="basketball_ncaab", home_team="Arkansas St Red Wolves", away_team="Rice Owls", fav_prob=0.87, score=90.0),
        _live_card(2, sport="basketball_ncaab", home_team="Oregon St Beavers", away_team="Milwaukee Panthers", fav_prob=0.73, score=90.0),
        _live_card(3, sport="basketball_ncaab", home_team="Texas St Bobcats", away_team="Tennessee St Tigers", fav_prob=0.60, score=90.0),
        _live_card(4, sport="basketball_ncaab", home_team="Illinois St Redbirds", away_team="Longwood Lancers", fav_prob=0.58, score=90.0),
        _live_card(5, sport="basketball_ncaab", home_team="Longwood Lancers", away_team="Maryland-Eastern Shore Hawks", fav_prob=0.93, score=90.0),
        _live_card(6, sport="basketball_ncaab", home_team="Fordham Rams", away_team="Hofstra Pride", fav_prob=0.50, score=30.0),
        _live_card(7, sport="basketball_ncaab", home_team="Ohio St Buckeyes", away_team="Mississippi St Bulldogs", fav_prob=0.68, score=30.0),
    ]
    ordered = order_sports_all_feed(items, now=NOW)
    ids = [card["data"]["id"] for card in ordered]
    # Power-4 St.-abbreviated matchup leads, then closeness among small-college (Hofstra @ Fordham 50% first).
    assert ids[0] == 7
    assert ids[1] == 6
    assert ids[2:] == [4, 3, 2, 1, 5]


def test_fallback_order_keeps_big_leagues_on_top_across_every_band():
    """Done When #2 (#14094): when live lookup falls back ({} / None), big leagues stay on top.

    Verifies that even when lower-band games carry coin-flip closeness (50%) and
    inflated rank scores (99.0), fallback ``league_baseline_size_score`` strictly
    keeps Band 5 (NFL/NBA) > Band 4 (NHL/MLB/EPL/UFC) > Band 3 (Power-4/mid-intl)
    > Band 2 (small college) > Band 1 (minor international), closeness-first inside
    each band.
    """
    items = [
        _live_card(1, sport="soccer_efl_champ", home_team="Leeds", away_team="Sunderland", fav_prob=0.50, score=99.0),
        _live_card(2, sport="basketball_ncaab", home_team="Fordham Rams", away_team="Hofstra Pride", fav_prob=0.50, score=99.0),
        _live_card(3, sport="basketball_wncaab", home_team="Arkansas State Red Wolves", away_team="Troy Trojans", fav_prob=0.52, score=98.0),
        _live_card(4, sport="basketball_ncaab", home_team="Duke Blue Devils", away_team="North Carolina Tar Heels", fav_prob=0.72, score=70.0),
        _live_card(5, sport="icehockey_nhl", home_team="Boston Bruins", away_team="Toronto Maple Leafs", fav_prob=0.68, score=65.0),
        _live_card(6, sport="soccer_epl", home_team="Arsenal", away_team="Chelsea", fav_prob=0.55, score=64.0),
        _live_card(7, sport="mma_ufc", home_team="Fighter A", away_team="Fighter B", fav_prob=0.61, score=63.0),
        _live_card(8, sport="americanfootball_nfl", home_team="Kansas City Chiefs", away_team="Buffalo Bills", fav_prob=0.78, score=40.0),
        _live_card(9, sport="basketball_nba", home_team="Boston Celtics", away_team="Los Angeles Lakers", fav_prob=0.84, score=35.0),
    ]

    for fallback_scores in (None, {}):
        ordered = order_sports_all_feed(
            items,
            now=NOW,
            game_size_scores=fallback_scores,
        )
        assert [c["data"]["id"] for c in ordered] == [
            8,  # Band 5: NFL 78% (closer than NBA 84%)
            9,  # Band 5: NBA 84%
            6,  # Band 4: EPL 55%
            7,  # Band 4: UFC 61%
            5,  # Band 4: NHL 68%
            4,  # Band 3: Power-4 NCAAB 72%
            2,  # Band 2: Small college NCAAB 50%
            3,  # Band 2: Small college WNCAAB 52%
            1,  # Band 1: Minor international soccer 50%
        ]
