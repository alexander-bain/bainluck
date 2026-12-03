"""Tests for the guarded 6-topic served Discover mix candidate (#14083, 171: A)."""

from __future__ import annotations

import os
from unittest.mock import patch

from app.routes.feed import PersonalizationContext, apply_discover_display_chain
from app.utils.discover_six_topic_mix import (
    balance_served_six_topic_mix,
    is_ruled_down_for_promotion,
)
from app.utils.feed_quality_debug import served_six_topic_mix


def _futures(fid: int, name: str, category: str, *, score: int = 80, story_key: str | None = None) -> dict:
    data: dict = {
        "id": fid,
        "name": name,
        "llm_sport_category": category,
        "status": "open",
        "top_outcomes": [{"name": "Yes", "probability": 0.5}],
    }
    if story_key:
        data["story_key"] = story_key
    return {"type": "futures", "score": score, "headline": f"{name} headline", "reason": "Up 5 points today", "data": data}


def _bundle(bid: str, title: str, *, kicker: str = "", score: int = 85, members: list[dict] | None = None) -> dict:
    return {
        "type": "bundle",
        "score": score,
        "headline": title,
        "data": {
            "id": bid,
            "title": title,
            "roundup": {"kicker": kicker} if kicker else {},
            "items": members or [],
        },
    }


def _event(eid: int, home: str, away: str, *, score: int = 75) -> dict:
    return {
        "type": "event",
        "score": score,
        "headline": f"{away} at {home}",
        "reason": "Starts tonight",
        "data": {"id": eid, "home_team": home, "away_team": away, "sport_name": "NBA"},
    }


def test_preserves_multiset_scores_and_protected_prefix() -> None:
    items = (
        [_event(1, "Celtics", "Knicks", score=99)]  # slot 1 (protected_prefix=1)
        + [_futures(10 + i, f"Prime Minister race {i}", "politics", score=90 - i) for i in range(6)]
        + [_futures(20 + i, f"Best Picture Oscar race {i}", "entertainment", score=80 - i) for i in range(5)]
        + [_event(30 + i, f"Home{i}", f"Away{i}", score=75 - i) for i in range(3)]
        + [_futures(40 + i, f"AI model frontier {i}", "tech", score=70 - i) for i in range(3)]
        + [_futures(50 + i, f"US Treasury yield {i}", "economics", score=65 - i) for i in range(2)]
        + [
            _bundle("roundup:machinery-long-shots", "Odd long shot 1", kicker="Odd · Long shots", score=60),
            _futures(60, "Will aliens be confirmed before 2027?", "odd", score=58),
            _futures(61, "Will Bigfoot be found by 2027?", "odd", score=56),
        ]
    )
    scores_before = {id(it): it["score"] for it in items}

    reordered = balance_served_six_topic_mix(items, top_n=20, protected_prefix=1)

    assert len(reordered) == len(items)
    assert [id(it) for it in sorted(reordered, key=id)] == [id(it) for it in sorted(items, key=id)]
    assert all(it["score"] == scores_before[id(it)] for it in reordered)
    assert reordered[0] is items[0]

    before_mix = served_six_topic_mix(items, top_n=20)
    after_mix = served_six_topic_mix(reordered, top_n=20)
    assert after_mix["l1_distance"] < before_mix["l1_distance"]
    assert after_mix["counts"]["odd"] > before_mix["counts"]["odd"]
    assert after_mix["counts"]["politics_world"] < before_mix["counts"]["politics_world"]


def test_refuses_to_promote_ruled_down_nov24_and_408a_cards() -> None:
    ruled_down_candidates = [
        _futures(901, "How high will NVIDIA (NVDA) close on December 31?", "tech", score=79),
        _futures(902, "Will Micron hit $600 before year end?", "tech", score=78),
        _futures(903, "Reserve Bank of New Zealand decision in December?", "economics", score=77),
        _futures(904, "Bank of Canada Decision in December", "economics", score=76),
        _futures(905, "Brazil GDP Growth in Q3 2026", "economics", score=75),
        _futures(906, "James Madison advances to the Sun Belt Championship Game", "football", score=74),
        _futures(907, "Houthis enter Aden by December 31", "geopolitics", score=73),
        _bundle("roundup:tomorrows-highs", "Where tomorrow's high is least certain", kicker="Odd · Weather", score=72),
        # Also blocked if a bundle wraps a ruled-down member:
        _bundle(
            "roundup:bad-member",
            "Tech movers",
            kicker="Tech · Stocks",
            score=71,
            members=[_futures(908, "Will Micron hit $600?", "tech")],
        ),
    ]
    for cand in ruled_down_candidates:
        assert is_ruled_down_for_promotion(cand) is True

    clean_odd = _futures(950, "Will aliens be confirmed in 2026?", "odd", score=60)
    assert is_ruled_down_for_promotion(clean_odd) is False

    # Construct an opening 20 heavily over on politics_world (slots 2..6), with ruled-down cards
    # sitting immediately at slots 21..29 ahead of one clean odd card at slot 30.
    deck = (
        [_event(1, "Celtics", "Knicks")]
        + [_futures(10 + i, f"Prime Minister race {i}", "politics") for i in range(6)]
        + [_futures(20 + i, f"Best Picture {i}", "entertainment") for i in range(5)]
        + [_event(30 + i, f"Home{i}", f"Away{i}") for i in range(3)]
        + [_futures(40 + i, f"AI frontier {i}", "tech") for i in range(3)]
        + [_futures(50 + i, f"US inflation {i}", "economics") for i in range(2)]
        + ruled_down_candidates
        + [clean_odd]
    )
    reordered = balance_served_six_topic_mix(deck, top_n=20, protected_prefix=1)
    top20_names = {
        (it["data"].get("name") or it["data"].get("title") or "")
        for it in reordered[:20]
    }
    for bad in ruled_down_candidates:
        bad_name = bad["data"].get("name") or bad["data"].get("title")
        assert bad_name not in top20_names
    assert "Will aliens be confirmed in 2026?" in top20_names


def test_never_promotes_politics_world_or_money_even_when_under_target() -> None:
    # 0 politics_world and 0 money in top 20; excess tech_business should NOT pull politics/money up.
    deck = (
        [_event(1, "Celtics", "Knicks")]
        + [_futures(10 + i, f"Best Picture {i}", "entertainment") for i in range(6)]
        + [_event(20 + i, f"Home{i}", f"Away{i}") for i in range(4)]
        + [_futures(30 + i, f"AI model {i}", "tech") for i in range(6)]
        + [_futures(40 + i, f"Alien discovery {i}", "odd") for i in range(3)]
        + [_futures(901, "Gambia Presidential Election Winner", "politics")]
        + [_futures(902, "US GDP growth Q4", "economics")]
    )
    reordered = balance_served_six_topic_mix(deck, top_n=20, protected_prefix=1)
    assert reordered[:20] == deck[:20]


def test_default_candidate_flag_off_leaves_display_chain_identical() -> None:
    pool = (
        [_futures(10 + i, f"Prime Minister {i}", "politics", score=95 - i) for i in range(8)]
        + [_futures(20 + i, f"Best Picture {i}", "entertainment", score=85 - i) for i in range(8)]
        + [_futures(30 + i, f"Aliens confirmed {i}", "odd", score=60 - i) for i in range(8)]
    )
    ctx = PersonalizationContext()
    with patch.dict(os.environ, {"DISCOVER_SIX_TOPIC_MIX_CANDIDATE": "0"}, clear=False):
        off_items, _ = apply_discover_display_chain(list(pool), limit=20, ctx=ctx, event_pct=0.05)
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("DISCOVER_SIX_TOPIC_MIX_CANDIDATE", None)
        unset_items, _ = apply_discover_display_chain(list(pool), limit=20, ctx=ctx, event_pct=0.05)
    assert [it["data"]["id"] for it in off_items] == [it["data"]["id"] for it in unset_items]
