"""Guard tests for #15268 Child O1: enforce Discover's 9-group limit on shipped opening pages."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.discover_daily_rotation import (
    MAX_GROUPINGS_IN_FIRST_20,
    apply_first_page_grouping_cap,
    is_grouping_card,
)
from app.utils.discover_opening_edition import (
    COMPOSED,
    HELD,
    compose_opening_edition,
)
from app.utils.feed_editions import edition_policy_fingerprint

NOW = datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc)
FUTURE_START = NOW + timedelta(hours=6)
LIVE_START = NOW - timedelta(minutes=20)
POLICY = edition_policy_fingerprint(limit=20, opening_seating=True)


def _single(i: int, *, score: float = 70.0) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": float(score),
        "data": {
            "id": i,
            "name": f"Award Market {i}?",
            "top_outcomes": [{"name": "Option A", "probability": 0.45}],
        },
    }


def _ordinary_live_game(i: int, *, score: float = 80.0) -> dict:
    return {
        "type": "event",
        "score": score,
        "_rank_score": float(score),
        "data": {
            "id": i,
            "status": "live",
            "commence_time": LIVE_START.isoformat(),
            "event_tags": [],
            "hero_probability": 0.54,
            "win_probability_sources": {"kalshi": {"p": 0.54}},
        },
    }


def _eligible_group(i: int, *, score: float = 95.0) -> dict:
    """Opening-eligible non-roundup theme bundle containing scheduled games."""
    return {
        "type": "bundle",
        "score": score,
        "_rank_score": float(score),
        "data": {
            "id": f"theme-group-{i}",
            "title": f"Theme Group {i}",
            "kind": "topic",
            "items": [
                {
                    "type": "event",
                    "data": {
                        "id": 90_000 + i,
                        "status": "scheduled",
                        "commence_time": FUTURE_START.isoformat(),
                        "event_tags": [],
                    },
                }
            ],
        },
    }


def _roundup_group(i: int, *, score: float = 92.0) -> dict:
    """Standing roundup bundle restricted out of opening seats 1..10."""
    return {
        "type": "bundle",
        "score": score,
        "_rank_score": float(score),
        "data": {
            "id": f"roundup-group-{i}",
            "title": f"Roundup Group {i}",
            "kind": "roundup",
            "items": [],
        },
    }


def test_o1_new_edition_caps_first_20_at_nine_groups_when_singles_exist_and_paginates():
    """O1: 9 early groups + 11 live games + 2 deferred groups + 15 singles must ship <= 9 groups."""
    raw_items = (
        [_eligible_group(i, score=100.0 - i) for i in range(9)]
        + [_ordinary_live_game(200 + i, score=90.0 - i * 0.1) for i in range(11)]
        + [_eligible_group(50 + i, score=85.0 - i) for i in range(2)]
        + [_single(500 + i, score=60.0 - i * 0.1) for i in range(15)]
    )
    pre_capped, cap_meta = apply_first_page_grouping_cap(raw_items)
    assert cap_meta["groupings_in_first_page"] == MAX_GROUPINGS_IN_FIRST_20

    outcome = compose_opening_edition(
        pre_capped,
        None,
        requested_token=None,
        requested_policy=POLICY,
        now=NOW,
    )
    assert outcome.status == COMPOSED
    assert outcome.usable is True
    assert len(outcome.items) == len(pre_capped)

    first_20 = outcome.items[:20]
    first_20_groups = sum(1 for card in first_20 if is_grouping_card(card))
    assert first_20_groups <= MAX_GROUPINGS_IN_FIRST_20
    assert all(card["type"] != "event" for card in outcome.items[:10])

    # Rereading with the persisted manifest + token must HOLD and paginate identically.
    assert outcome.manifest is not None
    assert outcome.token is not None
    reread = compose_opening_edition(
        pre_capped,
        outcome.manifest,
        requested_token=outcome.token,
        requested_policy=POLICY,
        now=NOW,
    )
    assert reread.status == HELD
    assert reread.token == outcome.token
    assert reread.items[:20] + reread.items[20:40] == outcome.items


def test_o1_all_group_inventory_exception_keeps_full_first_page():
    """When no non-grouping cards exist to replace excess groups, never shrink the page."""
    all_groups = [_eligible_group(i, score=90.0 - i) for i in range(25)]
    outcome = compose_opening_edition(
        all_groups,
        None,
        requested_token=None,
        requested_policy=POLICY,
        now=NOW,
    )
    assert outcome.status == COMPOSED
    assert outcome.usable is True
    assert len(outcome.items[:20]) == 20


def test_o1_valid_existing_manifest_with_10_groups_is_retained_unchanged():
    """Pre-existing compliant manifests are still HELD without expiring pagination."""
    preexisting_deck = (
        [_eligible_group(i, score=100.0 - i) for i in range(10)]
        + [_ordinary_live_game(300 + i, score=80.0 - i) for i in range(10)]
        + [_single(700 + i, score=60.0 - i) for i in range(5)]
    )
    minted = compose_opening_edition(
        preexisting_deck,
        None,
        requested_token=None,
        requested_policy=POLICY,
        now=NOW,
    )
    # Build a synthetic pre-O1 manifest holding all 10 opening-eligible groups + 10 live games.
    from app.utils.feed_cache import feed_edition_token
    from app.utils.feed_editions import build_edition_manifest

    legacy_order = list(preexisting_deck)
    legacy_token = feed_edition_token(legacy_order, None)
    legacy_manifest = build_edition_manifest(
        legacy_order,
        token=legacy_token,
        policy=POLICY,
        built_at=NOW.timestamp(),
        sections=True,
        continuation_start=None,
    )

    reread = compose_opening_edition(
        preexisting_deck,
        legacy_manifest,
        requested_token=legacy_token,
        requested_policy=POLICY,
        now=NOW,
    )
    assert reread.status == HELD
    assert reread.token == legacy_token
    assert reread.items == legacy_order
    assert minted.usable is True


def test_o1_sparse_continuation_preserves_boundary_and_caps_groups():
    """Fewer than 10 opening-eligible cards keeps continuation_start and still caps <= 9."""
    raw_items = (
        [_eligible_group(i, score=100.0 - i) for i in range(4)]
        + [_ordinary_live_game(400 + i, score=90.0 - i) for i in range(3)]
        + [_roundup_group(i, score=85.0 - i) for i in range(7)]
        + [_ordinary_live_game(450 + i, score=75.0 - i) for i in range(12)]
    )
    # 4 eligible groups (< 10) + 15 live games + 7 roundup groups: continuation_start == 4
    outcome = compose_opening_edition(
        raw_items,
        None,
        requested_token=None,
        requested_policy=POLICY,
        now=NOW,
    )
    assert outcome.status == COMPOSED
    assert outcome.usable is True
    assert outcome.continuation_start == 4
    assert sum(1 for card in outcome.items[:20] if is_grouping_card(card)) <= MAX_GROUPINGS_IN_FIRST_20
    # Every opening card before continuation_start stays opening-eligible (non-roundup, non-live).
    assert all(card in outcome.items[:4] for card in raw_items[:4])
