"""Tests for #14353 Pass 3 non-replacing machinery grouping score ranking."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupProducer,
    insert_roundup_feed_items,
)


def _base_deck(n: int = 40) -> list[dict]:
    items: list[dict] = []
    for i in range(n):
        items.append(
            {
                "type": "futures",
                "score": 90.0 - i * 0.5,
                "data": {
                    "id": 10_000 + i,
                    "name": f"Standing Market {i}",
                    "status": "open",
                },
            }
        )
    return items


def _mach_card(
    slug: str,
    title: str,
    *,
    score: float = 0.0,
    member_id: int = 90_000,
    volume: float = 0.0,
    replaces_roundups: list[str] | None = None,
) -> dict:
    rule: dict = {"producer": "container_machinery"}
    if replaces_roundups:
        rule["replaces_roundups"] = replaces_roundups
    return {
        "type": "bundle",
        "score": score,
        "data": {
            "id": f"roundup:{slug}",
            "kind": "roundup",
            "title": title,
            "collection_ref": {
                "slug": slug,
                "href": f"/collections/{slug}",
                "name": title,
            },
            "member_ids": [member_id],
            "items": [
                {
                    "type": "futures",
                    "score": score,
                    "data": {
                        "id": member_id,
                        "name": f"Member {slug}",
                        "volume": volume,
                        "status": "open",
                    },
                }
            ],
            "roundup": {
                "machinery_card": {
                    "slug": slug,
                    "title": title,
                    "rows": [],
                },
                "rule": rule,
            },
        },
    }


def test_pass3_seats_higher_scored_groupings_ahead_of_lower_ones_with_spacing() -> None:
    """In Pass 3, higher score beats alphabetical slug order; non-adjacent spacing holds."""
    deck = _base_deck(40)
    # Deliberately give `machinery-z-top` a higher score than `machinery-a-low` and
    # `machinery-m-mid` via both explicit scores and covered-market / volume signals.
    low = _mach_card("machinery-a-low", "Low Grouping", score=25.0, member_id=80_001)
    mid = _mach_card("machinery-m-mid", "Mid Grouping", score=55.0, member_id=80_002)
    high = _mach_card("machinery-z-top", "High Grouping", score=92.0, member_id=80_003)

    spliced = insert_roundup_feed_items(
        deck,
        [low, mid, high],
        page_window=20,
        now=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        preserve_existing_roundups=True,
    )
    seats = {
        it["data"]["collection_ref"]["slug"]: idx
        for idx, it in enumerate(spliced)
        if it.get("type") == "bundle"
    }
    assert seats["machinery-z-top"] < seats["machinery-m-mid"] < seats["machinery-a-low"]
    # Non-adjacent spacing (>= 2 apart) preserved.
    ordered_idx = sorted(seats.values())
    assert all(b - a >= 2 for a, b in zip(ordered_idx, ordered_idx[1:]))


def test_pass3_ranks_by_covered_member_score_or_volume_while_replacers_keep_earned_seat() -> None:
    """When producer scores start at 0, covered score/volume ranks Pass 3; Pass 1 replacers keep seat."""
    deck = _base_deck(40)
    standing_replaced = {
        "type": "bundle",
        "score": 88.0,
        "data": {
            "id": "roundup:roundup-target",
            "kind": "roundup",
            "title": "Standing Target",
            "collection_ref": {
                "slug": "roundup-target",
                "href": "/collections/roundup-target",
                "name": "Standing Target",
            },
            "roundup": {"kicker": "ROUND-UP"},
        },
    }
    deck[4] = standing_replaced  # seat index 4 earned before floor

    replacer_low_vol = _mach_card(
        "machinery-replacer",
        "Replaced Grouping",
        score=0.0,
        member_id=70_001,
        volume=10.0,
        replaces_roundups=["roundup-target"],
    )
    pass3_low_slug_low_vol = _mach_card(
        "machinery-alpha-small",
        "Small Markets",
        score=0.0,
        member_id=70_002,
        volume=5_000.0,
    )
    pass3_mid_slug_high_vol = _mach_card(
        "machinery-omega-huge",
        "Huge Volume Markets",
        score=0.0,
        member_id=70_003,
        volume=5_000_000.0,
    )
    pass3_covered_hot = _mach_card(
        "machinery-beta-hot",
        "Covered Top Market",
        score=0.0,
        member_id=10_001,  # sits in deck[1] at score 89.5 — within Pass 2 own_seat_ceiling? put at idx 25
        volume=1_000.0,
    )
    # Point covered market to index 25 (beyond own_seat_ceiling=10) so it stays in Pass 3!
    pass3_covered_hot["data"]["member_ids"] = [10_025]
    pass3_covered_hot["data"]["items"][0]["data"]["id"] = 10_025

    async def _noop_produce(_db, *, now=None):
        return RoundupMembers(members=[], title="Replacer", footer="")

    replacer_prod = RoundupProducer(
        slug="machinery-replacer",
        name="Replacer",
        kind="roundup",
        category="other",
        section_title="Replacer",
        footer="",
        produce=_noop_produce,
        rule={"producer": "container_machinery", "replaces": ["roundup-target"]},
    )

    with patch.dict(ROUNDUP_PRODUCERS, {"machinery-replacer": replacer_prod}):
        spliced = insert_roundup_feed_items(
            deck,
            [pass3_low_slug_low_vol, pass3_mid_slug_high_vol, pass3_covered_hot, replacer_low_vol],
            page_window=20,
            now=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
            preserve_existing_roundups=True,
        )
    # Replacer keeps exact seat 4 it earned in Pass 1 despite minimal score/volume.
    assert spliced[4]["data"]["collection_ref"]["slug"] == "machinery-replacer"

    seats = {
        it["data"]["collection_ref"]["slug"]: idx
        for idx, it in enumerate(spliced)
        if it.get("type") == "bundle"
    }
    # Covered deck score (77.5) > member volume ($5M log10 ~ 6.7) > low volume ($5k log10 ~ 3.7).
    assert seats["machinery-beta-hot"] < seats["machinery-omega-huge"] < seats["machinery-alpha-small"]
