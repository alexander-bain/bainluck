"""Unit tests for Collection / Event Hub Story Composer (#16814 & #12288)."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone

import pytest

from app.utils.hub_story_composer import build_hub_story_stack, resolve_hub_story_phase
from app.utils.story_commentary import contains_causal_language

class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz is None else FIXED_NOW.astimezone(tz)


FIXED_NOW = _FrozenDatetime(2026, 12, 28, 20, 0, 0, tzinfo=timezone.utc)
FRESH_ISO = (FIXED_NOW - timedelta(minutes=5)).isoformat()
AGED_ISO = (FIXED_NOW - timedelta(hours=4)).isoformat()


@pytest.fixture(autouse=True)
def _freeze_hub_story_clock(monkeypatch):
    import app.utils.hub_story_composer as mod

    monkeypatch.setattr(mod, "datetime", _FrozenDatetime)

_FORBIDDEN_VENUES = (
    "kalshi",
    "polymarket",
    "draftkings",
    "fanduel",
    "betmgm",
    "betrivers",
    "bovada",
    "caesars",
)


def _assert_clean_copy(ranked: dict, comm: dict) -> None:
    text = " ".join(
        [
            str(comm.get("source_label") or ""),
            *(ln["text"] for ln in comm.get("lines", [])),
            *(m.get("title", "") for m in ranked.get("modules", [])),
        ]
    ).lower()
    for venue in _FORBIDDEN_VENUES:
        assert venue not in text, f"venue leaked: {venue}"
    assert "price" not in text
    assert "stale" not in text
    assert not contains_causal_language(text)


def _hub(name: str, sections: list[dict], *, children: list | None = None, more_sets: list | None = None) -> dict:
    return {
        "container": {"name": name},
        "sections": sections,
        "children": children or [],
        "more_sets": more_sets or [],
    }


def test_resolve_hub_story_phase_all_states():
    assert resolve_hub_story_phase([], []) == (None, False)
    assert resolve_hub_story_phase([{"status": "live", "period": "Q3"}], []) == ("in_play", False)
    assert resolve_hub_story_phase([{"status": "live", "period": "Halftime"}], []) == ("intermission", False)
    assert resolve_hub_story_phase([{"status": "delayed"}], []) == ("delayed", False)
    assert resolve_hub_story_phase([{"status": "scheduled"}], []) == ("pre_event", False)
    assert resolve_hub_story_phase(
        [{"status": "completed", "home_score": 2, "away_score": 1, "completed_at": FRESH_ISO}],
        [],
    ) == ("settled", True)
    # Closed without verified completed_at stays unverified.
    assert resolve_hub_story_phase(
        [{"status": "closed", "home_score": 2, "away_score": 1, "completed_at": None}],
        [],
    ) == ("settled", False)
    assert resolve_hub_story_phase([{"status": "mystery_state"}], []) == (None, False)


def test_build_hub_story_stack_live_with_upcoming_and_close_watch():
    payload = _hub(
        "NFL Week 12",
        [
            {
                "members": [
                    {
                        "type": "event",
                        "item": {
                            "status": "live",
                            "period": "Q4",
                            "hero_probability": 0.58,
                            "hero_probability_observed_at": FRESH_ISO,
                        },
                    },
                    {
                        "type": "event",
                        "item": {
                            "status": "scheduled",
                            "hero_probability": 0.72,
                            "hero_probability_observed_at": FRESH_ISO,
                        },
                    },
                    {
                        "type": "market",
                        "item": {
                            "status": "open",
                            "current_probability": 0.44,
                            "observed_at": FRESH_ISO,
                        },
                    },
                ]
            }
        ],
        children=[{"slug": "afc-east"}],
        more_sets=[{"slug": "nfl-playoffs"}],
    )
    ranked, comm = build_hub_story_stack(payload, now=FIXED_NOW)
    assert ranked["phase"] == "in_play"
    assert comm["status"] == "ready"
    assert comm["source_label"] == "Blended probabilities"
    assert comm["lines"][0]["text"] == "Live: 1 live event and 1 upcoming in NFL Week 12."
    assert "between 35% and 65% probability" in comm["lines"][1]["text"]
    kinds = [m["kind"] for m in ranked["modules"]]
    assert "live_swing" in kinds
    assert "threshold_sweat" in kinds
    assert "cross_event_ripple" in kinds
    assert "series_picture" in kinds
    _assert_clean_copy(ranked, comm)


def test_build_hub_story_stack_withholds_stale_missing_pinned_and_unverified():
    # Stale timestamp
    _, comm_stale = build_hub_story_stack(
        _hub(
            "NBA Slate",
            [{"members": [{"type": "event", "item": {"status": "live", "hero_probability": 0.6, "hero_probability_observed_at": AGED_ISO}}]}],
        ),
        now=FIXED_NOW,
    )
    assert comm_stale["status"] == "withheld"
    assert comm_stale["withheld_reason"] == "stale_quote"

    # Missing timestamp
    _, comm_missing = build_hub_story_stack(
        _hub(
            "NBA Slate",
            [{"members": [{"type": "event", "item": {"status": "live", "hero_probability": 0.6}}]}],
        ),
        now=FIXED_NOW,
    )
    assert comm_missing["status"] == "withheld"
    assert comm_missing["withheld_reason"] == "missing_timestamp"

    # Pinned live event
    _, comm_pinned = build_hub_story_stack(
        _hub(
            "NBA Slate",
            [{
                "members": [{
                    "type": "event",
                    "item": {
                        "status": "live",
                        "hero_probability": 0.6,
                        "hero_probability_observed_at": FRESH_ISO,
                        "live_probability_pinned": {"pinned": True},
                    },
                }]
            }],
        ),
        now=FIXED_NOW,
    )
    assert comm_pinned["status"] == "withheld"
    assert comm_pinned["withheld_reason"] == "pinned_quote"

    # Unverified closed event withholds Final Recap and winner
    ranked_unv, comm_unv = build_hub_story_stack(
        _hub(
            "Playoff Hub",
            [{
                "members": [{
                    "type": "event",
                    "item": {"status": "closed", "home_score": 3, "away_score": 1, "completed_at": None},
                }]
            }],
        ),
        now=FIXED_NOW,
    )
    assert comm_unv["status"] == "withheld"
    assert comm_unv["withheld_reason"] == "unverified_result"
    assert "final_recap" not in [m["kind"] for m in ranked_unv["modules"]]

    # Verified completed event passes
    ranked_ver, comm_ver = build_hub_story_stack(
        _hub(
            "Playoff Hub",
            [{
                "members": [{
                    "type": "event",
                    "item": {
                        "status": "completed",
                        "home_score": 3,
                        "away_score": 1,
                        "completed_at": FRESH_ISO,
                        "hero_probability_source": "settled",
                        "hero_settled_result": "home",
                    },
                }]
            }],
        ),
        now=FIXED_NOW,
    )
    assert comm_ver["status"] == "ready"
    assert comm_ver["lines"][0]["text"] == "Final: 1 completed event recorded for Playoff Hub."
    assert [m["kind"] for m in ranked_ver["modules"]] == ["final_recap"]
    _assert_clean_copy(ranked_ver, comm_ver)


def test_build_hub_story_stack_causal_filter_and_containers_wiring():
    _, comm_causal = build_hub_story_stack(
        _hub(
            "Because Cup",
            [{"members": [{"type": "event", "item": {"status": "live", "hero_probability": 0.90, "hero_probability_observed_at": FRESH_ISO}}]}],
        ),
        now=FIXED_NOW,
    )
    assert comm_causal["status"] == "ready"
    # Causal hub-summary line is stripped while safe probability line survives.
    assert all(not contains_causal_language(ln["text"]) for ln in comm_causal["lines"])

    from app.routes import containers as containers_route

    src = inspect.getsource(containers_route._build_published_payload)
    assert "build_hub_story_stack" in src
    assert 'result["story_ranked_modules"], result["story_commentary"]' in src
    assert "if week_page is None and published.state == READ_PUBLISHED:" in src


def test_build_hub_story_stack_with_present_sections_live_to_final():
    """Checker #8173027913: run hydrated records through real `present_sections`
    (which emits `member.card`, not `member.item`) from live -> verified final,
    plus open -> resolved market, plus verify weekly continuation omits story keys.
    """
    from app.utils.container_presentation import present_sections

    # 1. Live event via present_sections (member.card)
    live_sections, live_withheld = present_sections(
        [{"type": "event", "id": 101, "container_id": 1, "class": "games"}],
        event_cards={
            101: {
                "id": 101,
                "status": "live",
                "period": "Q4",
                "hero_probability": 0.58,
                "hero_probability_observed_at": FRESH_ISO,
            }
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    assert not live_withheld
    assert "card" in live_sections[0]["members"][0]
    assert "item" not in live_sections[0]["members"][0]

    live_ranked, live_comm = build_hub_story_stack(
        _hub("Route Hub", live_sections), now=FIXED_NOW
    )
    assert live_ranked["phase"] == "in_play"
    assert live_comm["status"] == "ready"
    assert "live_swing" in [m["kind"] for m in live_ranked["modules"]]
    assert "threshold_sweat" in [m["kind"] for m in live_ranked["modules"]]
    _assert_clean_copy(live_ranked, live_comm)

    # 2. Same event finished 2-1 with verified winner + completed_at
    final_sections, _ = present_sections(
        [{"type": "event", "id": 101, "container_id": 1, "class": "games"}],
        event_cards={
            101: {
                "id": 101,
                "status": "completed",
                "home_score": 2,
                "away_score": 1,
                "completed_at": FRESH_ISO,
                "hero_probability_source": "settled",
                "hero_settled_result": "home",
            }
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    final_ranked, final_comm = build_hub_story_stack(
        _hub("Route Hub", final_sections), now=FIXED_NOW
    )
    assert final_ranked["phase"] == "settled"
    assert final_comm["status"] == "ready"
    assert [m["kind"] for m in final_ranked["modules"]] == ["final_recap"]
    _assert_clean_copy(final_ranked, final_comm)

    # 3. Open -> resolved market via present_sections
    open_mkt_sections, _ = present_sections(
        [{"type": "market", "id": 202, "container_id": 1, "class": "futures"}],
        event_cards={},
        market_cards={
            202: {
                "id": 202,
                "status": "open",
                "current_probability": 0.48,
                "observed_at": FRESH_ISO,
            }
        },
        market_event_ids={202: None},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    om_ranked, om_comm = build_hub_story_stack(
        _hub("Awards Hub", open_mkt_sections), now=FIXED_NOW
    )
    assert om_ranked["phase"] == "pre_event"
    assert om_comm["status"] == "ready"

    res_mkt_sections, _ = present_sections(
        [{"type": "market", "id": 202, "container_id": 1, "class": "futures"}],
        event_cards={},
        market_cards={
            202: {
                "id": 202,
                "status": "resolved",
                "outcomes": [
                    {"name": "Yes", "probability": 1.0, "is_winner": True},
                    {"name": "No", "probability": 0.0, "is_winner": False},
                ],
                "observed_at": FRESH_ISO,
            }
        },
        market_event_ids={202: None},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    rm_ranked, rm_comm = build_hub_story_stack(
        _hub("Awards Hub", res_mkt_sections), now=FIXED_NOW
    )
    assert rm_ranked["phase"] == "settled"
    assert rm_comm["status"] == "ready"
    assert [m["kind"] for m in rm_ranked["modules"]] == ["final_recap"]


def test_per_module_freshness_no_borrowed_clock_and_nested_present_sections_fields():
    """Tie freshness strictly to the entries counted by each module:
    - A recently finished game never lends its fresh completed_at to an undated or stale scheduled game.
    - Nested present_sections fields (espn.period, current_odds.captured_at, win_probability_sources.*.updated_at)
      drive live and halftime phases accurately.
    """
    from app.utils.container_presentation import present_sections

    # 1. Undated scheduled game beside a recent final
    undated_sections, _ = present_sections(
        [
            {"type": "event", "id": 1, "container_id": 1, "class": "games"},
            {"type": "event", "id": 2, "container_id": 1, "class": "games"},
        ],
        event_cards={
            1: {
                "id": 1,
                "status": "completed",
                "home_score": 24,
                "away_score": 17,
                "completed_at": FRESH_ISO,
                "hero_probability_source": "settled",
                "hero_settled_result": "home",
                "hero_probability": 1.0,
            },
            2: {
                "id": 2,
                "status": "scheduled",
                "hero_probability": 0.55,
            },
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    u_ranked, u_comm = build_hub_story_stack(_hub("Mixed Slate", undated_sections), now=FIXED_NOW)
    assert u_ranked["phase"] == "pre_event"
    assert u_comm["status"] == "withheld"
    assert u_comm["withheld_reason"] == "missing_timestamp"
    assert u_comm["as_of"] is None
    assert u_ranked["modules"] == []
    assert {"kind": "pre_game_outlook", "title": "Upcoming Matchups", "reason": "stale"} in u_ranked["withheld_modules"]

    # 2. Stale scheduled game (nested current_odds.captured_at) beside a recent final
    stale_sections, _ = present_sections(
        [
            {"type": "event", "id": 1, "container_id": 1, "class": "games"},
            {"type": "event", "id": 2, "container_id": 1, "class": "games"},
        ],
        event_cards={
            1: {
                "id": 1,
                "status": "completed",
                "home_score": 24,
                "away_score": 17,
                "completed_at": FRESH_ISO,
                "hero_probability_source": "settled",
                "hero_settled_result": "home",
                "hero_probability": 1.0,
            },
            2: {
                "id": 2,
                "status": "scheduled",
                "hero_probability": 0.55,
                "current_odds": {"captured_at": AGED_ISO},
            },
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    s_ranked, s_comm = build_hub_story_stack(_hub("Mixed Slate", stale_sections), now=FIXED_NOW)
    assert s_ranked["phase"] == "pre_event"
    assert s_comm["status"] == "withheld"
    assert s_comm["withheld_reason"] == "stale_quote"
    assert s_comm["as_of"] == AGED_ISO
    assert s_ranked["modules"] == []
    assert {"kind": "pre_game_outlook", "title": "Upcoming Matchups", "reason": "stale"} in s_ranked["withheld_modules"]

    # 3. Fresh live game (nested espn.period + win_probability_sources.*.updated_at) beside an undated scheduled game
    live_mixed_sections, _ = present_sections(
        [
            {"type": "event", "id": 3, "container_id": 1, "class": "games"},
            {"type": "event", "id": 4, "container_id": 1, "class": "games"},
        ],
        event_cards={
            3: {
                "id": 3,
                "status": "live",
                "espn": {"period": "Q4", "game_clock": "02:11"},
                "hero_probability": 0.80,
                "win_probability_sources": {"kalshi": {"value": 0.80, "updated_at": FRESH_ISO}},
            },
            4: {
                "id": 4,
                "status": "scheduled",
                "hero_probability": 0.50,
            },
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    lm_ranked, lm_comm = build_hub_story_stack(_hub("Live Slate", live_mixed_sections), now=FIXED_NOW)
    assert lm_ranked["phase"] == "in_play"
    assert lm_comm["status"] == "ready"
    assert lm_comm["as_of"] == FRESH_ISO
    # Undated scheduled game's 50% must NOT be counted as a close watch entry or upcoming module.
    assert "between 35% and 65%" not in " ".join(ln["text"] for ln in lm_comm["lines"])
    assert "Highest displayed probability: 80%." in " ".join(ln["text"] for ln in lm_comm["lines"])
    assert "live_swing" in [m["kind"] for m in lm_ranked["modules"]]
    assert "pre_game_outlook" not in [m["kind"] for m in lm_ranked["modules"]]
    assert "threshold_sweat" not in [m["kind"] for m in lm_ranked["modules"]]
    assert {"kind": "pre_game_outlook", "title": "Upcoming Matchups", "reason": "stale"} in lm_ranked["withheld_modules"]

    # 4. Fresh halftime game (nested espn.period + current_odds.captured_at)
    half_sections, _ = present_sections(
        [{"type": "event", "id": 5, "container_id": 1, "class": "games"}],
        event_cards={
            5: {
                "id": 5,
                "status": "live",
                "espn": {"period": "Halftime", "game_clock": "00:00"},
                "hero_probability": 0.52,
                "current_odds": {"captured_at": FRESH_ISO},
            }
        },
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    h_ranked, h_comm = build_hub_story_stack(_hub("Halftime Hub", half_sections), now=FIXED_NOW)
    assert h_ranked["phase"] == "intermission"
    assert h_comm["status"] == "ready"
    assert h_comm["as_of"] == FRESH_ISO
    assert "Intermission: 1 active event paused in Halftime Hub." in h_comm["lines"][0]["text"]
    assert "live_swing" in [m["kind"] for m in h_ranked["modules"]]
    assert "threshold_sweat" in [m["kind"] for m in h_ranked["modules"]]
    _assert_clean_copy(h_ranked, h_comm)
