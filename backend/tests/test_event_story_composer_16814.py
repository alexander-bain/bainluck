"""Unit & contract tests for Story Composer Slice 1 (#16814)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.event_story_composer import (
    STORY_COMPOSER_SCHEMA_VERSION,
    build_cross_event_ripples,
    compose_event_story,
    filter_eligible_props,
    resolve_event_phase,
)

FIXED_NOW = datetime(2026, 12, 27, 20, 0, 0, tzinfo=timezone.utc)
FRESH_GAME = (FIXED_NOW - timedelta(minutes=2)).isoformat()
FRESH_MARKET = (FIXED_NOW - timedelta(minutes=12)).isoformat()
STALE_GAME = (FIXED_NOW - timedelta(hours=3)).isoformat()
STALE_MARKET = (FIXED_NOW - timedelta(hours=30)).isoformat()


def _future(
    *,
    market_id: int,
    outcome_id: int,
    label: str,
    prob: float | None,
    move_1h: float | None,
    merge_group: str = "make_nfl_playoffs",
    display_category: str = "playoff_path",
    last_updated: str | None = FRESH_MARKET,
    source_mark: dict | None = None,
) -> dict:
    row = {
        "market_id": market_id,
        "outcome_id": outcome_id,
        "clean_label": label,
        "market_name": f"{label}?",
        "display_category": display_category,
        "merge_group": merge_group,
        "probability": prob,
        "movement_1h": move_1h,
        "last_updated": last_updated,
    }
    if source_mark is not None:
        row["source_mark"] = source_mark
    return row


@pytest.mark.parametrize(
    "status,period,clock,expected",
    [
        ("scheduled", None, None, "pre_event"),
        ("upcoming", None, None, "pre_event"),
        ("live", "Q2", "4:12", "in_play"),
        ("in_progress", "2nd", "11:05", "in_play"),
        ("live", "Halftime", "", "intermission"),
        ("live", "End of 1st", "0:00", "intermission"),
        ("live", "HT", None, "intermission"),
        ("delayed", "Q3", "8:00", "delayed"),
        ("suspended", None, None, "delayed"),
        ("completed", "Final", "0:00", "settled"),
        ("final", None, None, "settled"),
        ("resolved", None, None, "settled"),
    ],
)
def test_resolve_event_phase(status, period, clock, expected):
    assert resolve_event_phase(status, period=period, game_clock=clock) == expected


def test_filter_eligible_props_drops_decided_active_and_open_settled():
    props = [
        {"market_id": 1, "clean_label": "Already lost", "probability": 0.03, "last_updated": FRESH_MARKET},
        {"market_id": 2, "clean_label": "Already won", "probability": 0.97, "last_updated": FRESH_MARKET},
        {"market_id": 3, "clean_label": "Tight prop", "probability": 0.52, "last_updated": FRESH_MARKET},
        {"market_id": 4, "clean_label": "Live lean", "probability": 0.72, "last_updated": FRESH_MARKET},
        {"market_id": 5, "clean_label": "Unpriced", "probability": None, "last_updated": FRESH_MARKET},
        {"market_id": 6, "clean_label": "Stale prop", "probability": 0.50, "last_updated": STALE_MARKET},
        {"market_id": 7, "clean_label": "Graded prop", "probability": 1.0, "settled": True},
    ]

    active_kept, active_filtered = filter_eligible_props(props, "in_play", now=FIXED_NOW)
    assert [p["market_id"] for p in active_kept] == [3, 4]
    assert active_filtered == 5

    settled_kept, settled_filtered = filter_eligible_props(props, "settled", now=FIXED_NOW)
    assert [p["market_id"] for p in settled_kept] == [7]
    assert settled_filtered == 6


def test_divisional_game_emits_fresh_1h_ripples_with_source_marks_and_no_causal_claims():
    home_futures = [
        _future(
            market_id=101,
            outcome_id=1001,
            label="Win AFC East",
            prob=0.68,
            move_1h=0.042,
            merge_group="nfl_afc_east_division",
            source_mark={"state": "quoted", "label": "Kalshi · Polymarket", "sources": ["kalshi", "polymarket"]},
        ),
        _future(
            market_id=102,
            outcome_id=1002,
            label="Make Playoffs",
            prob=0.89,
            move_1h=0.015,
            merge_group="make_nfl_playoffs",
            source_mark={"state": "quoted", "label": "Kalshi", "sources": ["kalshi"]},
        ),
        _future(
            market_id=103,
            outcome_id=1003,
            label="Flat noise market",
            prob=0.55,
            move_1h=0.004,
            merge_group="nfl_afc_east_division",
        ),
    ]
    away_futures = [
        _future(
            market_id=104,
            outcome_id=1004,
            label="Win AFC East",
            prob=0.29,
            move_1h=-0.038,
            merge_group="nfl_afc_east_division",
            # Missing source_mark must become explicit incomplete mark (never fabricated).
        ),
        _future(
            market_id=105,
            outcome_id=1005,
            label="Stale division quote",
            prob=0.31,
            move_1h=-0.06,
            merge_group="nfl_afc_east_division",
            last_updated=STALE_MARKET,
        ),
    ]

    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        away_futures=away_futures,
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )

    assert ctx["shared_division"] == "AFC East"
    assert ctx["shared_conference"] == "American Football Conference"
    assert ctx["game_price_fresh"] is True
    assert ctx["withheld_stale_count"] == 1
    assert ctx["withheld_unmoved_count"] == 1
    assert len(ripples) == 3

    # Biggest divisional 1h move first.
    assert ripples[0]["market_id"] == 101
    assert ripples[0]["edge_type"] == "same_division"
    assert ripples[0]["edge_label"] == "AFC East race"
    assert ripples[0]["delta_1h_points"] == 4.2
    assert ripples[0]["delta_window"] == "1h"
    assert ripples[0]["source_mark"]["label"] == "Kalshi · Polymarket"
    assert ripples[0]["href"] == "/futures/101"

    assert ripples[1]["market_id"] == 104
    assert ripples[1]["delta_1h_points"] == -3.8
    assert ripples[1]["source_mark"]["reason"] == "source_evidence_incomplete"

    # Zero invented causal claims anywhere in copy.
    for r in ripples:
        text = f"{r['edge_label']} {r['label']} {r['attribution_note']}".lower()
        assert "because" not in text
        assert "caused" not in text
        assert "due to this game" not in text


def test_stale_game_withholds_all_ripples():
    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=[
            _future(
                market_id=101,
                outcome_id=1001,
                label="Win AFC East",
                prob=0.68,
                move_1h=0.05,
                merge_group="nfl_afc_east_division",
            )
        ],
        away_futures=[],
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=STALE_GAME,
        now=FIXED_NOW,
    )
    assert ripples == []
    assert ctx["game_price_fresh"] is False
    assert ctx["withheld_stale_count"] == 1


def test_compose_event_story_ranks_modules_by_phase():
    home_futures = [
        _future(
            market_id=201,
            outcome_id=2001,
            label="Win AFC East",
            prob=0.61,
            move_1h=0.045,
            merge_group="nfl_afc_east_division",
        )
    ]
    props = [
        {"market_id": 301, "clean_label": "Decided prop", "probability": 0.98, "last_updated": FRESH_MARKET},
        {"market_id": 302, "clean_label": "Close prop", "probability": 0.51, "last_updated": FRESH_MARKET},
    ]

    pre = compose_event_story(
        status="scheduled",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )
    assert pre["schema_version"] == STORY_COMPOSER_SCHEMA_VERSION
    assert pre["phase"] == "pre_event"
    assert pre["filtered_prop_count"] == 1
    assert [m["kind"] for m in pre["modules"]][:2] == ["prop_spotlight", "cross_event_ripple"]

    live = compose_event_story(
        status="live",
        period="Q3",
        game_clock="5:40",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        live_swing_points=14.0,
        now=FIXED_NOW,
    )
    assert live["phase"] == "in_play"
    assert [m["kind"] for m in live["modules"]][:3] == [
        "live_swing",
        "cross_event_ripple",
        "threshold_sweat",
    ]

    settled = compose_event_story(
        status="completed",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )
    assert settled["phase"] == "settled"
    assert settled["filtered_prop_count"] == 2
    assert settled["modules"][0]["kind"] == "final_recap"
    assert all(m["kind"] not in ("live_swing", "prop_spotlight", "threshold_sweat") for m in settled["modules"])
