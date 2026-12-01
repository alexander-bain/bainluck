"""#13142 follow-up: fold swapped-side WBB twins split across disjoint anchors."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.utils.event_twin_fold import fold_twin_events


def _event(
    eid: int,
    away: str,
    home: str,
    when: datetime,
    *,
    sport_key: str = "basketball_wncaab",
    sport_id: int = 42,
    status: str = "completed",
    away_score: int | None = None,
    home_score: int | None = None,
    espn_id: str | None = None,
    external_id: str | None = None,
    sources: dict | None = None,
    opening_home: float | None = None,
    opening_away: float | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=eid,
        sport_id=sport_id,
        sport=SimpleNamespace(key=sport_key),
        away_team_name=away,
        home_team_name=home,
        commence_time=when,
        commence_time_source="espn" if espn_id else "odds_api",
        status=status,
        away_score=away_score,
        home_score=home_score,
        espn_id=espn_id,
        external_id=external_id,
        statpal_fixture_id=None,
        win_probability_sources=sources,
        opening_home_probability=opening_home,
        opening_away_probability=opening_away,
    )


def test_gotcha43_same_game_swapped_folds_both_directions_different_days_stay_split():
    day1 = datetime(2028, 2, 27, 16, 0, tzinfo=timezone.utc)
    day2 = datetime(2028, 2, 28, 16, 0, tzinfo=timezone.utc)
    hour4_later = datetime(2028, 2, 27, 20, 0, tzinfo=timezone.utc)

    # Direction 1: A @ B (ESPN-only) + B @ A (external_id-only)
    espn_ab = _event(
        101,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        day1,
        away_score=61,
        home_score=88,
        espn_id="401919078",
        sources={"espn": {"value": 1.0}, "stat_model": {"value": 0.999}},
    )
    ext_ba = _event(
        102,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        day1,
        away_score=88,
        home_score=61,
        external_id="d3a791fd72d5",
        sources={"polymarket": {"value": 0.0005}, "betting_book_count": 1.0},
    )
    res1 = fold_twin_events([ext_ba, espn_ab])
    assert [e.id for e in res1.events] == [101]
    assert res1.dropped_ids == [102]
    assert 102 in res1.flipped_loser_ids

    # Direction 2: B @ A (ESPN-only) + A @ B (external_id-only)
    espn_ba = _event(
        201,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        day1,
        away_score=88,
        home_score=61,
        espn_id="401919078",
        sources={"espn": {"value": 1.0}},
    )
    ext_ab = _event(
        202,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        day1,
        away_score=61,
        home_score=88,
        external_id="d3a791fd72d5",
        sources={"stat_model": {"value": 0.001}},
    )
    res2 = fold_twin_events([espn_ba, ext_ab])
    assert [e.id for e in res2.events] == [201]
    assert res2.dropped_ids == [202]
    assert 202 in res2.flipped_loser_ids

    # Different days (24h apart) and beyond drift bound (4h apart) never fold.
    next_day = _event(
        103,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        day2,
        away_score=70,
        home_score=65,
        external_id="diffday1",
    )
    res_day = fold_twin_events([espn_ab, next_day])
    assert {e.id for e in res_day.events} == {101, 103}

    beyond_drift = _event(
        104,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        hour4_later,
        away_score=88,
        home_score=61,
        external_id="diffhour4",
    )
    res_drift = fold_twin_events([espn_ab, beyond_drift])
    assert {e.id for e in res_drift.events} == {101, 104}


def test_completed_ext_beats_scoreless_suspended_espn_and_skips_not_started_metadata():
    t = datetime(2028, 2, 24, 21, 0, tzinfo=timezone.utc)
    espn_suspended = _event(
        15348139,
        "James Madison Dukes",
        "Winthrop Eagles",
        t,
        status="suspended",
        espn_id="401913999",
        sources={"espn_not_started_at": "2028-02-24T21:05:00+00:00"},
    )
    ext_completed = _event(
        15353970,
        "Winthrop Eagles",
        "James Madison Dukes",
        t,
        status="completed",
        away_score=33,
        home_score=72,
        external_id="a4312fe48d51",
        sources={"stat_model": {"value": 0.999}, "betting_book_count": 1.0},
    )
    res = fold_twin_events([espn_suspended, ext_completed])
    assert [e.id for e in res.events] == [15353970]
    assert res.dropped_ids == [15348139]
    assert 15348139 in res.flipped_loser_ids
    assert 15353970 not in res.merged_sources


def test_completed_mirrored_scores_flips_loser_sources_and_keeps_betting_book_count():
    t = datetime(2028, 2, 27, 16, 0, tzinfo=timezone.utc)
    espn_row = _event(
        15348027,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        t,
        status="completed",
        away_score=61,
        home_score=88,
        espn_id="401919078",
        sources={"espn": {"value": 1.0}},
    )
    ext_row = _event(
        15354961,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        t,
        status="completed",
        away_score=88,
        home_score=61,
        external_id="d3a791fd72d5",
        sources={
            "polymarket": {"value": 0.0005},
            "stat_model": {"value": 0.001},
            "betting_book_count": 1.0,
        },
        opening_home=0.65,
        opening_away=0.35,
    )
    res = fold_twin_events([ext_row, espn_row])
    assert [e.id for e in res.events] == [15348027]
    assert res.dropped_ids == [15354961]
    assert 15354961 in res.flipped_loser_ids
    merged = res.merged_sources[15348027]
    assert merged["espn"] == {"value": 1.0}
    assert merged["polymarket"]["value"] == pytest.approx(0.9995)
    assert merged["stat_model"]["value"] == pytest.approx(0.999)
    assert "betting_book_count" not in merged

    # When the loser carries a real `betting` source + `betting_book_count`, both flip/sync cleanly.
    ext_with_betting = _event(
        15354962,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        t,
        status="completed",
        away_score=88,
        home_score=61,
        external_id="d3a791fd72d6",
        sources={"betting": {"value": 0.2}, "betting_book_count": 3},
    )
    espn_row_b = _event(
        15348028,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        t,
        status="completed",
        away_score=61,
        home_score=88,
        espn_id="401919079",
        sources={"espn": {"value": 0.85}},
    )
    res_b = fold_twin_events([ext_with_betting, espn_row_b])
    assert [e.id for e in res_b.events] == [15348028]
    merged_b = res_b.merged_sources[15348028]
    assert merged_b["betting"]["value"] == pytest.approx(0.8)
    assert merged_b["betting_book_count"] == 3


def test_gw_revolutionaries_swapped_pair_folds_across_spellings():
    t = datetime(2028, 2, 24, 0, 30, tzinfo=timezone.utc)
    ext_gw = _event(
        15353578,
        "UAB Blazers",
        "GW Revolutionaries",
        t,
        status="completed",
        away_score=54,
        home_score=73,
        external_id="19092feb97fd",
    )
    espn_gw = _event(
        15347953,
        "George Washington Revolutionaries",
        "UAB Blazers",
        t,
        status="suspended",
        espn_id="401913669",
    )
    res = fold_twin_events([espn_gw, ext_gw])
    assert [e.id for e in res.events] == [15353578]
    assert res.dropped_ids == [15347953]


def test_refuses_non_mirrored_scores_duplicate_ids_other_leagues_and_unknown_source_keys():
    t = datetime(2028, 2, 27, 16, 0, tzinfo=timezone.utc)

    # Non-mirrored scores
    a = _event(1, "Team A", "Team B", t, away_score=61, home_score=88, espn_id="e1")
    b = _event(2, "Team B", "Team A", t, away_score=55, home_score=70, external_id="x1")
    assert {e.id for e in fold_twin_events([a, b]).events} == {1, 2}

    # Both hold espn_id (not disjoint)
    c = _event(3, "Team A", "Team B", t, away_score=61, home_score=88, espn_id="e1")
    d = _event(4, "Team B", "Team A", t, away_score=88, home_score=61, espn_id="e2")
    assert {e.id for e in fold_twin_events([c, d]).events} == {3, 4}

    # Non-WBB league (men's CBB)
    e = _event(
        5,
        "Team A",
        "Team B",
        t,
        sport_key="basketball_ncaab",
        sport_id=9,
        away_score=61,
        home_score=88,
        espn_id="e1",
    )
    f = _event(
        6,
        "Team B",
        "Team A",
        t,
        sport_key="basketball_ncaab",
        sport_id=9,
        away_score=88,
        home_score=61,
        external_id="x1",
    )
    assert {ev.id for ev in fold_twin_events([e, f]).events} == {5, 6}

    # Unknown unflippable key on loser refuses fold rather than leaking
    g = _event(7, "Team A", "Team B", t, away_score=61, home_score=88, espn_id="e1")
    h = _event(
        8,
        "Team B",
        "Team A",
        t,
        away_score=88,
        home_score=61,
        external_id="x1",
        sources={"polymarket": {"value": 0.2, "unexpected_key": 1}},
    )
    assert {ev.id for ev in fold_twin_events([g, h]).events} == {7, 8}
