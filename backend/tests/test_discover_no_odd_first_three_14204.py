"""Tests for Decision 528: A (#14204) — no 'Odd' card in a new reader's first three Discover seats."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
import json
from unittest.mock import AsyncMock

import pytest

from app.utils.discover_opening_edition import COMPOSED, compose_opening_edition
from app.utils.discover_opening_mix import (
    NEW_READER_ODD_PROTECTED_SEATS,
    TOPIC_ODD,
    TOPIC_PWM,
    apply_discover_opening_mix,
    classify_discover_opening_topic,
    defer_odd_cards_from_first_seats,
    is_odd_discover_card,
)
from app.utils.discover_opening_seating import COMPLIANT, seat_opening
from app.utils.feed_cache import feed_edition_token
from app.utils.feed_editions import edition_policy_fingerprint
from app.utils.personalization import PersonalizationContext, is_new_discover_reader
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupProducer,
    add_roundup_feed_items,
    render_machinery_prewarm_bundle,
)
from tests.test_discover_opening_mix_13400 import (
    NOW,
    _representative_deck,
    _roundup,
    _single,
    _theme,
)


def _deck_identity(items: list[dict]) -> list[tuple[object, object]]:
    return [
        (it.get("type"), (it.get("data") or {}).get("id"))
        for it in items
    ]


def test_is_new_discover_reader_distinguishes_empty_vs_pick_follow_pin_or_swipe() -> None:
    assert is_new_discover_reader(None) is True
    assert is_new_discover_reader(PersonalizationContext()) is True
    # Signed-in user who skipped onboarding and has not followed, pinned, or swiped is still new.
    assert is_new_discover_reader(PersonalizationContext(is_authenticated=True)) is True

    # Any pick, follow, pin, swipe, or prior impression returns False (returning/personalized).
    assert is_new_discover_reader(PersonalizationContext(sport_affinities={"basketball_nba": 1.0})) is False
    assert is_new_discover_reader(PersonalizationContext(team_relations={12: {"follow"}})) is False
    assert is_new_discover_reader(PersonalizationContext(team_weights={12: 1.0})) is False
    assert is_new_discover_reader(PersonalizationContext(pinned_event_ids={101})) is False
    assert is_new_discover_reader(PersonalizationContext(pinned_futures_ids={202})) is False
    assert is_new_discover_reader(PersonalizationContext(discover_category_affinities={"sports": 0.2})) is False
    assert is_new_discover_reader(PersonalizationContext(discover_category_negative_counts={"odd": 1})) is False
    assert is_new_discover_reader(PersonalizationContext(discover_feature_affinities={"entity:x": 0.1})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_keys={"bundle:x"})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_story_keys={"story:x"})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_group_ids={"g:1"})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_event_ids={55})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_futures_ids={66})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_seen_keys={"bundle:x"})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_seen_event_ids={77})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_seen_futures_ids={88})) is False


def test_is_odd_discover_card_identifies_odd_kickers_tags_slugs_and_singles() -> None:
    assert is_odd_discover_card(
        _roundup("machinery-long-shots", "Long Shots", kicker="ODD · LONG SHOTS", category="ODD", member_ids=[1, 2])
    )
    assert is_odd_discover_card(
        _roundup("machinery-chess-milestones-and-curiosities", "Chess", kicker="ODD · CHESS", category="ODD", member_ids=[3, 4])
    )
    assert is_odd_discover_card(
        _roundup("machinery-pop-culture-oddities", "Culture Oddities", kicker="ODD · CULTURE", category="ODD", member_ids=[5, 6])
    )
    assert is_odd_discover_card(_single(901, "Will the U.S. confirm that aliens exist?", category="entertainment"))

    assert not is_odd_discover_card(
        _roundup("machinery-who-gets-engaged", "Engagements", kicker="ENTERTAINMENT · COUPLES", category="entertainment", member_ids=[7, 8])
    )
    assert not is_odd_discover_card(_theme("story:ai", "AI", [9, 10]))
    assert not is_odd_discover_card(_single(902, "NFL Super Bowl Winner", category="football"))


def test_opening_mix_keeps_odd_out_of_first_three_for_new_reader_while_returning_reader_keeps_baseline() -> None:
    deck = _representative_deck()

    returning_order = apply_discover_opening_mix(deck, now=NOW, defer_odd_from_first_three=False)
    new_reader_order = apply_discover_opening_mix(deck, now=NOW, defer_odd_from_first_three=True)

    # Returning/personalized direction: pure ODD still opens at Seat 1.
    assert is_odd_discover_card(returning_order[0])
    assert _deck_identity(apply_discover_opening_mix(deck, now=NOW)) == _deck_identity(returning_order)

    # New-reader direction: zero Odd cards in Seats 1..3, and ALL Odd cards remain in the feed (Seat 4+).
    assert NEW_READER_ODD_PROTECTED_SEATS == 3
    assert all(not is_odd_discover_card(card) for card in new_reader_order[:3])
    assert sum(1 for card in new_reader_order[:10] if is_odd_discover_card(card)) == 3
    assert is_odd_discover_card(new_reader_order[3]), "First Odd card should sit right after seat 3"
    assert sorted(_deck_identity(new_reader_order), key=str) == sorted(_deck_identity(returning_order), key=str)

    # Opening seating compliance, Seat 10 PWM, and idempotency still hold.
    seating = seat_opening(new_reader_order, now=NOW)
    assert seating.status == COMPLIANT, seating.detail
    assert classify_discover_opening_topic(new_reader_order[9]) == TOPIC_PWM
    assert _deck_identity(
        apply_discover_opening_mix(new_reader_order, now=NOW, defer_odd_from_first_three=True)
    ) == _deck_identity(new_reader_order)


def test_odd_single_is_not_nudged_into_first_three_seats_for_new_reader() -> None:
    deck = [
        _single(5001, "Will the U.S. confirm that aliens exist?", category="entertainment", score=99.0),
        _roundup("machinery-who-gets-engaged", "Engagements", kicker="ENTERTAINMENT · COUPLES", category="entertainment", member_ids=[201, 202], score=88.0),
        _roundup("machinery-next-james-bond", "Bond", kicker="ENTERTAINMENT · BOND", category="entertainment", member_ids=[203, 204], score=87.0),
        _theme("story:ai", "AI", [205, 206], score=86.0),
        _roundup("roundup-cfp-picture", "CFP", kicker="SPORTS · CFB", category="football", member_ids=[207, 208], score=85.0),
        _theme("story:middle_east_conflict", "Middle East", [209, 210], score=84.0),
        _roundup("machinery-game-awards-2026", "Game Awards", kicker="ENTERTAINMENT · GAMES", category="entertainment", member_ids=[211, 212], score=83.0),
        _roundup("machinery-space-race", "Space Race", kicker="TECH · SPACE", category="tech", member_ids=[213, 214], score=82.0),
        _roundup("machinery-oscars-best-picture", "Oscars", kicker="THE OSCARS · BEST PICTURE", category="entertainment", member_ids=[215, 216], score=81.0),
        _roundup("machinery-long-shots", "Long Shots", kicker="ODD · LONG SHOTS", category="ODD", member_ids=[217, 218], score=80.0),
        _single(5002, "Extra fallback", category="entertainment", score=50.0),
    ]
    out = apply_discover_opening_mix(deck, now=NOW, defer_odd_from_first_three=True)
    assert all(not is_odd_discover_card(card) for card in out[:3])
    assert any((c.get("data") or {}).get("id") == 5001 for c in out[3:10])
    assert sum(1 for c in out[:10] if is_odd_discover_card(c)) >= 1


def test_defer_odd_cards_from_first_seats_preserves_every_card_and_relative_order() -> None:
    cards = [
        _roundup("machinery-long-shots", "Long Shots", kicker="ODD · LONG SHOTS", category="ODD", member_ids=[1, 2], score=95.0),
        _single(101, "Will aliens exist?", category="odd", score=94.0),
        _theme("story:ai", "AI", [3, 4], score=93.0),
        _roundup("machinery-chess-milestones-and-curiosities", "Chess", kicker="ODD · CHESS", category="ODD", member_ids=[5, 6], score=92.0),
        _single(102, "NFL Super Bowl Winner", category="football", score=91.0),
        _single(103, "Oscar Best Picture", category="entertainment", score=90.0),
    ]
    out = defer_odd_cards_from_first_seats(cards)
    assert all(not is_odd_discover_card(card) for card in out[:3])
    assert [
        (it.get("type"), (it.get("data") or {}).get("id")) for it in out
    ] == [
        ("bundle", "theme:story:ai:3-4"),
        ("futures", 102),
        ("futures", 103),
        ("bundle", "roundup:machinery-long-shots"),
        ("futures", 101),
        ("bundle", "roundup:machinery-chess-milestones-and-curiosities"),
    ]
    # Idempotent
    assert defer_odd_cards_from_first_seats(out) == out


def test_render_machinery_prewarm_bundle_defers_odd_cards_for_anonymous_new_readers() -> None:
    deck = _representative_deck()
    mach_cards = [card for card in deck if str((card.get("data") or {}).get("id") or "").startswith("roundup:machinery-")]
    non_mach_deck = [card for card in deck if card not in mach_cards]

    # Add one more pure ODD machinery card so 3 ODD candidates compete for Seat 1.
    chess = _roundup(
        "machinery-chess-milestones-and-curiosities",
        "Chess",
        kicker="ODD · CHESS",
        category="ODD",
        member_ids=[2051, 2052],
        score=90.0,
    )
    produced = list(mach_cards) + [chess]

    mach_base = {
        "page_base_body": {"items": non_mach_deck, "total": len(non_mach_deck)},
        "page_base_key": "feed:pagebase:v1:test",
        "age_origin": NOW.timestamp(),
        "opening_seating": True,
        "limit": 20,
        "offset": 0,
        "cache_shape": {"limit": 20, "offset": 0, "event_pct": 0.15, "mode": "discover"},
    }

    rendered = render_machinery_prewarm_bundle(
        mach_base=mach_base,
        produced=produced,
        oldest_live_built_at=NOW.timestamp(),
        now_ts=NOW.timestamp(),
    )
    assert rendered is not None
    top_items = json.loads(rendered["page_json"])["items"]
    assert all(not is_odd_discover_card(card) for card in top_items[:3])
    assert any(is_odd_discover_card(card) for card in top_items[3:10])
    assert is_odd_discover_card(top_items[3])


@pytest.mark.asyncio
async def test_add_roundup_feed_items_respects_defer_odd_flag_both_directions(monkeypatch: pytest.MonkeyPatch) -> None:
    deck = _representative_deck()

    async def _prod_odd(_db, *, now=None):
        return RoundupMembers(
            members=[{"type": "market", "id": 9001, "destination": "/futures/9001", "card": {"id": 9001, "name": "Carlsen"}}],
            rows=[{"market_id": 9001, "outcome_id": 1, "label": "Carlsen", "probability": 0.4}],
            title="Chess",
            kicker="ODD · CHESS",
            destination_href="/collections/machinery-chess-milestones-and-curiosities",
        )

    p_odd = RoundupProducer(
        slug="machinery-chess-milestones-and-curiosities",
        name="Chess",
        kind="roundup",
        category="ODD",
        section_title="Chess",
        footer="",
        produce=_prod_odd,
        membership="computed-produced",
        relations=("same_subject",),
        level="member",
        rule={"producer": "container_machinery"},
        enabled=lambda: True,
    )
    odd_card = _roundup(
        "machinery-chess-milestones-and-curiosities",
        "Chess",
        kicker="ODD · CHESS",
        category="ODD",
        member_ids=[9001, 9002],
        score=95.0,
    )

    monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
    monkeypatch.setattr(
        "app.utils.roundup_containers.ROUNDUP_PRODUCERS",
        {p_odd.slug: p_odd},
    )
    monkeypatch.setattr(
        "app.utils.roundup_containers._prefetch_shared_roundup_entries",
        AsyncMock(return_value=({}, True)),
    )
    monkeypatch.setattr(
        "app.utils.roundup_containers._load_last_good_roundup_copy",
        AsyncMock(return_value=(odd_card, {"slug": p_odd.slug}, 1.0, False)),
    )
    monkeypatch.setattr(
        "app.utils.roundup_containers.evaluate_roundup_producer",
        AsyncMock(return_value=(odd_card, {"slug": p_odd.slug})),
    )

    new_reader_items = await add_roundup_feed_items(
        AsyncMock(),
        list(deck),
        now=NOW,
        include_machinery=True,
        machinery_only=True,
        apply_opening_mix=True,
        defer_odd_from_first_three=True,
    )
    returning_reader_items = await add_roundup_feed_items(
        AsyncMock(),
        list(deck),
        now=NOW,
        include_machinery=True,
        machinery_only=True,
        apply_opening_mix=True,
        defer_odd_from_first_three=False,
    )

    assert all(not is_odd_discover_card(card) for card in new_reader_items[:3])
    assert any(classify_discover_opening_topic(card) == TOPIC_ODD for card in new_reader_items[3:10])
    assert is_odd_discover_card(returning_reader_items[0])


def _seat_marked(card: dict) -> dict:
    card["data"]["opening_mix_seat"] = True
    return card


def test_compose_opening_edition_keeps_odd_out_of_first_three_after_restricted_demotion() -> None:
    policy = edition_policy_fingerprint(limit=20, opening_seating=True)
    restricted_live_event = {
        "type": "event",
        "score": 99.0,
        "_rank_score": 99.0,
        "data": {
            "id": 9901,
            "status": "live",
            "commence_time": (NOW - timedelta(minutes=20)).isoformat(),
            "is_major": False,
            "is_marquee": False,
            "tags": [],
        },
    }
    deck = [
        restricted_live_event,
        _theme("story:ai", "AI", [4001, 4002], score=95.0),
        _seat_marked(
            _roundup(
                "machinery-oscars-best-picture",
                "Best Picture",
                kicker="THE OSCARS · BEST PICTURE",
                category="entertainment",
                member_ids=[4003, 4004],
                score=92.0,
            )
        ),
        _seat_marked(
            _roundup(
                "machinery-long-shots",
                "Long Shots",
                kicker="ODD · LONG SHOTS",
                category="entertainment",
                member_ids=[4005, 4006],
                score=90.0,
            )
        ),
        _theme("story:ipo_markets", "IPO Markets", [4007, 4008], score=88.0),
        _seat_marked(
            _roundup(
                "machinery-next-james-bond",
                "Next James Bond",
                kicker="ENTERTAINMENT · JAMES BOND",
                category="entertainment",
                member_ids=[4009, 4010],
                score=87.0,
            )
        ),
        _seat_marked(
            _roundup(
                "roundup-closest-games-tonight",
                "Closest Games Tonight",
                kicker="SPORTS · TONIGHT",
                category="football",
                member_ids=[4011, 4012],
                score=86.0,
            )
        ),
        _single(4013, "NFL Super Bowl Winner", category="football", score=85.0),
        _seat_marked(
            _roundup(
                "machinery-space-race",
                "Space Race",
                kicker="TECH · SPACE",
                category="tech",
                member_ids=[4014, 4015],
                score=84.0,
            )
        ),
        _theme("story:middle_east_conflict", "Middle East", [4016, 4017], score=83.0),
        _seat_marked(
            _roundup(
                "machinery-who-gets-engaged",
                "Celebrity Engagements",
                kicker="ENTERTAINMENT · COUPLES",
                category="entertainment",
                member_ids=[4018, 4019],
                score=82.0,
            )
        ),
    ]

    returning_outcome = compose_opening_edition(
        list(deck),
        None,
        requested_token=None,
        requested_policy=policy,
        now=NOW,
        defer_odd_from_first_three=False,
    )
    assert is_odd_discover_card(returning_outcome.items[2])

    new_outcome = compose_opening_edition(
        list(deck),
        None,
        requested_token=None,
        requested_policy=policy,
        now=NOW,
        defer_odd_from_first_three=True,
    )
    assert new_outcome.status == COMPOSED
    assert new_outcome.usable is True
    assert all(not is_odd_discover_card(c) for c in new_outcome.items[:3])
    assert is_odd_discover_card(new_outcome.items[3])
    assert seat_opening(new_outcome.items, now=NOW).status == COMPLIANT
    assert feed_edition_token(new_outcome.items, new_outcome.continuation_start) == new_outcome.token
    assert Counter(_deck_identity(new_outcome.items)) == Counter(_deck_identity(deck))


def test_production_live_discover_shape_defers_odd_and_keeps_all_cards() -> None:
    policy = edition_policy_fingerprint(limit=20, opening_seating=True)
    prod_shape = [
        _roundup(
            "machinery-long-shots",
            "Bryan Johnson dunking before 2027 is the likeliest long shot",
            kicker="ODD · LONG SHOTS",
            category="ODD",
            member_ids=[5001, 5002],
            score=96.0,
        ),
        _roundup(
            "roundup-closest-games-tonight",
            "The closest games tonight",
            kicker="Round-up",
            category="TONIGHT",
            member_ids=[5003, 5004],
            score=95.0,
        ),
        _roundup(
            "machinery-chess-milestones-and-curiosities",
            "Javokhir Sindarov winning the 2026 World Chess Championship",
            kicker="ODD · CHESS",
            category="ODD",
            member_ids=[5005, 5006],
            score=94.0,
        ),
        _roundup(
            "machinery-oscars-best-picture",
            "The Odyssey leads Best Picture at 49%, with 6 contenders",
            kicker="THE OSCARS · BEST PICTURE",
            category="ENTERTAINMENT",
            member_ids=[5007, 5008],
            score=93.0,
        ),
        _single(68954940, "Will Detroit Tigers advance to the World Series in 2026?", category="baseball", score=92.0),
        _theme("story:ai", "AI", [5009, 5010], score=91.0),
        _roundup(
            "machinery-next-james-bond",
            "Olivia Colman leads M at 40%",
            kicker="ENTERTAINMENT · JAMES BOND",
            category="ENTERTAINMENT",
            member_ids=[5011, 5012],
            score=90.0,
        ),
        _roundup(
            "machinery-climate-water-and-energy",
            "October finishing as Melbourne's wettest month of 2026",
            kicker="ODD · WATER & CLIMATE",
            category="ODD",
            member_ids=[5013, 5014],
            score=89.0,
        ),
        _roundup(
            "machinery-who-gets-engaged",
            "Jacob Elordi & Kendall Jenner are the likeliest to get engaged",
            kicker="ENTERTAINMENT · COUPLES",
            category="ENTERTAINMENT",
            member_ids=[5015, 5016],
            score=88.0,
        ),
        _roundup(
            "machinery-fed-and-macro",
            "A quarter-point increase leads the January Fed decision",
            kicker="ECONOMICS · FEDERAL RESERVE",
            category="ECONOMICS",
            member_ids=[5017, 5018],
            score=87.0,
        ),
        _roundup(
            "machinery-space-race",
            "SpaceX Starship orbital milestones",
            kicker="TECH · SPACE",
            category="TECH",
            member_ids=[5019, 5020],
            score=86.0,
        ),
    ]

    unseated_new = defer_odd_cards_from_first_seats(prod_shape)
    assert all(not is_odd_discover_card(c) for c in unseated_new[:3])
    assert any(is_odd_discover_card(c) for c in unseated_new[3:])
    assert Counter(_deck_identity(unseated_new)) == Counter(_deck_identity(prod_shape))

    mixed_new = apply_discover_opening_mix(
        prod_shape, now=NOW, page_window=20, defer_odd_from_first_three=True
    )
    seated_new = compose_opening_edition(
        mixed_new,
        None,
        requested_token=None,
        requested_policy=policy,
        now=NOW,
        defer_odd_from_first_three=True,
    )
    assert seated_new.usable is True
    assert all(not is_odd_discover_card(c) for c in seated_new.items[:3])
    assert any(is_odd_discover_card(c) for c in seated_new.items[3:10])
    assert Counter(_deck_identity(seated_new.items)) == Counter(_deck_identity(prod_shape))

    mixed_returning = apply_discover_opening_mix(
        prod_shape, now=NOW, page_window=20, defer_odd_from_first_three=False
    )
    assert is_odd_discover_card(mixed_returning[0])


def test_is_new_discover_reader_remaining_fields_and_top_level_kicker() -> None:
    assert is_new_discover_reader(PersonalizationContext(roster_player_names={"jayson tatum"})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_seen_event_at={12: NOW})) is False
    assert is_new_discover_reader(PersonalizationContext(recent_seen_futures_at={34: NOW})) is False
    assert is_odd_discover_card({"type": "bundle", "data": {"id": "custom:1", "kicker": "ODD · STRANGE"}}) is True
    assert is_odd_discover_card({"type": "bundle", "data": {"id": "custom:2", "tag": "ODD"}}) is True
