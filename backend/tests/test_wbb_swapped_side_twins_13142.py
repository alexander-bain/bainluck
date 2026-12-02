"""#13142 follow-up: fold swapped-side WBB twins split across disjoint anchors."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import event_twin_fold
from app.utils.event_twin_fold import fold_twin_events
from app.utils.proven_duplicates import flip_probability_sources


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
    assert 15347953 in res.flipped_loser_ids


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


def test_completed_beats_suspended_same_mirrored_score_both_directions_and_unflippable_stays_split():
    """Ruling 2 ('settled means settled'): completed wins over suspended even with espn_id on suspended."""
    t = datetime(2028, 2, 27, 20, 0, tzinfo=timezone.utc)

    # Direction A: external_id completed (Arizona 72, GW 69) beats espn_id suspended (GW 69, Arizona 72).
    ext_completed = _event(
        15354337,
        "George Washington Revolutionaries",
        "Arizona Wildcats",
        t,
        status="completed",
        away_score=69,
        home_score=72,
        external_id="az-gw-ext",
    )
    espn_suspended = _event(
        15348086,
        "Arizona Wildcats",
        "George Washington Revolutionaries",
        t,
        status="suspended",
        away_score=72,
        home_score=69,
        espn_id="401999001",
        sources={"espn": {"value": 0.2}},
    )
    res_a = fold_twin_events([espn_suspended, ext_completed])
    assert [e.id for e in res_a.events] == [15354337]
    assert res_a.events[0].status == "completed"
    assert res_a.dropped_ids == [15348086]
    assert 15348086 in res_a.flipped_loser_ids
    assert res_a.merged_sources[15354337]["espn"]["value"] == pytest.approx(0.8)

    # Direction B: espn_id completed beats external_id suspended with mirrored score.
    espn_completed = _event(
        15349001,
        "Arizona Wildcats",
        "George Washington Revolutionaries",
        t,
        status="completed",
        away_score=72,
        home_score=69,
        espn_id="401999002",
    )
    ext_suspended = _event(
        15354999,
        "George Washington Revolutionaries",
        "Arizona Wildcats",
        t,
        status="suspended",
        away_score=69,
        home_score=72,
        external_id="az-gw-ext-2",
        sources={"polymarket": {"value": 0.25}},
    )
    res_b = fold_twin_events([ext_suspended, espn_completed])
    assert [e.id for e in res_b.events] == [15349001]
    assert res_b.dropped_ids == [15354999]
    assert 15354999 in res_b.flipped_loser_ids
    assert res_b.merged_sources[15349001]["polymarket"]["value"] == pytest.approx(0.75)

    # If the suspended loser carries unflippable readings, neither side collapses or drops readings.
    espn_unflippable = _event(
        15348087,
        "Arizona Wildcats",
        "George Washington Revolutionaries",
        t,
        status="suspended",
        away_score=72,
        home_score=69,
        espn_id="401999003",
        sources={"espn": {"value": 0.4, "unexpected_key": 1}},
    )
    res_c = fold_twin_events([espn_unflippable, ext_completed])
    assert {e.id for e in res_c.events} == {15348087, 15354337}
    assert res_c.dropped_ids == []


def test_unrelated_and_half_matching_wbb_games_within_3h_never_fold():
    """Fault 1: BOTH swapped-name comparisons in is_reversed_twin must hold."""
    t = datetime(2028, 2, 27, 18, 0, tzinfo=timezone.utc)

    # Completely unrelated teams within 30 minutes
    a1 = _event(1, "Duke Blue Devils", "North Carolina Tar Heels", t, espn_id="e1")
    b1 = _event(2, "Kansas Jayhawks", "Baylor Bears", t + timedelta(minutes=30), external_id="x1")
    res1 = fold_twin_events([a1, b1])
    assert {e.id for e in res1.events} == {1, 2}

    # Half-match 1: l_away == r_home ONLY
    a2 = _event(3, "Duke Blue Devils", "North Carolina Tar Heels", t, espn_id="e2")
    b2 = _event(4, "Baylor Bears", "Duke Blue Devils", t + timedelta(minutes=15), external_id="x2")
    res2 = fold_twin_events([a2, b2])
    assert {e.id for e in res2.events} == {3, 4}

    # Half-match 2: l_home == r_away ONLY
    a3 = _event(5, "Duke Blue Devils", "North Carolina Tar Heels", t, espn_id="e3")
    b3 = _event(6, "North Carolina Tar Heels", "Kansas Jayhawks", t + timedelta(minutes=15), external_id="x3")
    res3 = fold_twin_events([a3, b3])
    assert {e.id for e in res3.events} == {5, 6}


def test_ambiguous_two_candidates_match_neither_folds():
    """Fault 2: 1-to-1 uniqueness blocks folding when two candidates match on either side."""
    t = datetime(2028, 2, 27, 18, 0, tzinfo=timezone.utc)

    espn_one = _event(10, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="e10")
    ext_a = _event(11, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="x11")
    ext_b = _event(12, "Illinois Fighting Illini", "Marquette Golden Eagles", t + timedelta(minutes=20), external_id="x12")
    res_ext_dup = fold_twin_events([espn_one, ext_a, ext_b])
    assert {e.id for e in res_ext_dup.events} == {10, 11, 12}

    espn_a = _event(20, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="e20")
    espn_b = _event(21, "Marquette Golden Eagles", "Illinois Fighting Illini", t + timedelta(minutes=20), espn_id="e21")
    ext_one = _event(22, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="x22")
    res_espn_dup = fold_twin_events([espn_a, espn_b, ext_one])
    assert {e.id for e in res_espn_dup.events} == {20, 21, 22}


def test_two_different_espn_ids_or_external_ids_never_joined():
    """Fault 3: two distinct espn_id or external_id values in candidate pair/cluster never join."""
    t = datetime(2028, 2, 27, 18, 0, tzinfo=timezone.utc)

    # Pre-grouped strict cluster with two different espn_ids + swapped external_id row
    e_dup1 = _event(30, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="espn-1")
    e_dup2 = _event(31, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="espn-2")
    ext_swap = _event(32, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="ext-1")
    res = fold_twin_events([e_dup1, e_dup2, ext_swap])
    assert 32 in {e.id for e in res.events}

    # Same on the external_id side
    x_dup1 = _event(40, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="ext-1")
    x_dup2 = _event(41, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="ext-2")
    espn_swap = _event(42, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="espn-1")
    res2 = fold_twin_events([x_dup1, x_dup2, espn_swap])
    assert 42 in {e.id for e in res2.events}


def test_row_with_both_ids_or_neither_id_excluded_from_disjoint_pass():
    """Fault 4: only rows with strictly one of (espn_id, external_id) participate in disjoint pass."""
    t = datetime(2028, 2, 27, 18, 0, tzinfo=timezone.utc)

    both_ids = _event(
        50,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        t,
        espn_id="e50",
        external_id="x50",
    )
    ext_only = _event(
        51,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        t,
        external_id="x51",
    )
    assert {e.id for e in fold_twin_events([both_ids, ext_only]).events} == {50, 51}

    # Unanchored row (neither id) 2h apart crossing UTC midnight: same-day
    # `_merge_reversed_anchored_claim_twins` skips it (different UTC day), so
    # ONLY `has_espn == has_ext` keeps it out of the disjoint pass.
    late_night = datetime(2028, 2, 27, 23, 0, tzinfo=timezone.utc)
    neither_id = _event(
        52,
        "Illinois Fighting Illini",
        "Marquette Golden Eagles",
        late_night + timedelta(hours=2),
        espn_id=None,
        external_id=None,
    )
    espn_only = _event(
        53,
        "Marquette Golden Eagles",
        "Illinois Fighting Illini",
        late_night,
        espn_id="e53",
    )
    assert {e.id for e in fold_twin_events([neither_id, espn_only]).events} == {52, 53}


def test_equal_rank_tie_refuses_to_fold(monkeypatch):
    """Fault 5: when winner rank ties on both sides, disjoint pass refuses to fold."""
    t = datetime(2028, 2, 27, 18, 0, tzinfo=timezone.utc)
    espn_row = _event(60, "Marquette Golden Eagles", "Illinois Fighting Illini", t, espn_id="e60")
    ext_row = _event(61, "Illinois Fighting Illini", "Marquette Golden Eagles", t, external_id="x61")

    monkeypatch.setattr(event_twin_fold, "twin_identity_rank", lambda _m: (1, 0, 0, 0, 0, 1, 0))
    res = fold_twin_events([espn_row, ext_row])
    assert {e.id for e in res.events} == {60, 61}
    assert res.dropped_ids == []


def test_suspended_espn_bookkeeping_stamps_do_not_block_or_leak_onto_completed_twin():
    """#13142 LIVE 79 regression (15347926 / 15354013 + espn_stopped_at)."""
    t_espn = datetime(2028, 2, 24, 23, 30, tzinfo=timezone.utc)
    t_ext = datetime(2028, 2, 24, 23, 32, tzinfo=timezone.utc)

    suspended_espn = _event(
        15347926,
        "High Point Panthers",
        "Arkansas Razorbacks",
        t_espn,
        status="suspended",
        espn_id="401915903",
        sources={
            "deep_straggler_asked_at": "2028-03-01T05:39:32.825589+00:00",
            "unstarted_recovery_asked_at": "2028-03-01T05:39:34.563163+00:00",
            "espn_stopped_at": "2028-03-01T05:40:00+00:00",
        },
    )
    completed_ext = _event(
        15354013,
        "Arkansas Razorbacks",
        "High Point Panthers",
        t_ext,
        status="completed",
        away_score=72,
        home_score=65,
        external_id="645f4a78b2b7097faa9ca92029332dd1",
        sources={
            "stat_model": {"value": 0.2718, "updated_at": "2028-02-25T01:19:09+00:00"},
            "betting_book_count": 1,
            "live_state_changed_at": "2028-02-25T01:19:09+00:00",
        },
        opening_home=0.4808,
        opening_away=0.5192,
    )

    res = fold_twin_events([suspended_espn, completed_ext])
    assert [e.id for e in res.events] == [15354013]
    assert res.dropped_ids == [15347926]
    assert 15347926 in res.flipped_loser_ids
    survivor_sources = res.merged_sources.get(15354013, res.events[0].win_probability_sources) or {}
    assert "deep_straggler_asked_at" not in survivor_sources
    assert "unstarted_recovery_asked_at" not in survivor_sources
    assert "espn_stopped_at" not in survivor_sources
    assert survivor_sources["stat_model"]["value"] == 0.2718

    # Direct provenance-helper guard also handles those non-oriented timestamps.
    ok, direct_flipped = flip_probability_sources(suspended_espn.win_probability_sources)
    assert ok is True
    assert direct_flipped == suspended_espn.win_probability_sources


def test_espn_predictor_last_modified_flips_cleanly_in_disjoint_fold_and_helper():
    """#13142 LIVE 79 regression (15348048 / 15355052)."""
    t = datetime(2028, 2, 27, 21, 30, tzinfo=timezone.utc)

    espn_completed = _event(
        15348048,
        "Villanova Wildcats",
        "LSU Tigers",
        t,
        status="completed",
        away_score=65,
        home_score=84,
        espn_id="401912971",
        sources={"espn": {"value": 0.999, "updated_at": "2028-02-27T23:28:42+00:00"}},
    )
    ext_completed = _event(
        15355052,
        "LSU Tigers",
        "Villanova Wildcats",
        t,
        status="completed",
        away_score=84,
        home_score=65,
        external_id="3dad152f7034b7da174bfd96c926ab45",
        sources={
            "espn": {
                "value": 0.0218,
                "price_read": {"basis": None, "value": 0.0218, "observed_at": "2028-02-27T21:13:28+00:00"},
                "updated_at": "2028-02-27T21:14:32+00:00",
                "predictor_last_modified": "2028-02-25T08:22Z",
            },
            "polymarket": {
                "value": 0.0005,
                "updated_at": "2028-02-28T01:50:58+00:00",
                "observed_value": 0.0005,
                "observed_basis": {"264774452": 1795830658.29},
                "eligibility": {"v": 1, "status": "verified"},
            },
            "stat_model": {"value": 0.001, "updated_at": "2028-02-27T23:25:16+00:00"},
        },
    )

    res = fold_twin_events([ext_completed, espn_completed])
    assert [e.id for e in res.events] == [15348048]
    assert res.dropped_ids == [15355052]
    assert 15355052 in res.flipped_loser_ids
    survivor_sources = res.merged_sources[15348048]
    # Survivor keeps its own ESPN reading; absorbed sources flip cleanly.
    assert survivor_sources["espn"]["value"] == 0.999
    assert survivor_sources["polymarket"]["value"] == pytest.approx(0.9995)
    assert survivor_sources["polymarket"]["observed_value"] == pytest.approx(0.9995)
    assert survivor_sources["stat_model"]["value"] == pytest.approx(0.999)

    ok, flipped_ext = flip_probability_sources(ext_completed.win_probability_sources)
    assert ok is True
    assert flipped_ext["espn"]["value"] == pytest.approx(1 - 0.0218)
    assert flipped_ext["espn"]["price_read"]["value"] == pytest.approx(1 - 0.0218)
    assert flipped_ext["espn"]["predictor_last_modified"] == "2028-02-25T08:22Z"


def test_unknown_top_level_key_or_subkey_still_fails_closed():
    """Fail-closed contract preserved for unknown keys inside win_probability_sources."""
    t = datetime(2028, 2, 27, 21, 30, tzinfo=timezone.utc)

    ok_bad_top, res_bad_top = flip_probability_sources({"mystery_flag": "yes"})
    assert ok_bad_top is False and res_bad_top is None

    ok_bad_sub, res_bad_sub = flip_probability_sources(
        {"espn": {"value": 0.3, "unknown_oriented_field": 0.7}}
    )
    assert ok_bad_sub is False and res_bad_sub is None

    espn_row = _event(
        15349001,
        "Villanova Wildcats",
        "LSU Tigers",
        t,
        status="completed",
        away_score=65,
        home_score=84,
        espn_id="e-mystery",
    )
    ext_bad_top = _event(
        15359001,
        "LSU Tigers",
        "Villanova Wildcats",
        t,
        status="completed",
        away_score=84,
        home_score=65,
        external_id="x-mystery",
        sources={"mystery_flag": "yes"},
    )
    res = fold_twin_events([espn_row, ext_bad_top])
    assert {e.id for e in res.events} == {15349001, 15359001}
    assert res.dropped_ids == []
