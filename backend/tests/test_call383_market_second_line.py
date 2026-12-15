"""Guard tests for Call 383 Part 1 (#15876, Ruling 822: A).

Verifies:
1. Every row of Fable's Call 383 Part 1 table on made-up markets (`headline`,
   `context_summary`, and `reason`).
2. A built Discover feed via `_score_futures` has zero second lines that only
   repeat the card (`leads at X%`, `X% chance` alone, `X% chance by <date>`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import feed as feed_route
from app.utils.feed_reasons import (
    compose_binary_card_copy,
    generate_futures_context_summary,
    generate_futures_headline,
    generate_futures_reason,
)
from app.utils.personalization import PersonalizationContext

NOW = datetime(2026, 5, 1, 16, 0, tzinfo=timezone.utc)
FEB_18 = datetime(2026, 2, 18, 12, 0, tzinfo=timezone.utc)

_REPEATS_CARD_PATTERNS = (
    re.compile(r"\bleads\s+at\s+\d+%", re.IGNORECASE),
    re.compile(r"\blead\s+at\s+\d+%", re.IGNORECASE),
    re.compile(r"\bat\s+\d+%\s*$", re.IGNORECASE),
    re.compile(r"^\d+%\s+chance(?:\s+by\b.*)?$", re.IGNORECASE),
    re.compile(r"\(\d+%\)\s+leads\s+", re.IGNORECASE),
)


def _is_card_restatement(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    lower = cleaned.lower()
    if "new favorite" in lower or "resolves within " in lower or "resolving within " in lower:
        # Must not also prepend `<leader> leads at N%;` or `<N>% chance,`
        return bool(
            re.search(r"\bleads?\s+at\s+\d+%", cleaned, re.IGNORECASE)
            or re.match(r"^\d+%\s+chance\b", cleaned, re.IGNORECASE)
        )
    return any(p.search(cleaned) for p in _REPEATS_CARD_PATTERNS)


def _assert_no_slots_repeat_card(*, headline: str, context_summary: str, reason: str) -> None:
    for slot, val in (
        ("headline", headline),
        ("context_summary", context_summary),
        ("reason", reason),
    ):
        assert not _is_card_restatement(val), f"{slot} restated the card: {val!r}"


def test_call383_row1_move_names_the_mover_without_restating_hero_percent():
    # Binary move: mover ("Yes") is named even in headline & context_summary.
    bin_copy = compose_binary_card_copy(
        market_name="Will Silver Lake reach $5B valuation before next year?",
        highlight_reasons=["major_surprise"],
        affirmative_probability=0.64,
        rendered_affirmative_percent=64,
        top_surprise_change=-0.04,
        top_surprise_opened_at=FEB_18,
        now=NOW,
    )
    assert bin_copy.headline == "Yes is down 4 points since Feb 18"
    assert bin_copy.context_summary == "Yes is down 4 points since Feb 18"
    assert "Yes is down 4 points since Feb 18" in bin_copy.reason
    assert "%" not in bin_copy.context_summary
    _assert_no_slots_repeat_card(
        headline=bin_copy.headline,
        context_summary=bin_copy.context_summary,
        reason=bin_copy.reason,
    )

    # Multi-outcome move: mover named, no "; <leader> leads at N%".
    headline = generate_futures_headline(
        market_name="Who wins the Metro Cup?",
        highlight_reasons=["major_movement_24h"],
        leader_name="Harbor City",
        leader_probability=0.44,
        rendered_leader_percent=44,
        top_mover_name="Silver Lake",
        top_mover_change=0.07,
        now=NOW,
    )
    reason = generate_futures_reason(
        market_name="Who wins the Metro Cup?",
        highlight_reasons=["major_movement_24h"],
        leader_name="Harbor City",
        leader_probability=0.44,
        rendered_leader_percent=44,
        top_mover_name="Silver Lake",
        top_mover_change=0.07,
        now=NOW,
    )
    context_summary = generate_futures_context_summary(
        headline=headline,
        market_name="Who wins the Metro Cup?",
        highlight_reasons=["major_movement_24h"],
        leader_name="Harbor City",
        leader_probability=0.44,
        rendered_leader_percent=44,
        top_mover_change=0.07,
        now=NOW,
    )
    assert headline == "Silver Lake up 7 points today"
    assert context_summary == "Silver Lake up 7 points today"
    assert "Silver Lake moved up 7 points today" in reason
    _assert_no_slots_repeat_card(headline=headline, context_summary=context_summary, reason=reason)


def test_call383_row2_bare_leader_and_percent_gets_no_second_line():
    common = dict(
        market_name="Harbor City championship winner?",
        highlight_reasons=["multi_source"],
        leader_name="Harbor City",
        leader_probability=0.44,
        rendered_leader_percent=44,
        rendered_runner_up_percent=23,
        source_count=2,
        now=NOW,
    )
    headline = generate_futures_headline(**common)
    reason = generate_futures_reason(**common)
    context_summary = generate_futures_context_summary(headline=headline, **common)
    assert (headline, context_summary, reason) == ("", "", "")


def test_call383_row3_leader_with_resolving_window_keeps_window_only():
    common = dict(
        market_name="Metro League winner?",
        highlight_reasons=["resolving_soon_30d"],
        leader_name="Harbor City",
        leader_probability=0.89,
        rendered_leader_percent=89,
        rendered_runner_up_percent=4,
        now=NOW,
    )
    headline = generate_futures_headline(**common)
    reason = generate_futures_reason(**common)
    context_summary = generate_futures_context_summary(headline=headline, **common)
    assert headline == "Resolving within a month"
    assert context_summary == "Resolves within a month"
    assert reason == "Metro League winner resolves within a month"
    assert "Harbor City" not in context_summary
    assert "89%" not in context_summary and "89%" not in reason
    _assert_no_slots_repeat_card(headline=headline, context_summary=context_summary, reason=reason)


def test_call383_row4_binary_resolving_window_drops_percent_chance_prefix():
    bin_copy = compose_binary_card_copy(
        market_name="Will Northbridge open before next month?",
        highlight_reasons=["resolving_soon_30d"],
        affirmative_probability=0.26,
        rendered_affirmative_percent=26,
        now=NOW,
    )
    assert bin_copy.headline == "Resolving within a month"
    assert bin_copy.context_summary == "Resolves within a month"
    assert bin_copy.reason == "Will Northbridge open before next month: Resolves within a month"
    assert "26%" not in bin_copy.context_summary
    _assert_no_slots_repeat_card(
        headline=bin_copy.headline,
        context_summary=bin_copy.context_summary,
        reason=bin_copy.reason,
    )


def test_call383_row5_date_leader_deadline_gets_no_second_line():
    common = dict(
        market_name="Northbridge project completion by?",
        highlight_reasons=["major_surprise"],
        leader_name="Next quarter end",
        leader_probability=0.28,
        rendered_leader_percent=28,
        leader_deadline_preposition="by",
        now=NOW,
    )
    headline = generate_futures_headline(**common)
    reason = generate_futures_reason(**common)
    context_summary = generate_futures_context_summary(headline=headline, **common)
    assert (headline, context_summary, reason) == ("", "", "")

    bin_copy = compose_binary_card_copy(
        market_name="Will Northbridge project finish before next quarter?",
        highlight_reasons=[],
        affirmative_probability=0.28,
        rendered_affirmative_percent=28,
        deadline_label="28% chance by next quarter",
        now=NOW,
    )
    assert bin_copy == ("", "", "")


def test_call383_row6_new_favorite_stays():
    common = dict(
        market_name="Who wins the Metro Award?",
        highlight_reasons=["leader_change"],
        leader_name="Mara Quill",
        leader_probability=0.41,
        rendered_leader_percent=41,
        rendered_runner_up_percent=35,
        now=NOW,
    )
    headline = generate_futures_headline(**common)
    reason = generate_futures_reason(**common)
    context_summary = generate_futures_context_summary(headline=headline, **common)
    assert headline == "New favorite: Mara Quill (41%)"
    assert context_summary == "New favorite: Mara Quill (41%)"
    assert reason == "New favorite: Mara Quill (41%) now leads Who wins the Metro Award?"
    _assert_no_slots_repeat_card(headline=headline, context_summary=context_summary, reason=reason)


def test_call383_row7_stationary_no_signal_card_stays_empty():
    bin_copy = compose_binary_card_copy(
        market_name="Will Silver Lake launch a satellite next year?",
        highlight_reasons=[],
        affirmative_probability=0.33,
        rendered_affirmative_percent=33,
        now=NOW,
    )
    assert bin_copy == ("", "", "")


class _Outcome:
    def __init__(
        self,
        id,
        name,
        prob,
        *,
        change_24h=0.0,
        rank=None,
        rank_change_24h=None,
        opening=None,
        opening_captured_at=None,
    ):
        self.id = id
        self.name = name
        self.external_id = None
        self.resolution_source = None
        self.is_winner = None
        self.current_probability = prob
        self.probability_change_24h = change_24h
        self.opening_probability = opening
        self.opening_captured_at = opening_captured_at
        self.rank = rank
        self.rank_change_24h = rank_change_24h
        self.team_id = None
        self.calibration_probability = None
        self.current_yes_bid = None
        self.current_yes_ask = None


class _Market:
    def __init__(self, id, name, *, outcomes, resolving_days=90, opening_days_ago=60):
        self.id = id
        self.name = name
        self.source = "polymarket"
        self.external_id = f"poly-{id}"
        self.sport_id = None
        self.sport = None
        self.category = "politics"
        self.llm_sport_category = "politics"
        self.market_tier = 1
        self.canonical_market_key = f"call383-{id}"
        self.group_id = None
        self.group_type = None
        self.image_url = None
        self.hook_description = None
        self.hook_generated_at = None
        self.hook_leader_at_generation = None
        self.market_metadata = {}
        self.curation_score_adj = 0
        self.volume_24h = 300000
        self.updated_at = NOW
        self.commence_time = NOW - timedelta(days=2)
        self.resolution_date = NOW + timedelta(days=resolving_days)
        self.status = "open"
        self.created_at = NOW - timedelta(days=opening_days_ago)
        self.llm_league = None
        self.llm_gender = None
        self.llm_level = None
        self.outcomes = outcomes


@pytest.mark.asyncio
async def test_built_feed_has_zero_second_lines_that_only_repeat_the_card():
    markets = [
        # Row 1 shape: multi-outcome stationary with 3 outcomes summing to 1.0
        _Market(
            1,
            "Harbor City Council Winner?",
            outcomes=[
                _Outcome(11, "Harbor City", 0.44),
                _Outcome(12, "Silver Lake", 0.31),
                _Outcome(13, "Northbridge", 0.25),
            ],
        ),
        # Row 3 shape: leader + resolving within 30d
        _Market(
            2,
            "Metro Championship Winner?",
            resolving_days=20,
            outcomes=[
                _Outcome(21, "Harbor City", 0.89),
                _Outcome(22, "Silver Lake", 0.06),
                _Outcome(23, "Northbridge", 0.05),
            ],
        ),
        # Row 4 shape: binary resolving within 30d
        _Market(
            3,
            "Will Northbridge Transit open before summer?",
            resolving_days=14,
            outcomes=[
                _Outcome(31, "Yes", 0.26),
                _Outcome(32, "No", 0.74),
            ],
        ),
        # Row 1 shape: binary with dated lifetime move
        _Market(
            4,
            "Will Silver Lake sign the stadium deal?",
            outcomes=[
                _Outcome(41, "Yes", 0.64, opening=0.80, opening_captured_at=FEB_18),
                _Outcome(42, "No", 0.36, opening=0.20, opening_captured_at=FEB_18),
            ],
        ),
        # Row 6 shape: new favorite
        _Market(
            5,
            "Who wins the Metro Award?",
            outcomes=[
                _Outcome(51, "Mara Quill", 0.45, rank=1, rank_change_24h=1),
                _Outcome(52, "Devon Brooks", 0.35, rank=2, rank_change_24h=-1),
                _Outcome(53, "Jordan Cole", 0.20, rank=3),
            ],
        ),
        # Row 7 shape: stationary binary (no move, no resolving window)
        _Market(
            6,
            "Will Oakfield Transit open Terminal B?",
            outcomes=[
                _Outcome(61, "Yes", 0.62),
                _Outcome(62, "No", 0.38),
            ],
        ),
    ]

    db = AsyncMock()

    def _result(*a, **k):
        r = MagicMock()
        scalars = MagicMock()
        scalars.all.return_value = [m.id for m in markets]
        unique = MagicMock()
        unique.all.return_value = markets
        scalars.unique.return_value = unique
        r.scalars.return_value = scalars
        r.unique.return_value = unique
        r.all.return_value = []
        r.__iter__ = lambda self: iter([])
        return r

    db.execute = AsyncMock(side_effect=_result)

    with (
        patch("app.routes.feed._external_curator_recall_market_ids", new=AsyncMock(return_value=[])),
        patch(
            "app.routes.feed._get_canonical_source_counts",
            new=AsyncMock(return_value={m.canonical_market_key: 2 for m in markets}),
        ),
        patch(
            "app.tasks.redis_state.get_async_redis_client",
            side_effect=Exception("no redis in test"),
        ),
    ):
        items = await feed_route._score_futures(db, NOW, None, PersonalizationContext())

    futures = [i for i in items if i["type"] == "futures"]
    assert len(futures) >= 5, f"expected at least 5 served futures cards, got {len(futures)}"
    # Stationary cards (market 1 & market 6 if served) must produce empty second lines.
    by_id = {f["data"]["id"]: f for f in futures}
    if 1 in by_id:
        assert (by_id[1].get("context_summary") or "") == ""
    assert (by_id[2].get("context_summary") or "") == "Resolves within a month"
    assert (by_id[3].get("context_summary") or "") == "Resolves within a month"
    assert (by_id[4].get("context_summary") or "") == "Yes is down 16 points since Feb 18"
    assert (by_id[5].get("context_summary") or "") == "New favorite: Mara Quill (45%)"

    repeating = []
    for item in futures:
        second_line = (
            (item.get("context_summary") or "").strip()
            or (item.get("headline") or "").strip()
            or (item.get("reason") or "").strip()
        )
        for slot in ("context_summary", "headline", "reason"):
            val = (item.get(slot) or "").strip()
            if _is_card_restatement(val):
                repeating.append((item["data"]["id"], slot, val))
        if _is_card_restatement(second_line):
            repeating.append((item["data"]["id"], "second_line", second_line))

    assert repeating == [], f"repeating second lines found: {repeating}"
