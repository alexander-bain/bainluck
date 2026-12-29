"""Unit tests for phase-aware module ranking and grounded commentary (#16814 Slice 2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.story_commentary import (
    FORBIDDEN_CAUSAL_TERMS,
    STORY_COMMENTARY_SCHEMA_VERSION,
    build_event_story_stack,
    build_grounded_commentary,
    contains_causal_language,
    format_probability_pct,
    normalize_story_phase,
    rank_hero_modules,
    resolve_event_story_phase,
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


_FORBIDDEN_VENUE_NAMES = (
    "kalshi",
    "polymarket",
    "draftkings",
    "fanduel",
    "betmgm",
    "betrivers",
    "bovada",
    "caesars",
    "bet365",
    "espnbet",
)


def _assert_no_venues_or_causal(ranked: dict, commentary: dict) -> None:
    joined = " ".join(
        [
            str(commentary.get("source_label") or ""),
            *(line["text"] for line in commentary.get("lines", [])),
            *(m.get("title", "") for m in ranked.get("modules", [])),
        ]
    ).lower()
    for venue in _FORBIDDEN_VENUE_NAMES:
        assert venue not in joined, f"venue leaked into story stack: {venue}"
    assert not contains_causal_language(joined)


def test_resolve_event_story_phase_detects_intermission_markers():
    assert resolve_event_story_phase("live", period="Halftime") == "intermission"
    assert resolve_event_story_phase("in_progress", game_clock="End 2nd") == "intermission"
    assert resolve_event_story_phase("live", period="Q3", game_clock="8:14") == "in_play"
    assert resolve_event_story_phase("scheduled") == "pre_event"
    assert resolve_event_story_phase("delayed") == "delayed"
    assert resolve_event_story_phase("final") == "settled"
    assert resolve_event_story_phase("mysterious_state") is None


def test_build_event_story_stack_all_phases_and_safety():
    fresh_iso = FRESH_TS.isoformat()
    stale_iso = STALE_TS.isoformat()

    # 1. Pre-event with fresh opening quote
    pre_ranked, pre_comm = build_event_story_stack(
        {
            "status": "scheduled",
            "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins",
            "hero_probability": 0.58,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": fresh_iso,
            "opening_odds": {"home_probability": 0.55},
            "current_odds": {"captured_at": fresh_iso},
            "has_price_history": True,
            "tournament_round": "Wild Card",
        },
        now=FIXED_NOW,
    )
    assert pre_ranked["phase"] == "pre_event"
    assert [m["kind"] for m in pre_ranked["modules"]] == [
        "pre_game_outlook",
        "series_picture",
        "prop_spotlight",
    ]
    assert pre_comm["status"] == "ready"
    assert pre_comm["source_label"] == "Blended market"
    _assert_no_venues_or_causal(pre_ranked, pre_comm)

    # 2. In-play with meaningful swing and close-finish watch
    live_ranked, live_comm = build_event_story_stack(
        {
            "status": "live",
            "period": "Q4",
            "game_clock": "3:12",
            "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins",
            "hero_probability": 0.62,
            "hero_probability_source": "kalshi",  # must never leak venue name
            "opening_odds": {"home_probability": 0.50},
            "current_odds": {"captured_at": fresh_iso},
            "has_price_history": True,
        },
        now=FIXED_NOW,
    )
    assert live_ranked["phase"] == "in_play"
    assert [m["kind"] for m in live_ranked["modules"][:2]] == [
        "live_swing",
        "threshold_sweat",
    ]
    assert live_comm["status"] == "ready"
    assert live_comm["source_label"] is None
    _assert_no_venues_or_causal(live_ranked, live_comm)

    # 3. Intermission detected via period/clock
    int_ranked, int_comm = build_event_story_stack(
        {
            "status": "live",
            "period": "Halftime",
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "hero_probability": 0.54,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": fresh_iso,
            "opening_odds": {"home_probability": 0.50},
            "current_odds": {"captured_at": fresh_iso},
        },
        now=FIXED_NOW,
    )
    assert int_ranked["phase"] == "intermission"
    assert int_comm["phase"] == "intermission"
    assert int_comm["status"] == "ready"
    assert int_comm["lines"][0]["text"] == "Intermission: Boston Celtics holds at 54%."
    _assert_no_venues_or_causal(int_ranked, int_comm)

    # 4. Delayed with stale quote withholds commentary and quote-dependent modules
    del_ranked, del_comm = build_event_story_stack(
        {
            "status": "delayed",
            "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins",
            "hero_probability": 0.58,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": stale_iso,
            "opening_odds": {"home_probability": 0.50},
            "current_odds": {"captured_at": fresh_iso},
            "has_price_history": True,
        },
        now=FIXED_NOW,
    )
    assert del_ranked["phase"] == "delayed"
    assert del_comm["status"] == "withheld"
    assert del_comm["withheld_reason"] == "stale_quote"
    withheld_reasons = {w["kind"]: w["reason"] for w in del_ranked["withheld_modules"]}
    assert withheld_reasons.get("live_swing") == "stale"
    assert withheld_reasons.get("threshold_sweat") == "stale"
    assert withheld_reasons.get("pre_game_outlook") == "stale"
    _assert_no_venues_or_causal(del_ranked, del_comm)

    # 5. Missing displayed-blend timestamp in live play withholds even if odds captured_at is fresh
    miss_ranked, miss_comm = build_event_story_stack(
        {
            "status": "live",
            "home_team": "Buffalo Bills",
            "hero_probability": 0.60,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": None,
            "current_odds": {"captured_at": fresh_iso},
        },
        now=FIXED_NOW,
    )
    assert miss_comm["status"] == "withheld"
    assert miss_comm["withheld_reason"] == "missing_timestamp"
    assert miss_ranked["modules"] == []

    # 6. Verified settled event (completed + completed_at + matching scores)
    set_ranked, set_comm = build_event_story_stack(
        {
            "status": "completed",
            "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins",
            "home_score": 24,
            "away_score": 17,
            "hero_probability": 1.0,
            "hero_probability_source": "settled",
            "hero_settled_result": "home",
            "opening_odds": {"home_probability": 0.52},
            "completed_at": stale_iso,
            "series_context": {"round": "Week 17"},
        },
        now=FIXED_NOW,
    )
    assert set_ranked["phase"] == "settled"
    assert [m["kind"] for m in set_ranked["modules"]] == ["final_recap", "series_picture"]
    assert set_comm["status"] == "ready"
    assert set_comm["source_label"] == "Final result"
    assert set_comm["lines"][0]["text"] == "Final: Buffalo Bills wins (24-17)."
    assert set_comm["lines"][1]["text"] == "Buffalo Bills entered at 52% (opening)."
    _assert_no_venues_or_causal(set_ranked, set_comm)

    # 7. Unrecognized status is withheld instead of defaulting to pre_event
    unk_ranked, unk_comm = build_event_story_stack(
        {
            "status": "unknown_league_state",
            "home_team": "Buffalo Bills",
            "hero_probability": 0.55,
            "current_odds": {"captured_at": fresh_iso},
        },
        now=FIXED_NOW,
    )
    assert unk_ranked["phase"] is None
    assert unk_ranked["modules"] == []
    assert unk_comm["status"] == "withheld"
    assert unk_comm["withheld_reason"] == "unknown_phase"


def test_build_event_story_stack_verified_settled_24_case_matrix():
    """Checker #8164830776: cross closed/completed x completed_at x price x lead/tie.
    All 18 unverified cases withhold Final Recap & winner; all 6 completed+timestamped pass.
    """
    verified_count = 0
    unverified_count = 0
    for status in ("closed", "completed"):
        for has_ts in (True, False):
            for has_price in (True, False):
                for hs, aws, expected_winner in (
                    (2, 1, "Home FC wins"),
                    (1, 2, "Away FC wins"),
                    (1, 1, "Final tie"),
                ):
                    payload = {
                        "status": status,
                        "home_team": "Home FC",
                        "away_team": "Away FC",
                        "home_score": hs,
                        "away_score": aws,
                        "completed_at": FRESH_TS.isoformat() if has_ts else None,
                    }
                    if has_price:
                        payload["hero_probability"] = 0.61
                        if status == "completed" and has_ts:
                            payload["hero_probability_source"] = "settled"
                        else:
                            payload["hero_probability_source"] = "final_unresolved"
                    ranked, comm = build_event_story_stack(payload, now=FIXED_NOW)
                    if status == "completed" and has_ts:
                        verified_count += 1
                        assert comm["status"] == "ready"
                        assert comm["lines"][0]["text"].startswith(f"Final: {expected_winner} ")
                        assert "final_recap" in [m["kind"] for m in ranked["modules"]]
                    else:
                        unverified_count += 1
                        assert comm["status"] == "withheld"
                        assert comm["withheld_reason"] == "unverified_result"
                        assert comm["lines"] == []
                        assert comm["source_label"] is None
                        assert "final_recap" not in [m["kind"] for m in ranked["modules"]]
                        assert ("final_recap", "ungrounded") in {
                            (w["kind"], w["reason"]) for w in ranked["withheld_modules"]
                        }
    assert verified_count == 6
    assert unverified_count == 18

    # Disagreeing hero_settled_result also refuses to announce a winner.
    bad_ranked, bad_comm = build_event_story_stack(
        {
            "status": "completed",
            "home_team": "Home FC",
            "away_team": "Away FC",
            "home_score": 2,
            "away_score": 1,
            "completed_at": FRESH_TS.isoformat(),
            "hero_probability_source": "settled",
            "hero_settled_result": "away",
        },
        now=FIXED_NOW,
    )
    assert bad_comm["status"] == "withheld"
    assert bad_comm["withheld_reason"] == "unverified_result"
    assert "final_recap" not in [m["kind"] for m in bad_ranked["modules"]]


def test_build_event_story_stack_uses_blend_clock_and_withholds_pinned():
    """Checker #8164830776: freshness tracks hero_probability_observed_at, not odds captured_at,
    and pinned live blends withhold commentary and quote-dependent modules.
    """
    fresh_iso = FRESH_TS.isoformat()
    aged_iso = (FIXED_NOW - timedelta(hours=3)).isoformat()

    # Aged blend + fresh odds -> withheld
    aged_ranked, aged_comm = build_event_story_stack(
        {
            "status": "live",
            "home_team": "Buffalo Bills",
            "hero_probability": 0.55,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": aged_iso,
            "opening_odds": {"home_probability": 0.45},
            "current_odds": {"captured_at": fresh_iso},
        },
        now=FIXED_NOW,
    )
    assert aged_comm["status"] == "withheld"
    assert aged_comm["withheld_reason"] == "stale_quote"
    assert aged_ranked["modules"] == []

    # Swapped: fresh blend + aged odds -> ready
    swapped_ranked, swapped_comm = build_event_story_stack(
        {
            "status": "live",
            "home_team": "Buffalo Bills",
            "hero_probability": 0.55,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": fresh_iso,
            "opening_odds": {"home_probability": 0.45},
            "current_odds": {"captured_at": aged_iso},
        },
        now=FIXED_NOW,
    )
    assert swapped_comm["status"] == "ready"
    assert "live_swing" in [m["kind"] for m in swapped_ranked["modules"]]

    # Pinned live blend with fresh timestamp -> withheld
    pin_ranked, pin_comm = build_event_story_stack(
        {
            "status": "live",
            "home_team": "Buffalo Bills",
            "hero_probability": 0.55,
            "hero_probability_source": "blend",
            "hero_probability_observed_at": fresh_iso,
            "opening_odds": {"home_probability": 0.45},
            "current_odds": {"captured_at": fresh_iso},
            "live_probability_pinned": {"pinned": True},
        },
        now=FIXED_NOW,
    )
    assert pin_comm["status"] == "withheld"
    assert pin_comm["withheld_reason"] == "pinned_quote"
    assert pin_ranked["modules"] == []


def test_events_route_wires_story_stack_without_touching_odds_history():
    import inspect
    from app.routes import events as events_route

    detail_src = inspect.getsource(events_route.get_event)
    assert "build_event_story_stack" in detail_src
    assert 'response["story_ranked_modules"], response["story_commentary"]' in detail_src

    hist_src = inspect.getsource(events_route.get_event_odds_history)
    assert "build_event_story_stack" not in hist_src
