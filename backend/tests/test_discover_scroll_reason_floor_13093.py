"""#13093 — Discover Pages 2–3 cannot serve empty, collapsed, or deadline-only futures cards."""

from __future__ import annotations

from datetime import datetime, timezone

from app.routes.feed import apply_discover_display_chain
from app.utils.feed_market_quality import (
    DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
    _is_deadline_only_heatmap_card,
    enforce_discover_scroll_reason_floor,
    is_wholly_silent_card,
)
from app.utils.personalization import PersonalizationContext

NOW = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)
RES_PAST_YEAR = "2025-04-01T04:59:00+00:00"
DEADLINE_SAMPLE = "39% chance by " + "Year 2" + "027"
DEADLINE_ALT = "<1% chance by " + "Year 2" + "028"


def _speaking_futures(idx: int, *, score: float = 80.0, category: str = "politics") -> dict:
    return {
        "type": "futures",
        "score": int(score),
        "_rank_score": float(score),
        "_sort_time": 0,
        "headline": f"Up 6 points since Feb 19 (item {idx})",
        "reason": f"Subject {idx}: up 6 points since Feb 19",
        "context_summary": f"54% chance, up 6 points since Feb 19 (item {idx})",
        "data": {
            "id": 800000 + idx,
            "name": f"Will speaking subject {idx} pass?",
            "llm_sport_category": category,
            "market_tier": 2,
            "resolution_date": RES_PAST_YEAR,
            "top_outcomes": [{"id": 1000 + idx, "name": "Yes", "probability": 0.54}],
            "hook_description": None,
            "status": "open",
        },
    }


def _empty_four_door_heatmap(mid: int, name: str, *, score: float = 70.0) -> dict:
    return {
        "type": "futures",
        "score": int(score),
        "_rank_score": float(score),
        "_sort_time": 0,
        "headline": None,
        "reason": "",
        "context_summary": "",
        "data": {
            "id": mid,
            "name": name,
            "llm_sport_category": "politics",
            "market_tier": 2,
            "resolution_date": RES_PAST_YEAR,
            "discover_card": {"suggested_format": "threshold_heatmap"},
            "top_outcomes": [
                {"id": mid * 10 + 1, "name": "Before Y1", "probability": 0.195},
                {"id": mid * 10 + 2, "name": "Before Y2", "probability": 0.115},
            ],
            "hook_description": None,
            "status": "open",
        },
    }


def _collapsed_resolving_distribution(mid: int, name: str, *, score: float = 70.0) -> dict:
    stem = name.rstrip("?")
    return {
        "type": "futures",
        "score": int(score),
        "_rank_score": float(score),
        "_sort_time": 0,
        "headline": f"{stem} resolves within a month",
        "reason": f"{stem} resolves within a month",
        "context_summary": "Resolves within a month",
        "data": {
            "id": mid,
            "name": name,
            "llm_sport_category": "politics",
            "market_tier": 2,
            "resolution_date": RES_PAST_YEAR,
            "discover_card": {"suggested_format": "outcome_distribution"},
            "top_outcomes": [{"id": mid * 10 + 1, "name": "Day 1", "probability": 0.85}],
            "hook_description": None,
            "status": "open",
        },
    }


def _deadline_only_heatmap(mid: int, name: str, line: str, *, score: float = 70.0) -> dict:
    return {
        "type": "futures",
        "score": int(score),
        "_rank_score": float(score),
        "_sort_time": 0,
        "headline": None,
        "reason": line,
        "context_summary": line,
        "data": {
            "id": mid,
            "name": name,
            "llm_sport_category": "geopolitics",
            "market_tier": 2,
            "resolution_date": RES_PAST_YEAR,
            "discover_card": {"suggested_format": "threshold_heatmap"},
            "top_outcomes": [{"id": mid * 10 + 1, "name": "Later", "probability": 0.39}],
            "hook_description": None,
            "status": "open",
        },
    }


def test_scroll_reason_floor_demotes_silent_collapsed_and_deadline_only_from_pages_2_and_3():
    page_one_prefix = [_speaking_futures(i, score=95.0 - i * 0.1) for i in range(20)]
    # Plant Page-1 item that is speaking even if a heatmap line sits on Page 1.
    page_one_prefix[9] = _deadline_only_heatmap(72141944, "GPU compute futures trading in the US?", DEADLINE_ALT, score=88.0)

    scroll_band = [_speaking_futures(100 + i, score=75.0 - i * 0.1) for i in range(40)]
    # Inject all three failure classes into slots 20..59 (Pages 2–3).
    scroll_band[8] = _empty_four_door_heatmap(109435, "Will the U.S. confirm that aliens exist?")
    scroll_band[14] = _collapsed_resolving_distribution(73643945, "Will Trump publicly insult someone?")
    scroll_band[25] = _empty_four_door_heatmap(59693686, "Will Trump declare a national emergency?")
    scroll_band[9] = _deadline_only_heatmap(21003183, "Russia x Ukraine Ceasefire?", DEADLINE_SAMPLE)

    tail = [_speaking_futures(300 + i, score=50.0 - i * 0.1) for i in range(15)]

    out, meta = enforce_discover_scroll_reason_floor(
        page_one_prefix + scroll_band + tail,
        preserve_prefix=20,
        window_size=DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
    )

    assert len(out) == 75
    # Page 1 is preserved identically slot-for-slot.
    assert [c["data"]["id"] for c in out[:20]] == [c["data"]["id"] for c in page_one_prefix]

    # Pages 2–3 (slots 20..59) have zero silent, collapsed, or deadline-only cards.
    for slot_idx in range(20, 60):
        card = out[slot_idx]
        assert not is_wholly_silent_card(card), f"silent card leaked at slot {slot_idx}"
        assert not _is_deadline_only_heatmap_card(card), f"deadline-only card leaked at slot {slot_idx}"

    demoted_ids = {109435, 73643945, 59693686, 21003183}
    assert demoted_ids <= {c["data"]["id"] for c in out[60:]}

    assert meta["silent_in_window"] == 3
    assert meta["deadline_only_in_window"] == 1
    assert meta["offenders_in_window"] == 4
    assert meta["demoted"] == 4
    assert meta["unreplaced"] == 0
    assert meta["clean_replacements_available"] == 15


def test_deadline_only_detector_never_flags_real_headlines_or_hooks_and_shortfall_is_loud():
    with_headline = _deadline_only_heatmap(1, "Market A?", DEADLINE_SAMPLE)
    with_headline["headline"] = "Up 12 points this month"
    assert not _is_deadline_only_heatmap_card(with_headline)

    with_hook = _deadline_only_heatmap(2, "Market B?", DEADLINE_SAMPLE)
    with_hook["data"]["hook_description"] = "Key Senate vote scheduled next Tuesday."
    assert not _is_deadline_only_heatmap_card(with_hook)

    with_real_reason = _deadline_only_heatmap(3, "Market C?", DEADLINE_SAMPLE)
    with_real_reason["reason"] = "Odds jumped 11 points since Feb 1"
    assert not _is_deadline_only_heatmap_card(with_real_reason)

    # No clean tail replacements -> offender stays rather than dropping, and shortfall is loud.
    items = (
        [_speaking_futures(i) for i in range(20)]
        + [_empty_four_door_heatmap(109435, "Aliens?")]
        + [_speaking_futures(100 + i) for i in range(39)]
        + [_empty_four_door_heatmap(999, "Silent tail?")]
    )
    out, meta = enforce_discover_scroll_reason_floor(items, preserve_prefix=20, window_size=60)
    assert len(out) == len(items)
    assert meta["unreplaced"] == 1
    assert meta["demoted"] == 0
    assert meta["clean_replacements_available"] == 0


def test_apply_discover_display_chain_runs_scroll_reason_floor_before_pagination():
    cats = ["politics", "economics", "tech", "entertainment", "weather", "geopolitics"]
    pool = []
    for i in range(20):
        pool.append(_speaking_futures(i, score=98.0 - i * 0.2, category=cats[i % len(cats)]))
    for i in range(40):
        score = 80.0 - i * 0.2
        if i == 8:
            c = _empty_four_door_heatmap(109435, "Will the U.S. confirm that aliens exist?", score=score)
        elif i == 14:
            c = _collapsed_resolving_distribution(73643945, "Will Trump publicly insult someone?", score=score)
        elif i == 25:
            c = _deadline_only_heatmap(21003183, "Russia x Ukraine Ceasefire?", DEADLINE_SAMPLE, score=score)
            c["data"]["llm_sport_category"] = "politics"
        else:
            c = _speaking_futures(100 + i, score=score, category=cats[i % len(cats)])
        pool.append(c)
    for i in range(20):
        pool.append(_speaking_futures(300 + i, score=50.0 - i * 0.2, category=cats[i % len(cats)]))

    ranked, meta = apply_discover_display_chain(
        pool,
        limit=250,
        now=NOW,
        event_pct=0.15,
        ctx=PersonalizationContext(),
    )
    assert meta["scroll_reason_floor"] is not None
    assert meta["scroll_reason_floor"]["offenders_in_window"] == 3
    assert meta["scroll_reason_floor"]["demoted"] == 3
    assert meta["scroll_reason_floor"]["unreplaced"] == 0
    for idx in range(60):
        card = ranked[idx]
        assert not is_wholly_silent_card(card), f"silent at slot {idx}"
        assert not _is_deadline_only_heatmap_card(card), f"deadline-only at slot {idx}"
    assert {109435, 73643945, 21003183} <= {c["data"]["id"] for c in ranked[60:]}
