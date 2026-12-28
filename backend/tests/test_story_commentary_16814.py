"""Unit tests for phase-aware module ranking and grounded commentary (#16814 Slice 2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.story_commentary import (
    FORBIDDEN_CAUSAL_TERMS,
    STORY_COMMENTARY_SCHEMA_VERSION,
    build_grounded_commentary,
    contains_causal_language,
    format_probability_pct,
    normalize_story_phase,
    rank_hero_modules,
)

FIXED_NOW = datetime(2026, 12, 28, 17, 0, 0, tzinfo=timezone.utc)
FRESH_TS = FIXED_NOW - timedelta(minutes=4)
STALE_TS = FIXED_NOW - timedelta(hours=5)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz is None else FIXED_NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def _freeze_story_commentary_clock(monkeypatch):
    import app.utils.story_commentary as mod

    monkeypatch.setattr(mod, "datetime", _FrozenDatetime)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("pre_event", "pre_event"),
        ("scheduled", "pre_event"),
        ("live", "in_play"),
        ("in-progress", "in_play"),
        ("halftime", "intermission"),
        ("intermission", "intermission"),
        ("rain_delay", "delayed"),
        ("suspended", "delayed"),
        ("completed", "settled"),
        ("final", "settled"),
        (None, None),
        ("", None),
        ("overtime_mystery", None),
    ],
)
def test_normalize_story_phase(raw, expected):
    assert normalize_story_phase(raw) == expected


def test_unknown_phase_and_all_causal_filtered_are_withheld():
    ranked = rank_hero_modules(
        "overtime_mystery",
        [{"kind": "live_swing", "title": "Swing", "item_count": 2}],
    )
    assert ranked["phase"] is None
    assert ranked["phase_label"] == "Unknown"
    assert ranked["modules"] == []
    assert ranked["withheld_modules"] == [
        {"kind": "live_swing", "title": "Swing", "reason": "unknown_phase"}
    ]

    comm_unknown = build_grounded_commentary(
        phase="overtime_mystery",
        subject_label="Buffalo Bills",
        current_prob=0.64,
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert comm_unknown["status"] == "withheld"
    assert comm_unknown["withheld_reason"] == "unknown_phase"
    assert comm_unknown["phase"] is None
    assert comm_unknown["lines"] == []

    # If the causal filter drops every line, return withheld instead of ready+empty.
    comm_filtered = build_grounded_commentary(
        phase="in_play",
        subject_label="Because FC",
        current_prob=0.64,
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert comm_filtered["status"] == "withheld"
    assert comm_filtered["withheld_reason"] == "filtered_causal_language"
    assert comm_filtered["lines"] == []


@pytest.mark.parametrize(
    ("prob", "expected"),
    [
        (0.0, "0%"),
        (0.004, "<1%"),
        (0.0049, "<1%"),
        (0.005, "1%"),
        (0.5, "50%"),
        (0.525, "53%"),
        (0.565, "57%"),
        (0.584, "58%"),
        (0.586, "59%"),
        (0.994, "99%"),
        (0.995, ">99%"),
        (0.999, ">99%"),
        (1.0, "100%"),
    ],
)
def test_format_probability_pct_preserves_boundaries(prob, expected):
    assert format_probability_pct(prob) == expected


def test_commentary_never_calls_distinct_displayed_readings_unchanged():
    """0.584 -> 0.586 displays 58% -> 59%; commentary must never say Unchanged."""
    out = build_grounded_commentary(
        phase="in_play",
        subject_label="Buffalo Bills",
        current_prob=0.586,
        baseline_prob=0.584,
        baseline_label="opening",
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert out["status"] == "ready"
    assert out["lines"][0]["text"] == "Live: Buffalo Bills is priced at 59%."
    assert out["lines"][1]["kind"] == "baseline_delta"
    assert out["lines"][1]["text"] == "Compared with opening (58%), Buffalo Bills moved +0.2 pts."
    assert "unchanged" not in out["lines"][1]["text"].lower()


def test_rank_hero_modules_rounding_boundary_matches_typescript():
    """Checker #8158585258: live_swing boost 0.125 (96.125 -> 96.13 half-up)
    beats cross_event_ripple boost 4.12 (96.12) in both input orders and at
    max_modules=1, while 0.124 ties (ripple wins by kind) and 0.126 puts swing first.
    """
    swing = {"kind": "live_swing", "title": "Biggest Swing", "item_count": 1, "signal_boost": 0.125}
    ripple = {"kind": "cross_event_ripple", "title": "Season Ripples", "item_count": 1, "signal_boost": 4.12}

    for items in ([swing, ripple], [ripple, swing]):
        full = rank_hero_modules("in_play", items)
        assert [(m["kind"], m["score"]) for m in full["modules"]] == [
            ("live_swing", 96.13),
            ("cross_event_ripple", 96.12),
        ]
        capped = rank_hero_modules("in_play", items, max_modules=1)
        assert [m["kind"] for m in capped["modules"]] == ["live_swing"]
        assert [(w["kind"], w["reason"]) for w in capped["withheld_modules"]] == [
            ("cross_event_ripple", "over_display_cap")
        ]

    # Controls: 0.124 rounds down to 96.12 tie (cross_event_ripple sorts first alphabetically); 0.126 rounds up to 96.13.
    tie_ctrl = rank_hero_modules(
        "in_play",
        [{**swing, "signal_boost": 0.124}, ripple],
    )
    assert [(m["kind"], m["score"]) for m in tie_ctrl["modules"]] == [
        ("cross_event_ripple", 96.12),
        ("live_swing", 96.12),
    ]
    up_ctrl = rank_hero_modules(
        "in_play",
        [{**swing, "signal_boost": 0.126}, ripple],
    )
    assert [(m["kind"], m["score"]) for m in up_ctrl["modules"]] == [
        ("live_swing", 96.13),
        ("cross_event_ripple", 96.12),
    ]


def test_rank_hero_modules_changes_order_and_expiry_by_phase():
    candidates = [
        {"kind": "pre_game_outlook", "title": "Matchup Preview", "item_count": 1},
        {"kind": "live_swing", "title": "Biggest Swing", "item_count": 2},
        {"kind": "cross_event_ripple", "title": "Season Ripples", "item_count": 3},
        {"kind": "threshold_sweat", "title": "On the Bubble", "item_count": 2},
        {"kind": "series_picture", "title": "Series Picture", "item_count": 1},
        {"kind": "prop_spotlight", "title": "Key Props", "item_count": 4},
        {"kind": "final_recap", "title": "Final Recap", "item_count": 1},
    ]

    pre = rank_hero_modules("pre_event", candidates)
    assert pre["schema_version"] == STORY_COMMENTARY_SCHEMA_VERSION
    assert pre["phase"] == "pre_event"
    assert pre["phase_label"] == "Pre-game"
    assert [m["kind"] for m in pre["modules"][:3]] == [
        "pre_game_outlook",
        "series_picture",
        "prop_spotlight",
    ]
    assert {w["kind"] for w in pre["withheld_modules"]} == {"live_swing", "final_recap"}

    live = rank_hero_modules("in_play", candidates)
    assert [m["kind"] for m in live["modules"][:3]] == [
        "live_swing",
        "cross_event_ripple",
        "threshold_sweat",
    ]
    assert {w["kind"] for w in live["withheld_modules"]} == {"final_recap"}

    intermission = rank_hero_modules("halftime", candidates)
    assert [m["kind"] for m in intermission["modules"][:3]] == [
        "cross_event_ripple",
        "series_picture",
        "threshold_sweat",
    ]

    settled = rank_hero_modules("final", candidates)
    assert [m["kind"] for m in settled["modules"]] == [
        "final_recap",
        "series_picture",
        "cross_event_ripple",
    ]
    withheld_reasons = {w["kind"]: w["reason"] for w in settled["withheld_modules"]}
    assert withheld_reasons == {
        "live_swing": "ineligible_for_phase",
        "pre_game_outlook": "ineligible_for_phase",
        "prop_spotlight": "ineligible_for_phase",
        "threshold_sweat": "ineligible_for_phase",
    }


def test_rank_hero_modules_withholds_stale_ungrounded_empty_and_caps():
    out = rank_hero_modules(
        "in_play",
        [
            {"kind": "live_swing", "title": "Stale Swing", "item_count": 2, "is_fresh": False},
            {"kind": "threshold_sweat", "title": "Ungrounded", "item_count": 2, "grounded": False},
            {"kind": "prop_spotlight", "title": "Empty Props", "item_count": 0},
            {"kind": "cross_event_ripple", "title": "Ripples", "item_count": 2},
            {"kind": "series_picture", "title": "Series", "item_count": 1},
        ],
        max_modules=1,
    )
    assert [m["kind"] for m in out["modules"]] == ["cross_event_ripple"]
    reasons = {(w["kind"], w["reason"]) for w in out["withheld_modules"]}
    assert ("live_swing", "stale") in reasons
    assert ("threshold_sweat", "ungrounded") in reasons
    assert ("prop_spotlight", "empty") in reasons
    assert ("series_picture", "over_display_cap") in reasons


def test_grounded_commentary_emits_verified_metrics_and_no_causal_claims():
    out = build_grounded_commentary(
        phase="in_play",
        subject_label="Buffalo Bills",
        opponent_label="Miami Dolphins",
        current_prob=0.64,
        baseline_prob=0.52,
        baseline_label="kickoff",
        swing_1h_pts=7.5,
        source_label="Kalshi · Sportsbooks",
        last_updated=FRESH_TS,
        now=FIXED_NOW,
        connected_moves=[
            {"label": "Win AFC East", "probability": 0.996, "delta_1h_pts": 4.2},
            {"label": "Make Playoffs", "probability": 0.004, "delta_1h_pts": -1.1},
        ],
    )
    assert out["status"] == "ready"
    assert out["withheld_reason"] is None
    assert out["source_label"] == "Kalshi · Sportsbooks"
    texts = [line["text"] for line in out["lines"]]
    assert texts[0] == "Live: Buffalo Bills is priced at 64%."
    assert texts[1] == "Compared with kickoff (52%), Buffalo Bills moved +12.0 pts."
    assert texts[2] == "Over the past hour, Buffalo Bills shifted +7.5 pts."
    assert texts[3] == "Related market Win AFC East: >99% (+4.2 pts over 1h)."
    assert texts[4] == "Related market Make Playoffs: <1% (-1.1 pts over 1h)."

    joined = " ".join(texts)
    assert not contains_causal_language(joined)
    for term in FORBIDDEN_CAUSAL_TERMS:
        assert term not in joined.lower()


def test_grounded_commentary_withholds_stale_missing_and_invalid_inputs():
    stale = build_grounded_commentary(
        phase="in_play",
        subject_label="Buffalo Bills",
        current_prob=0.64,
        last_updated=STALE_TS,
        now=FIXED_NOW,
    )
    assert stale["status"] == "withheld"
    assert stale["withheld_reason"] == "stale_quote"
    assert stale["lines"] == []

    missing_ts = build_grounded_commentary(
        phase="in_play",
        subject_label="Buffalo Bills",
        current_prob=0.64,
        last_updated=None,
        now=FIXED_NOW,
    )
    assert missing_ts["status"] == "withheld"
    assert missing_ts["withheld_reason"] == "missing_timestamp"

    missing_prob = build_grounded_commentary(
        phase="pre_event",
        subject_label="Buffalo Bills",
        current_prob=None,
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert missing_prob["status"] == "withheld"
    assert missing_prob["withheld_reason"] == "missing_probability"

    nan_prob = build_grounded_commentary(
        phase="in_play",
        subject_label="Buffalo Bills",
        current_prob=float("nan"),
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert nan_prob["status"] == "withheld"
    assert nan_prob["withheld_reason"] == "missing_probability"


def test_grounded_commentary_settled_and_intermission_and_delayed_phases():
    intermission = build_grounded_commentary(
        phase="intermission",
        subject_label="Boston Celtics",
        current_prob=0.58,
        baseline_prob=0.58,
        baseline_label="tip-off",
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert intermission["lines"][0]["text"] == "Intermission: Boston Celtics holds at 58%."
    assert intermission["lines"][1]["text"] == "Unchanged from tip-off (58%)."

    delayed = build_grounded_commentary(
        phase="delayed",
        subject_label="Player A",
        current_prob=0.41,
        last_updated=FRESH_TS,
        now=FIXED_NOW,
    )
    assert delayed["lines"][0]["text"] == "Delayed: last verified reading puts Player A at 41%."

    settled = build_grounded_commentary(
        phase="settled",
        subject_label="Buffalo Bills",
        baseline_prob=0.52,
        baseline_label="kickoff",
        winner_label="Buffalo Bills",
        margin_label="24-17",
        last_updated=STALE_TS,
        now=FIXED_NOW,
    )
    assert settled["status"] == "ready"
    assert settled["lines"][0]["text"] == "Final: Buffalo Bills (24-17)."
    assert settled["lines"][1]["text"] == "Buffalo Bills entered at 52% (kickoff)."
