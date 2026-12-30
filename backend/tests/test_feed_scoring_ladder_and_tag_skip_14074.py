"""Guard tests for #14074: ladder parsing/memoization, quality isolation, and event tag skip."""

from __future__ import annotations

import gc
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes import feed as feed_mod
from app.utils.event_taxonomy import (
    EVENT_EMITTABLE_TAG_NAMESPACES,
    compute_event_tags,
    event_tags_can_match,
    validate_tag,
)
from app.utils.feed_market_quality import classify_market_quality
from app.utils.highlights import EventFlags, HighlightResult
from app.utils.ladder_monotonicity import cumulative_outcome_ladder, parse_cumulative_leg
from app.utils.outcome_display import is_field_outcome, is_placeholder_outcome_name
from app.utils.personalization import PersonalizationContext


def test_cumulative_post_affix_preserves_units_and_avoids_cubic_backtracking():
    assert parse_cumulative_leg("Above 600,000 bales") == (600000.0, "dec")
    assert parse_cumulative_leg("Category 3 or above") == (3.0, "dec")
    assert parse_cumulative_leg("26°C or below") == (26.0, "inc")
    assert parse_cumulative_leg("Democratic by 211 or more") == (211.0, "dec")
    assert (
        cumulative_outcome_ladder(
            [{"name": "Democratic by 211 or more"}, {"name": "Republican by 211 or more"}]
        )
        is None
    )

    long_names = [
        f"RepresentativeCandidateFirstnameLastname-{i} ChampionshipNominee"
        for i in range(200)
    ]
    # The clock is on the regex alone. In a CI worker, one full garbage collection walks every
    # earlier test's objects (`_thaw_gc_freeze`) and paused this loop for over 400 ms.
    gc.disable()
    try:
        t0 = time.perf_counter()
        for name in long_names:
            assert parse_cumulative_leg(name, dates=True) is None
        elapsed_ms = (time.perf_counter() - t0) * 1000
    finally:
        gc.enable()
    assert elapsed_ms < 200.0, f"expected linear regex rejection, took {elapsed_ms:.1f} ms"


def test_cumulative_outcome_ladder_cache_preserves_row_identity_and_validation():
    rows_a = [{"id": 1, "name": "Above 100"}, {"id": 2, "name": "Above 200"}]
    rows_b = [{"id": 10, "name": "Above 100"}, {"id": 20, "name": "Above 200"}]

    res_a = cumulative_outcome_ladder(rows_a)
    res_b = cumulative_outcome_ladder(rows_b)
    assert res_a is not None and res_b is not None
    assert [row for _, row in res_a[0]] == rows_a
    assert res_a[0][0][1] is rows_a[0]
    assert [row for _, row in res_b[0]] == rows_b
    assert res_b[0][0][1] is rows_b[0]

    assert cumulative_outcome_ladder(rows_a, question="Above ___ and below ___?") is not None
    assert is_placeholder_outcome_name("Person A") is True
    assert is_placeholder_outcome_name("Jane Doe") is False
    assert is_field_outcome("The Field") is True
    assert is_field_outcome("Boston Celtics") is False


def test_classify_market_quality_cache_returns_isolated_reasons():
    first = classify_market_quality(
        "Will Federal Reserve cut interest rates in March 2025?",
        sport_category="economics",
        outcome_names=["Yes", "No"],
        external_id="KXFED-25MAR",
    )
    first.reasons.append("caller_mutation")

    second = classify_market_quality(
        "Will Federal Reserve cut interest rates in March 2025?",
        sport_category="economics",
        outcome_names=["Yes", "No"],
        external_id="KXFED-25MAR",
    )
    assert "caller_mutation" not in second.reasons
    assert second.quality_class == first.quality_class
    assert second.family_key == first.family_key
    assert second.story_key == first.story_key


def test_event_tags_can_match_covers_all_emitted_namespaces():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    hl = HighlightResult(
        score=85,
        reasons=["Close matchup"],
        flags=EventFlags(
            is_live=True,
            is_very_close=True,
            is_close_matchup=True,
            is_upset=True,
            favorite_switched=True,
            probability_swing="major",
            has_lead_changes=True,
            has_recent_momentum=True,
            is_blowout=False,
            is_starting_soon=True,
        ),
        hours_since_finish=None,
    )
    emitted = compute_event_tags(
        sport_key="basketball_nba",
        status="live",
        commence_time=now + timedelta(minutes=20),
        llm_importance="championship",
        llm_gender="men",
        llm_level="professional",
        llm_league="nba",
        raw_ei=0.88,
        broadcast_info="ESPN",
        highlight_result=hl,
    )
    assert emitted
    for tag in emitted:
        assert validate_tag(tag)
        assert tag.split(":", 1)[0] in EVENT_EMITTABLE_TAG_NAMESPACES
        assert event_tags_can_match([tag]) is True

    assert event_tags_can_match(["topic:elections"]) is False
    assert event_tags_can_match(["source:kalshi"]) is False
    assert event_tags_can_match(["status:live", "topic:elections"]) is False
    assert event_tags_can_match(["status:live"]) is True


@pytest.mark.asyncio
async def test_score_events_skips_queries_for_unemittable_event_tag_filters():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    db = MagicMock()
    db.execute = AsyncMock()

    out = await feed_mod._score_events(
        db,
        now,
        None,
        PersonalizationContext(),
        tag_filter=["topic:elections"],
        share_scored_events=False,
    )
    assert out == []
    assert db.execute.await_count == 0

    empty_res = MagicMock()
    empty_res.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=empty_res)

    out_live = await feed_mod._score_events(
        db,
        now,
        None,
        PersonalizationContext(),
        tag_filter=["status:live"],
        share_scored_events=False,
    )
    assert out_live == []
    assert db.execute.await_count == 1
