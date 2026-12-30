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
    assert comm["source_label"] == "Combined probabilities"
    assert comm["lines"][0]["text"] == "Live: 1 live event and 1 upcoming in NFL Week 12."
    assert "between 35% and 65% probability" in comm["lines"][1]["text"]
    kinds = [m["kind"] for m in ranked["modules"]]
    assert "live_swing" in kinds
    assert "threshold_sweat" in kinds
    assert "cross_event_ripple" in kinds
    assert "series_picture" in kinds
    _assert_clean_copy(ranked, comm)


def test_valid_prob_explicit_numeric_guard_preserves_zero():
    """#16949: explicit math.isfinite guard preserves 0.0/1.0 and rejects NaN, inf, bool, and out-of-range."""
    from app.utils.hub_story_composer import _valid_prob

    assert _valid_prob(0.0) == 0.0
    assert _valid_prob(0) == 0.0
    assert _valid_prob(1.0) == 1.0
    assert _valid_prob(1) == 1.0
    assert _valid_prob(0.42) == 0.42
    assert _valid_prob(float("nan")) is None
    assert _valid_prob(float("inf")) is None
    assert _valid_prob(float("-inf")) is None
    assert _valid_prob(True) is None
    assert _valid_prob(False) is None
    assert _valid_prob(-0.01) is None
    assert _valid_prob(1.01) is None
    assert _valid_prob("0.5") is None
    assert _valid_prob(None) is None


def test_hub_story_keeps_live_and_suspended_counts_separate():
    """#16949: removing unused active_events leaves live/suspended counts and ranking intact in both orders."""
    live_ev = {
        "type": "event",
        "item": {
            "status": "live",
            "period": "Q2",
            "hero_probability": 0.54,
            "hero_probability_observed_at": FRESH_ISO,
        },
    }
    susp_ev = {
        "type": "event",
        "item": {
            "status": "suspended",
            "period": "Q1",
            "hero_probability": 0.48,
            "hero_probability_observed_at": FRESH_ISO,
        },
    }
    results = []
    for members in ([live_ev, susp_ev], [susp_ev, live_ev]):
        ranked, comm = build_hub_story_stack(
            _hub("NCAAF Slate", [{"members": members}]),
            now=FIXED_NOW,
        )
        assert ranked["phase"] == "in_play"
        assert comm["status"] == "ready"
        assert "1 live event" in comm["lines"][0]["text"]
        assert "1 delayed" in comm["lines"][0]["text"]
        results.append((ranked, comm))
    assert results[0] == results[1]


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


def test_published_market_top_outcomes_and_mixed_live_suspended_counts():
    """Checker #8184731932 & Coordinator #8184813795:
    1. Real `_format_futures_for_search` output emits `top_outcomes` + `outcome_count`
       (not `outcomes`): open 52/48 2-option market counts close-watch split,
       complete verified resolved board emits Final Recap, and incomplete/ungraded
       boards withhold as `unverified_result`.
    2. 1 fresh live game + 1 undated suspended game reports `1 live event` and
       `1 delayed` in either order (never `2 live events`); suspended alone says `Delayed`.
    """
    from types import SimpleNamespace

    from app.routes.events import _format_futures_for_search
    from app.utils.container_presentation import present_sections

    def _mk_market(status: str, outcomes: list[SimpleNamespace]):
        return SimpleNamespace(
            id=501,
            external_id="TEST-501",
            name="Will Team A win the division?",
            sport=SimpleNamespace(key="football_nfl", name="NFL"),
            category="sports",
            llm_sport_category="football",
            market_tier=1,
            market_type="duel",
            status=status,
            source="kalshi",
            resolution_date=FIXED_NOW + timedelta(days=7),
            updated_at=FIXED_NOW - timedelta(minutes=5),
            mutually_exclusive=True,
            outcomes=outcomes,
            market_metadata={},
            llm_gender=None,
            llm_level=None,
            llm_league="NFL",
            description=None,
            volume=1000,
            volume_24h=100,
            liquidity=500.0,
            open_interest=200,
            settled_at=FIXED_NOW - timedelta(minutes=5) if status == "resolved" else None,
        )

    # (a) Fresh 52/48 2-option open market via real _format_futures_for_search + present_sections
    open_mkt = _mk_market(
        "open",
        [
            SimpleNamespace(
                id=1, external_id="TEST-501-YES", name="Yes", current_probability=0.52, current_american_odds=-108,
                probability_change_24h=0.02, is_winner=False, resolution_source=None,
                last_updated=FIXED_NOW - timedelta(minutes=5), price_changed_at=FIXED_NOW - timedelta(minutes=5),
                volume=500, current_yes_bid=0.51, current_yes_ask=0.53, rank=1,
            ),
            SimpleNamespace(
                id=2, external_id="TEST-501-NO", name="No", current_probability=0.48, current_american_odds=108,
                probability_change_24h=-0.02, is_winner=False, resolution_source=None,
                last_updated=FIXED_NOW - timedelta(minutes=5), price_changed_at=FIXED_NOW - timedelta(minutes=5),
                volume=500, current_yes_bid=0.47, current_yes_ask=0.49, rank=2,
            ),
        ],
    )
    open_card = _format_futures_for_search(open_mkt, set())
    assert "top_outcomes" in open_card and "outcomes" not in open_card
    open_sections, _ = present_sections(
        [{"type": "market", "id": 501, "container_id": 1, "class": "futures"}],
        event_cards={},
        market_cards={501: open_card},
        market_event_ids={501: None},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    o_ranked, o_comm = build_hub_story_stack(_hub("Division Hub", open_sections), now=FIXED_NOW)
    assert o_ranked["phase"] == "pre_event"
    assert o_comm["status"] == "ready"
    assert o_comm["source_label"] == "Combined probabilities"
    assert "1 entry currently between 35% and 65% probability." in " ".join(ln["text"] for ln in o_comm["lines"])

    # (b) Complete resolved 2-option board with verified winner flags -> Final Recap emitted
    res_mkt = _mk_market(
        "resolved",
        [
            SimpleNamespace(
                id=1, external_id="TEST-501-YES", name="Yes", current_probability=1.0, current_american_odds=None,
                probability_change_24h=0.48, is_winner=True, resolution_source="api_settlement",
                last_updated=FIXED_NOW - timedelta(minutes=5), price_changed_at=FIXED_NOW - timedelta(minutes=5),
                volume=500, current_yes_bid=None, current_yes_ask=None, rank=1,
            ),
            SimpleNamespace(
                id=2, external_id="TEST-501-NO", name="No", current_probability=0.0, current_american_odds=None,
                probability_change_24h=-0.48, is_winner=False, resolution_source="api_settlement",
                last_updated=FIXED_NOW - timedelta(minutes=5), price_changed_at=FIXED_NOW - timedelta(minutes=5),
                volume=500, current_yes_bid=None, current_yes_ask=None, rank=2,
            ),
        ],
    )
    res_card = _format_futures_for_search(res_mkt, set())
    res_sections, _ = present_sections(
        [{"type": "market", "id": 501, "container_id": 1, "class": "futures"}],
        event_cards={},
        market_cards={501: res_card},
        market_event_ids={501: None},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    r_ranked, r_comm = build_hub_story_stack(_hub("Division Hub", res_sections), now=FIXED_NOW)
    assert r_ranked["phase"] == "settled"
    assert r_comm["status"] == "ready"
    assert [m["kind"] for m in r_ranked["modules"]] == ["final_recap"]

    # (c) Ungraded & truncated board controls -> withheld as unverified_result
    ungraded_card = {
        **res_card,
        "top_outcomes": [
            {"name": "Yes", "probability": 1.0, "is_winner": True, "resolution_source": "api_settlement"},
            {"name": "No", "probability": 0.0, "is_winner": False, "resolution_source": None},
        ],
        "outcome_count": 2,
    }
    truncated_card = {**res_card, "outcome_count": 6}
    for bad_card in (ungraded_card, truncated_card):
        bad_sections, _ = present_sections(
            [{"type": "market", "id": 501, "container_id": 1, "class": "futures"}],
            event_cards={},
            market_cards={501: bad_card},
            market_event_ids={501: None},
            failed={},
            order_classes=lambda present: sorted(present),
            unclassified="unclassified",
        )
        b_ranked, b_comm = build_hub_story_stack(_hub("Division Hub", bad_sections), now=FIXED_NOW)
        assert b_ranked["phase"] == "settled"
        assert b_comm["status"] == "withheld"
        assert b_comm["withheld_reason"] == "unverified_result"
        assert "final_recap" not in [m["kind"] for m in b_ranked["modules"]]

    # (d) 1 fresh live game (58%) + 1 undated suspended game in BOTH orders
    live_card = {
        "id": 10,
        "status": "live",
        "espn": {"period": "Q3", "game_clock": "05:10"},
        "hero_probability": 0.58,
        "current_odds": {"captured_at": (FIXED_NOW - timedelta(minutes=1)).isoformat()},
    }
    susp_card = {
        "id": 11,
        "status": "suspended",
        "hero_probability": 0.50,
    }
    for order in ([10, 11], [11, 10]):
        mix_sections, _ = present_sections(
            [{"type": "event", "id": eid, "container_id": 1, "class": "games"} for eid in order],
            event_cards={10: live_card, 11: susp_card},
            market_cards={},
            market_event_ids={},
            failed={},
            order_classes=lambda present: sorted(present),
            unclassified="unclassified",
        )
        m_ranked, m_comm = build_hub_story_stack(_hub("Sunday Slate", mix_sections), now=FIXED_NOW)
        assert m_ranked["phase"] == "in_play"
        assert m_comm["status"] == "ready"
        headline = m_comm["lines"][0]
        assert "1 live event" in headline["text"]
        assert "2 live events" not in headline["text"]
        assert "1 delayed" in headline["text"]
        assert headline["metrics"]["live_count"] == 1
        assert headline["metrics"]["delayed_count"] == 1
        live_mod = next(m for m in m_ranked["modules"] if m["kind"] == "live_swing")
        assert live_mod["item_count"] == 1

    # Suspended alone -> Delayed
    only_susp_sections, _ = present_sections(
        [{"type": "event", "id": 11, "container_id": 1, "class": "games"}],
        event_cards={11: {**susp_card, "current_odds": {"captured_at": FRESH_ISO}}},
        market_cards={},
        market_event_ids={},
        failed={},
        order_classes=lambda present: sorted(present),
        unclassified="unclassified",
    )
    d_ranked, d_comm = build_hub_story_stack(_hub("Sunday Slate", only_susp_sections), now=FIXED_NOW)
    assert d_ranked["phase"] == "delayed"
    assert d_comm["status"] == "ready"
    assert d_comm["lines"][0]["text"] == "Delayed: 1 delayed event in Sunday Slate."


def test_withholds_when_any_contributing_probability_source_is_undated():
    """Checker #8185504119:
    When `kalshi` is 0.68 (1 min ago) and `espn` is undated (either formatted dict
    without `updated_at` or raw legacy number 0.58), the card blends to 58% but
    `_card_observed_at` must return None so the hub withholds as `missing_timestamp`
    rather than reporting `ready` with 1 close game (matching `require_complete=True`).
    """
    from app.utils.container_presentation import present_sections

    one_min_ago = (FIXED_NOW - timedelta(minutes=1)).isoformat()

    def _run(sources: dict):
        sections, _ = present_sections(
            [{"type": "event", "id": 77, "container_id": 1, "class": "games"}],
            event_cards={
                77: {
                    "id": 77,
                    "status": "scheduled",
                    "hero_probability": 0.58,
                    "win_probability_sources": sources,
                }
            },
            market_cards={},
            market_event_ids={},
            failed={},
            order_classes=lambda present: sorted(present),
            unclassified="unclassified",
        )
        return build_hub_story_stack(_hub("Mixed Source Hub", sections), now=FIXED_NOW)

    # Mixed: kalshi fresh (0.68) + espn undated dict (0.58)
    m_ranked, m_comm = _run(
        {
            "kalshi": {"value": 0.68, "updated_at": one_min_ago},
            "espn": {"value": 0.58},
        }
    )
    assert m_ranked["phase"] == "pre_event"
    assert m_comm["status"] == "withheld"
    assert m_comm["withheld_reason"] == "missing_timestamp"
    assert m_comm["as_of"] is None
    assert m_ranked["modules"] == []

    # Mixed: kalshi fresh (0.68) + espn raw legacy number (0.58)
    l_ranked, l_comm = _run({"kalshi": {"value": 0.68, "updated_at": one_min_ago}, "espn": 0.58})
    assert l_ranked["phase"] == "pre_event"
    assert l_comm["status"] == "withheld"
    assert l_comm["withheld_reason"] == "missing_timestamp"
    assert l_comm["as_of"] is None
    assert l_ranked["modules"] == []

    # Control: both undated -> withheld
    u_ranked, u_comm = _run({"kalshi": {"value": 0.68}, "espn": {"value": 0.58}})
    assert u_comm["status"] == "withheld"
    assert u_comm["withheld_reason"] == "missing_timestamp"
    assert u_ranked["modules"] == []

    # Control: both fresh -> ready, counts 1 close entry
    f_ranked, f_comm = _run(
        {
            "kalshi": {"value": 0.68, "updated_at": one_min_ago},
            "espn": {"value": 0.58, "updated_at": one_min_ago},
        }
    )
    assert f_comm["status"] == "ready"
    assert f_comm["as_of"] == one_min_ago
    assert "1 entry currently between 35% and 65% probability." in " ".join(
        ln["text"] for ln in f_comm["lines"]
    )
    assert [m["kind"] for m in f_ranked["modules"]] == ["pre_game_outlook"]


def test_win_probability_sources_precede_bookmaker_current_odds_timestamp():
    """Checker #8188301653:
    When a card carries `win_probability_sources`, evaluate its complete-source
    clock BEFORE `current_odds.captured_at`:
    (a) fresh kalshi (0.68) + undated espn (0.58) with fresh bookmaker block (69%, 1m ago)
        -> must withhold (`missing_timestamp`), never borrow the bookmaker timestamp.
    (b) two fresh `win_probability_sources` with an old/stale bookmaker block
        -> must stay `ready` with the fresh source clock.
    """
    from app.utils.container_presentation import present_sections

    one_min_ago = (FIXED_NOW - timedelta(minutes=1)).isoformat()

    def _run_with_books(sources: dict, books_captured_at: str):
        sections, _ = present_sections(
            [{"type": "event", "id": 88, "container_id": 1, "class": "games"}],
            event_cards={
                88: {
                    "id": 88,
                    "status": "scheduled",
                    "hero_probability": 0.58,
                    "win_probability_sources": sources,
                    "current_odds": {
                        "home_probability": 0.69,
                        "away_probability": 0.31,
                        "captured_at": books_captured_at,
                    },
                }
            },
            market_cards={},
            market_event_ids={},
            failed={},
            order_classes=lambda present: sorted(present),
            unclassified="unclassified",
        )
        return build_hub_story_stack(_hub("Bookmaker Clock Hub", sections), now=FIXED_NOW)

    # (a) Undated legacy source + fresh bookmaker block -> must withhold
    w_ranked, w_comm = _run_with_books(
        {"kalshi": {"value": 0.68, "updated_at": one_min_ago}, "espn": 0.58},
        one_min_ago,
    )
    assert w_ranked["phase"] == "pre_event"
    assert w_comm["status"] == "withheld"
    assert w_comm["withheld_reason"] == "missing_timestamp"
    assert w_comm["as_of"] is None
    assert w_ranked["modules"] == []

    # (a2) Stale source + fresh bookmaker block -> must withhold as stale_quote
    s_ranked, s_comm = _run_with_books(
        {
            "kalshi": {"value": 0.68, "updated_at": one_min_ago},
            "espn": {"value": 0.58, "updated_at": AGED_ISO},
        },
        one_min_ago,
    )
    assert s_comm["status"] == "withheld"
    assert s_comm["withheld_reason"] == "stale_quote"
    assert s_comm["as_of"] == AGED_ISO
    assert s_ranked["modules"] == []

    # (b) Two fresh sources + stale bookmaker block -> must stay ready
    r_ranked, r_comm = _run_with_books(
        {
            "kalshi": {"value": 0.68, "updated_at": one_min_ago},
            "espn": {"value": 0.58, "updated_at": one_min_ago},
        },
        AGED_ISO,
    )
    assert r_comm["status"] == "ready"
    assert r_comm["as_of"] == one_min_ago
    assert "1 entry currently between 35% and 65% probability." in " ".join(
        ln["text"] for ln in r_comm["lines"]
    )
    assert [m["kind"] for m in r_ranked["modules"]] == ["pre_game_outlook"]


@pytest.mark.asyncio
async def test_build_published_payload_attaches_story_stack_without_name_error(monkeypatch, caplog):
    """claude[bot] blocker: containers.py must import timezone so _build_published_payload
    never raises NameError inside try/except when calling build_hub_story_stack.
    """
    import logging
    from types import SimpleNamespace

    from app.routes import containers as containers_route
    from app.utils import roundup_containers
    from app.utils.container_corrections import READ_PUBLISHED

    monkeypatch.setattr(containers_route, "datetime", _FrozenDatetime)

    async def _fake_events(*args, **kwargs):
        return (
            {
                101: {
                    "id": 101,
                    "status": "live",
                    "espn": {"period": "Q3", "game_clock": "05:00"},
                    "hero_probability": 0.56,
                    "hero_probability_observed_at": FRESH_ISO,
                }
            },
            {},
        )

    async def _fake_markets(*args, **kwargs):
        return {}, {}, {}

    async def _fake_more_sets(*args, **kwargs):
        return []

    monkeypatch.setattr(containers_route, "_hydrate_event_cards", _fake_events)
    monkeypatch.setattr(containers_route, "_hydrate_market_cards", _fake_markets)
    monkeypatch.setattr(roundup_containers, "select_more_sets", _fake_more_sets)

    published = SimpleNamespace(
        state=READ_PUBLISHED,
        slug="test-hub",
        revision=1,
        reason=None,
        container_id=1,
        header_rows=[
            (1, "league", "Test Hub", "test-hub", None, "active", None, None, None, READ_PUBLISHED)
        ],
        members=[{"type": "event", "id": 101, "container_id": 1, "class": "games"}],
    )

    with caplog.at_level(logging.WARNING):
        result = await containers_route._build_published_payload(
            None, published, include_children=False
        )

    assert "story_ranked_modules" in result
    assert "story_commentary" in result
    assert result["story_commentary"]["status"] == "ready"
    assert result["story_ranked_modules"]["phase"] == "in_play"
    assert not any("hub_story_composer skipped" in rec.getMessage() for rec in caplog.records)


def test_spread_only_bookmaker_clock_never_dates_espn_fallback():
    """Checker #8188739777 / Coordinator #8192162091:
    When a live game has no surviving `win_probability_sources` (empty or live-filtered)
    and falls back to undated `espn.win_probability = 0.58`, a fresh spread-only
    `current_odds.captured_at` (-3.5, zero bookmaker win quotes) must NOT make the
    undated ESPN estimate look fresh. Fresh bookmaker win quotes still stay ready.
    """
    from app.utils.container_presentation import present_sections

    one_min_ago = (FIXED_NOW - timedelta(minutes=1)).isoformat()

    def _run(card: dict):
        sections, _ = present_sections(
            [{"type": "event", "id": 99, "container_id": 1, "class": "games"}],
            event_cards={99: {"id": 99, "status": "live", **card}},
            market_cards={},
            market_event_ids={},
            failed={},
            order_classes=lambda present: sorted(present),
            unclassified="unclassified",
        )
        return build_hub_story_stack(_hub("ESPN Fallback Hub", sections), now=FIXED_NOW)

    spread_only_odds = {
        "captured_at": one_min_ago,
        "home_probability": 0.58,
        "spread": -3.5,
        "bookmaker_count": 0,
    }
    spread_only_books = [
        {"bookmaker": "b1", "home_probability": None, "spread": -3.5, "captured_at": one_min_ago},
        {"bookmaker": "b2", "home_probability": None, "spread": -3.5, "captured_at": one_min_ago},
    ]

    # (a) Empty win_probability_sources + undated ESPN fallback + fresh spread-only block
    for sources_kw in ({"win_probability_sources": {}}, {}):
        ranked, comm = _run(
            {
                "espn": {"period": "Q2", "game_clock": "08:00", "win_probability": 0.58},
                "hero_probability": 0.58,
                "hero_probability_source": "blend",
                "current_odds": spread_only_odds,
                "bookmaker_odds": spread_only_books,
                **sources_kw,
            }
        )
        assert ranked["phase"] == "in_play"
        assert comm["status"] == "withheld"
        assert comm["withheld_reason"] == "missing_timestamp"
        assert comm["as_of"] is None
        assert ranked["modules"] == []

    # (b) Live-filtered old ESPN entry path (no surviving source map) + fresh spread-only block
    f_ranked, f_comm = _run(
        {
            "espn": {"period": "Q2", "game_clock": "08:00", "win_probability": 0.58},
            "hero_probability": 0.58,
            "hero_probability_source": "blend",
            "current_odds": {
                "captured_at": one_min_ago,
                "spread": -3.5,
                "bookmaker_count": 0,
            },
            "bookmaker_odds": spread_only_books,
        }
    )
    assert f_comm["status"] == "withheld"
    assert f_comm["withheld_reason"] == "missing_timestamp"
    assert f_comm["as_of"] is None
    assert f_ranked["modules"] == []

    # (c) Fresh bookmaker win-odds control -> ready with 1 close entry
    for src_kw in ({"hero_probability_source": "sportsbooks"}, {}):
        b_ranked, b_comm = _run(
            {
                "hero_probability": 0.58,
                "current_odds": {
                    "captured_at": one_min_ago,
                    "home_probability": 0.58,
                    "away_probability": 0.42,
                    "spread": -3.5,
                    "bookmaker_count": 2,
                },
                **src_kw,
            }
        )
        assert b_comm["status"] == "ready"
        assert b_comm["as_of"] == one_min_ago
        assert "1 entry currently between 35% and 65% probability." in " ".join(
            ln["text"] for ln in b_comm["lines"]
        )
        assert "live_swing" in [m["kind"] for m in b_ranked["modules"]]
