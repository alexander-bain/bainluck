"""Guard tests for #14074: cooperative loop yield & single-pass divisor reuse in feed scoring."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import feed as feed_mod
from app.utils import container_member_rendered_percent as cmrp
from app.utils import outcome_display
from app.utils.personalization import PersonalizationContext


def _fake_outcomes(n: int, *, prob: float | None = None):
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    p = prob if prob is not None else round(1.2 / max(n, 1), 4)
    return [
        SimpleNamespace(
            id=100 + i,
            market_id=1,
            external_id=f"OUT-{i}",
            name=f"Contender {i}",
            current_probability=p,
            opening_probability=p,
            probability_change_24h=0.01,
            current_yes_bid=max(0.0, p - 0.01),
            current_yes_ask=min(1.0, p + 0.01),
            rank=i + 1,
            rank_change_24h=0,
            last_updated=now,
            price_changed_at=now,
            price_observed_epoch=int(now.timestamp()),
            is_winner=None,
            resolution_source=None,
            team_id=None,
            winning_outcome=None,
            is_withheld=False,
        )
        for i in range(n)
    ]


def test_prepare_feed_display_context_calls_divisor_once_and_recomputes_on_half_trim():
    outcomes = _fake_outcomes(4, prob=0.30)
    calls = 0
    orig_divisor = outcome_display.display_probability_divisor

    def _counting_divisor(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_divisor(*args, **kwargs)

    with patch.object(outcome_display, "display_probability_divisor", side_effect=_counting_divisor):
        ctx = feed_mod._prepare_feed_display_context(
            outcomes,
            "Who wins the championship?",
            mutually_exclusive=True,
            field_complete=True,
        )
    assert calls == 1
    assert abs(sum(r["probability"] for r in ctx["full"]) - 1.0) < 1e-6

    # When 10+ 0.50 placeholder legs trigger the shrink inside normalize_display_probs,
    # normalize_display_probs must recompute the divisor over the trimmed list.
    mixed = _fake_outcomes(10, prob=0.5) + _fake_outcomes(2, prob=0.35)
    calls = 0
    with patch.object(outcome_display, "display_probability_divisor", side_effect=_counting_divisor):
        ctx_shrunk = feed_mod._prepare_feed_display_context(
            mixed,
            "Who wins the award?",
            mutually_exclusive=True,
            field_complete=True,
        )
    assert calls == 2
    assert len(ctx_shrunk["full"]) == 2


@pytest.mark.asyncio
async def test_score_futures_yields_event_loop_to_concurrent_readers():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    res_dt = now + timedelta(days=20)
    markets = [
        SimpleNamespace(
            id=mid,
            name=f"NBA 2026 Championship {mid}",
            source="kalshi",
            external_id=f"KX-{mid}",
            sport_id=1,
            event_id=None,
            category="championship",
            llm_sport_category="basketball",
            market_tier=1,
            market_type="field",
            mutually_exclusive=True,
            commence_time=None,
            resolution_date=res_dt,
            expiration_time=res_dt,
            status="open",
            volume_24h=5000.0,
            liquidity=2000.0,
            open_interest=1000.0,
            group_id=f"g-{mid}",
            group_type=None,
            canonical_market_key=f"NBA:c:{mid}",
            story_key=None,
            updated_at=now,
            created_at=now - timedelta(days=2),
            market_metadata={
                "discover_llm": {
                    "schema_version": 1,
                    "topic": "Sports",
                    "subtopic": "basketball",
                    "archetype": "title_winner",
                    "audience_scope": "broad",
                    "salience_score": 4,
                    "entities": ["Contender 0"],
                    "junk_flags": [],
                }
            },
            category_tags=[],
            market_tags=[],
            hook_description=None,
            hook_generated_at=None,
            hook_leader_at_generation=None,
            image_url=None,
            outcomes=_fake_outcomes(5, prob=0.20),
            sport=SimpleNamespace(id=1, key="basketball_nba", name="NBA"),
        )
        for mid in range(1, 35)
    ]

    class _FakeDB:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

        async def scalars(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: [])

    events_seen: list[str] = []

    async def _fast_cache_hit_peer():
        events_seen.append("peer_ran_during_scoring")

    with (
        patch.object(feed_mod, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={})),
        patch.object(feed_mod, "_query_canonical_source_counts", AsyncMock(return_value=({}, {}))),
        patch.object(feed_mod, "_team_names_by_id", AsyncMock(return_value={})),
        patch.object(feed_mod, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(feed_mod, "graded_out_leg_ids_by_market", AsyncMock(return_value={})),
        patch.object(cmrp, "load_board_member_rendered_percents", AsyncMock(return_value={})),
    ):
        peer_task = asyncio.create_task(_fast_cache_hit_peer())
        scored = await feed_mod._score_futures(
            _FakeDB(),
            now,
            None,
            PersonalizationContext(),
            preloaded_base={"markets": markets, "curator_ids": set()},
            price_refresh=True,
        )
        events_seen.append("scoring_done")
        await peer_task

    assert len(scored) == 34
    assert events_seen == ["peer_ran_during_scoring", "scoring_done"]
