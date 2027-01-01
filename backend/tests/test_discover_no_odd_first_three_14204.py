"""Tests for Decision 528: A (#14204) — no 'Odd' card in a new reader's first three Discover seats."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import ASGITransport, AsyncClient
import pytest

import app.utils.request_cache as rc
from app.dependencies.auth import get_optional_user
from app.services.database import get_db, get_db_rw
from app.utils.discover_odd_filter import (
    NEW_READER_ODD_PROTECTED_SEATS,
    defer_odd_cards_from_first_seats,
    is_odd_discover_card,
)
from app.utils.discover_opening_edition import COMPOSED, compose_opening_edition
from app.utils.discover_opening_mix import (
    TOPIC_ODD,
    TOPIC_PWM,
    apply_discover_opening_mix,
    classify_discover_opening_topic,
)
from app.utils.discover_opening_seating import COMPLIANT, seat_opening
from app.utils.feed_cache import (
    FEED_PAGE_BASE_BUILT_AT_FIELD,
    feed_edition_token,
    feed_machinery_page_base_key,
)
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


def test_is_new_discover_reader_distinguishes_empty_and_swipes_vs_pick_follow_or_pin() -> None:
    assert is_new_discover_reader(None) is True
    assert is_new_discover_reader(PersonalizationContext()) is True
    # Signed-in user who skipped onboarding and has not followed, pinned, or picked is still new.
    assert is_new_discover_reader(PersonalizationContext(is_authenticated=True)) is True

    # Decision 528: A (#14204) — impressions, swipes, and dismissals do NOT end new-reader seat protection.
    assert is_new_discover_reader(PersonalizationContext(recent_seen_keys={"bundle:x"})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_seen_event_ids={77})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_seen_futures_ids={88})) is True
    assert is_new_discover_reader(PersonalizationContext(discover_category_affinities={"sports": 0.2})) is True
    assert is_new_discover_reader(PersonalizationContext(discover_category_negative_counts={"odd": 1})) is True
    assert is_new_discover_reader(PersonalizationContext(discover_feature_affinities={"entity:x": 0.1})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_keys={"bundle:x"})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_story_keys={"story:x"})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_group_ids={"g:1"})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_event_ids={55})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_dismissed_futures_ids={66})) is True

    # Any first-run pick, follow, or pin returns False (no deferral for these readers).
    assert is_new_discover_reader(PersonalizationContext(sport_affinities={"basketball_nba": 1.0})) is False
    assert is_new_discover_reader(PersonalizationContext(team_relations={12: {"follow"}})) is False
    assert is_new_discover_reader(PersonalizationContext(team_weights={12: 1.0})) is False
    assert is_new_discover_reader(PersonalizationContext(pinned_event_ids={101})) is False
    assert is_new_discover_reader(PersonalizationContext(pinned_futures_ids={202})) is False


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
    assert is_new_discover_reader(PersonalizationContext(recent_seen_event_at={12: NOW})) is True
    assert is_new_discover_reader(PersonalizationContext(recent_seen_futures_at={34: NOW})) is True
    assert is_odd_discover_card({"type": "bundle", "data": {"id": "custom:1", "kicker": "ODD · STRANGE"}}) is True
    assert is_odd_discover_card({"type": "bundle", "data": {"id": "custom:2", "tag": "ODD"}}) is True


class _RouteSeededRedis:
    """In-memory shared Redis stand-in recording get/mget/setex for route tests."""

    def __init__(self, contents: dict[str, str] | None = None):
        self.contents = dict(contents or {})
        self.gets: list[str] = []
        self.setex_calls: list[tuple[str, int, str]] = []

    async def mget(self, keys):
        return [await self.get(key) for key in keys]

    async def get(self, key):
        self.gets.append(key)
        return self.contents.get(key)

    async def setex(self, key, ttl, value):
        self.setex_calls.append((key, ttl, value))
        self.contents[key] = value
        return True


def _empty_route_session():
    session = AsyncMock()
    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    empty.scalars.return_value.first.return_value = None
    empty.scalar_one_or_none.return_value = None
    empty.scalar.return_value = 0
    empty.fetchall.return_value = []
    empty.all.return_value = []
    empty.first.return_value = None
    session.execute = AsyncMock(return_value=empty)
    session.rollback = AsyncMock()
    return session


def _route_futures_item(
    fid: int,
    name: str,
    *,
    category: str,
    score: float,
) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": score,
        "reason": name,
        "headline": name,
        "data": {
            "id": fid,
            "name": name,
            "status": "open",
            "category": category,
            "llm_sport_category": category,
            "market_tier": 1,
            "top_outcomes": [{"id": fid * 10, "name": "Yes", "probability": 0.45}],
            "group_id": f"route-g:{fid}",
            "story_key": f"route-story:{fid}",
        },
    }


def _cold_build_futures_pool(count: int = 65) -> list[dict]:
    cats = ("entertainment", "football", "tech", "basketball", "baseball", "soccer")
    items: list[dict] = [
        _route_futures_item(
            70001,
            "Will the U.S. confirm that aliens exist?",
            category="odd",
            score=99.0,
        )
    ]
    for idx in range(1, count):
        cat = cats[idx % len(cats)]
        items.append(
            _route_futures_item(
                70100 + idx,
                f"Outcome Question {idx}?",
                category=cat,
                score=98.0 - idx * 0.25,
            )
        )
    return items


async def _drive_phone_feed(
    *,
    redis: _RouteSeededRedis,
    monkeypatch: pytest.MonkeyPatch,
    ctx: PersonalizationContext,
    query: str = "/api/feed?limit=50&offset=0&event_pct=0.15",
    headers: dict[str, str] | None = None,
    user=None,
    futures_pool: list[dict] | None = None,
    odd_machinery_card: dict | None = None,
):
    from app.main import app

    session = _empty_route_session()

    async def _mock_get_db():
        yield session

    async def _mock_user():
        return user

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_user

    monkeypatch.setattr(rc, "schedule_background", lambda coro: coro.close())
    monkeypatch.setattr(rc, "get_shared_async_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(
        "app.routes.feed._load_personalization_context",
        AsyncMock(return_value=ctx),
    )

    if odd_machinery_card is not None:
        monkeypatch.setattr(
            "app.routes.containers.containers_read_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.utils.not_trading.drop_not_trading_roundup_members",
            AsyncMock(side_effect=lambda _db, cards, *_a, **_kw: cards),
        )
        monkeypatch.setattr(
            "app.utils.roundup_containers.ensure_optional_roundup_candidates",
            lambda: None,
        )

        async def _prod_odd(_db, *, now=None):
            obs_iso = datetime.now(timezone.utc).isoformat()
            rows = [
                {"market_id": 9101, "outcome_id": 1, "label": "Mars", "probability": 0.35},
                {"market_id": 9102, "outcome_id": 2, "label": "Venus", "probability": 0.25},
                {"market_id": 9103, "outcome_id": 3, "label": "Europa", "probability": 0.15},
            ]
            return RoundupMembers(
                members=[
                    {"type": "market", "id": 9101, "destination": "/futures/9101", "card": {"id": 9101, "name": "Mars", "probability": 0.35, "price_observed_at": obs_iso}},
                    {"type": "market", "id": 9102, "destination": "/futures/9102", "card": {"id": 9102, "name": "Venus", "probability": 0.25, "price_observed_at": obs_iso}},
                    {"type": "market", "id": 9103, "destination": "/futures/9103", "card": {"id": 9103, "name": "Europa", "probability": 0.15, "price_observed_at": obs_iso}},
                ],
                rows=rows,
                title="Long Shots",
                kicker="ODD · LONG SHOTS",
                destination_href="/collections/machinery-long-shots",
                covered_market_ids=(9101, 9102, 9103),
                machinery_card={
                    "slug": "machinery-long-shots",
                    "stage": "public",
                    "form_id": "contender_spotlight",
                    "rows": rows,
                },
            )

        p_odd = RoundupProducer(
            slug="machinery-long-shots",
            name="Long Shots",
            kind="roundup",
            category="ODD",
            section_title="Long Shots",
            footer="",
            produce=_prod_odd,
            membership="computed-produced",
            relations=("same_subject",),
            level="member",
            rule={"producer": "container_machinery"},
            enabled=lambda: True,
        )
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
            AsyncMock(return_value=(odd_machinery_card, {"slug": p_odd.slug}, 1.0, False)),
        )
        monkeypatch.setattr(
            "app.utils.roundup_containers.evaluate_roundup_producer",
            AsyncMock(return_value=(odd_machinery_card, {"slug": p_odd.slug})),
        )

    pool = list(futures_pool) if futures_pool is not None else _cold_build_futures_pool()
    with (
        patch("app.main.init_db", new_callable=AsyncMock),
        patch("app.routes.feed._score_futures", new=AsyncMock(return_value=pool)),
        patch("app.routes.feed._score_sports_mode_futures", new=AsyncMock(return_value=[])),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(query, headers=headers or {})

    app.dependency_overrides.clear()
    return resp


@pytest.mark.asyncio
async def test_get_feed_phone_query_cold_build_defers_odd_for_new_and_swiped_readers_not_followers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change 1 & Change 2 end-to-end through GET /api/feed with no `mode` param (`limit=50&offset=0&event_pct=0.15`)."""
    monkeypatch.setattr(
        "app.routes.feed.apply_discover_display_chain",
        lambda items, **kw: (items, {"reviewed_filtered_count": 0}),
    )
    odd_card = _roundup(
        "machinery-long-shots",
        "Long Shots",
        kicker="ODD · LONG SHOTS",
        category="ODD",
        member_ids=[9101, 9102, 9103],
        score=99.5,
    )
    for _ch in odd_card["data"]["items"]:
        _ch["data"]["probability"] = 0.35
        _ch["data"]["price_observed_at"] = datetime.now(timezone.utc).isoformat()
    odd_card["data"]["roundup"]["machinery_card"] = {
        "slug": "machinery-long-shots",
        "stage": "public",
        "form_id": "contender_spotlight",
        "rows": odd_card["data"]["roundup"]["rows"],
    }
    # Build a pool of rich groups + singles matching opening_mix expectations.
    pool = [
        _theme("story:ai", "AI", [8001, 8002], score=97.0),
        _theme("story:ipo_markets", "IPO Markets", [8003, 8004], score=96.0),
        _roundup("roundup-oscars", "Oscars", kicker="ENTERTAINMENT · OSCARS", category="entertainment", member_ids=[8005, 8006], score=95.0),
        _roundup("roundup-bonds", "James Bond", kicker="ENTERTAINMENT · BOND", category="entertainment", member_ids=[8007, 8008], score=94.0),
        _roundup("roundup-cfp", "CFP", kicker="SPORTS · CFB", category="football", member_ids=[8009, 8010], score=93.0),
        *_cold_build_futures_pool(55),
    ]

    for reader_label, reader_user, reader_headers, reader_ctx in (
        ("new_guest", None, {"x-session-id": "guest-cold-14204"}, PersonalizationContext()),
        ("new_signed_in", MagicMock(id=7), {}, PersonalizationContext(is_authenticated=True)),
        (
            "new_guest_with_impressions_and_swipes",
            None,
            {"x-session-id": "guest-swiped-14204"},
            PersonalizationContext(
                recent_seen_futures_ids={70101},
                recent_seen_keys={"futures:70101"},
                discover_category_affinities={"entertainment": 0.15},
                recent_dismissed_futures_ids={70102},
            ),
        ),
    ):
        resp = await _drive_phone_feed(
            redis=_RouteSeededRedis(),
            monkeypatch=monkeypatch,
            ctx=reader_ctx,
            query="/api/feed?limit=50&offset=0&event_pct=0.15&machinery=1",
            headers=reader_headers,
            user=reader_user,
            futures_pool=pool,
            odd_machinery_card=odd_card,
        )
        assert resp.status_code == 200, reader_label
        items = resp.json()["items"]
        assert len(items) == 50, reader_label
        assert all(not is_odd_discover_card(it) for it in items[:3]), (
            f"{reader_label} saw Odd card in seats 1..3: {_deck_identity(items[:4])}"
        )
        assert any(
            (it.get("data") or {}).get("id") == "roundup:machinery-long-shots"
            for it in items[3:]
        ), f"{reader_label} lost machinery-long-shots instead of moving it to seat 4+"

    # Returning/personalized direction (1 follow): gets exact master order (Odd card stays in seats 1..3).
    follower_resp = await _drive_phone_feed(
        redis=_RouteSeededRedis(),
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={12: {"follow"}}, is_authenticated=True),
        query="/api/feed?limit=50&offset=0&event_pct=0.15&machinery=1",
        user=MagicMock(id=42),
        futures_pool=pool,
        odd_machinery_card=odd_card,
    )
    assert follower_resp.status_code == 200
    follower_items = follower_resp.json()["items"]
    assert any(is_odd_discover_card(it) for it in follower_items[:3])


@pytest.mark.asyncio
async def test_get_feed_phone_query_prewarmed_page_base_new_guest_vs_follower_both_directions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change 1 + Done-when 3 on the prewarmed page-base path (no `mode`, `limit=50&offset=0&event_pct=0.15`)."""
    # The follower half pins "the Odd deferral leaves this reader's order alone", so the
    # later taste order is off here. It has its own tests.
    monkeypatch.setenv("DISCOVER_TASTE_MIX_ENABLED", "0")
    monkeypatch.setattr(
        "app.routes.feed.apply_discover_display_chain",
        lambda items, **kw: (items, {"reviewed_filtered_count": 0}),
    )
    prewarm_deck = [
        _seat_marked(_roundup("machinery-long-shots", "Long Shots", kicker="ODD · LONG SHOTS", category="ODD", member_ids=[9201, 9202], score=99.0)),
        _theme("story:ai", "AI", [9203, 9204], score=98.0),
        _seat_marked(_roundup("machinery-chess-milestones-and-curiosities", "Chess", kicker="ODD · CHESS", category="ODD", member_ids=[9205, 9206], score=97.0)),
        _seat_marked(_roundup("roundup-oscars", "Oscars", kicker="ENTERTAINMENT · OSCARS", category="entertainment", member_ids=[9207, 9208], score=96.0)),
        _theme("story:ipo_markets", "IPO", [9209, 9210], score=95.0),
        _seat_marked(_roundup("roundup-cfp", "CFP", kicker="SPORTS · CFB", category="football", member_ids=[9211, 9212], score=94.0)),
        _seat_marked(_roundup("roundup-bonds", "Bond", kicker="ENTERTAINMENT · BOND", category="entertainment", member_ids=[9213, 9214], score=93.0)),
        _theme("story:middle_east_conflict", "Middle East", [9215, 9216], score=92.0),
        *_cold_build_futures_pool(52)[1:],
    ]
    probe_redis = _RouteSeededRedis()
    # Trigger once with empty redis to discover the exact mach_pb_key used by the route.
    await _drive_phone_feed(
        redis=probe_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?limit=50&offset=0&event_pct=0.15&machinery=1",
        headers={"x-session-id": "probe-key"},
        futures_pool=_cold_build_futures_pool(55),
    )
    pb_key = next(k for k in probe_redis.gets if ":pagebase:" in k and not k.endswith(":stale") and not k.endswith(":machinery"))
    mach_pb_key = feed_machinery_page_base_key(pb_key)

    prewarm_payload = {
        "items": prewarm_deck,
        "total": len(prewarm_deck),
        FEED_PAGE_BASE_BUILT_AT_FIELD: NOW.timestamp(),
    }
    shared_redis = _RouteSeededRedis({mach_pb_key: json.dumps(prewarm_payload)})

    guest_resp = await _drive_phone_feed(
        redis=shared_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?limit=50&offset=0&event_pct=0.15&machinery=1",
        headers={"x-session-id": "guest-prewarm-hit"},
        futures_pool=_cold_build_futures_pool(10),  # proves route served prewarm_deck, not cold futures
    )
    assert guest_resp.status_code == 200
    assert guest_resp.headers["x-feed-cache"] == "page_base_hit"
    guest_items = guest_resp.json()["items"]
    assert all(not is_odd_discover_card(it) for it in guest_items[:3])
    assert any((it.get("data") or {}).get("id") == "roundup:machinery-long-shots" for it in guest_items[3:10])
    assert Counter(_deck_identity(guest_items)) == Counter(_deck_identity(prewarm_deck[:50]))

    # Reader with 1 follow skips shared prewarmed page and gets master's order unchanged.
    follower_resp = await _drive_phone_feed(
        redis=shared_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={1: {"follow"}}, is_authenticated=True),
        query="/api/feed?limit=50&offset=0&event_pct=0.15&machinery=1",
        user=MagicMock(id=42),
        futures_pool=_cold_build_futures_pool(55),
    )
    assert follower_resp.status_code == 200
    assert follower_resp.headers["x-feed-cache"] == "miss"
    follower_items = follower_resp.json()["items"]
    assert (follower_items[0].get("data") or {}).get("id") == 70001
    assert is_odd_discover_card(follower_items[0])


@pytest.mark.asyncio
@pytest.mark.usefixtures("opening_seating_off")
async def test_get_feed_page_two_never_reorders_seats_51_to_53_and_pages_cover_deck_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change 3: `offset=50` returns master's page 2 untouched (even with an Odd card at seat 51), and pages 1+2 hold each card once."""
    monkeypatch.setattr(
        "app.routes.feed.apply_discover_display_chain",
        lambda items, **kw: (items, {"reviewed_filtered_count": 0}),
    )
    deck = [
        _route_futures_item(80000, "Mars trip before 2027?", category="odd", score=100.0),
        _route_futures_item(80001, "NFL Super Bowl Winner", category="football", score=99.0),
        _route_futures_item(80002, "Bigfoot found in 2026?", category="odd", score=98.0),
    ]
    cats = ("entertainment", "football", "tech", "basketball", "baseball")
    for idx in range(3, 65):
        if idx == 50:  # Seat 51 (first card of page 2)!
            deck.append(_route_futures_item(80050, "Aliens reveal by Dec 2026?", category="odd", score=40.0))
        else:
            deck.append(
                _route_futures_item(
                    80000 + idx,
                    f"Non-odd card {idx}",
                    category=cats[idx % len(cats)],
                    score=97.0 - idx * 0.5,
                )
            )

    # Master (follower) pages 1 and 2
    master_p1 = await _drive_phone_feed(
        redis=_RouteSeededRedis(),
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={1: {"follow"}}, is_authenticated=True),
        query="/api/feed?limit=50&offset=0&event_pct=0.15",
        user=MagicMock(id=99),
        futures_pool=deck,
    )
    master_p2 = await _drive_phone_feed(
        redis=_RouteSeededRedis(),
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={1: {"follow"}}, is_authenticated=True),
        query="/api/feed?limit=50&offset=50&event_pct=0.15",
        user=MagicMock(id=99),
        futures_pool=deck,
    )
    assert master_p1.status_code == 200 and master_p2.status_code == 200
    master_p2_ids = _deck_identity(master_p2.json()["items"])
    assert master_p2_ids[0] == ("futures", 80050)

    # New guest pages 1 and 2 sharing Redis page_base
    guest_redis = _RouteSeededRedis()
    guest_p1 = await _drive_phone_feed(
        redis=guest_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?limit=50&offset=0&event_pct=0.15",
        headers={"x-session-id": "guest-page-check"},
        futures_pool=deck,
    )
    guest_p1_body = guest_p1.json()
    guest_p2_url = "/api/feed?limit=50&offset=50&event_pct=0.15"
    if guest_p1_body.get("edition"):
        guest_p2_url += f"&edition={guest_p1_body['edition']}"
    guest_p2 = await _drive_phone_feed(
        redis=guest_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query=guest_p2_url,
        headers={"x-session-id": "guest-page-check"},
        futures_pool=deck,
    )
    assert guest_p1.status_code == 200 and guest_p2.status_code == 200
    g1_items = guest_p1_body["items"]
    g2_items = guest_p2.json()["items"]

    assert all(not is_odd_discover_card(it) for it in g1_items[:3])
    assert is_odd_discover_card(g1_items[3])
    assert _deck_identity(g2_items) == master_p2_ids, "Page 2 must match master's page 2 untouched (seat 51 stays first)"

    combined = _deck_identity(g1_items) + _deck_identity(g2_items)
    assert len(combined) == len(deck)
    assert len(set(combined)) == len(deck)
    assert Counter(combined) == Counter(_deck_identity(deck))


@pytest.mark.asyncio
@pytest.mark.usefixtures("opening_seating_on")
async def test_get_feed_page_two_seated_never_reorders_seat_51_and_covers_deck_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change 3 on seated Discover (`opening_seating_on`): `offset=50` returns master's page 2 untouched and pages 1+2 cover every card once."""
    monkeypatch.setattr(
        "app.routes.feed.apply_discover_display_chain",
        lambda items, **kw: (items, {"reviewed_filtered_count": 0}),
    )
    deck = [
        _seat_marked(_roundup("machinery-long-shots", "Long Shots", kicker="ODD · LONG SHOTS", category="ODD", member_ids=[9501, 9502], score=99.5)),
        _theme("story:ai", "AI", [9503, 9504], score=98.5),
        _seat_marked(_roundup("roundup-oscars", "Oscars", kicker="ENTERTAINMENT · OSCARS", category="entertainment", member_ids=[9505, 9506], score=97.5)),
        _theme("story:ipo_markets", "IPO Markets", [9507, 9508], score=96.5),
        _seat_marked(_roundup("roundup-cfp", "CFP", kicker="SPORTS · CFB", category="football", member_ids=[9509, 9510], score=95.5)),
        _seat_marked(_roundup("roundup-bonds", "James Bond", kicker="ENTERTAINMENT · BOND", category="entertainment", member_ids=[9511, 9512], score=94.5)),
        _seat_marked(_roundup("roundup-space", "Space Race", kicker="TECH · SPACE", category="tech", member_ids=[9513, 9514], score=93.5)),
        _seat_marked(_roundup("roundup-game-awards", "Game Awards", kicker="ENTERTAINMENT · GAMES", category="entertainment", member_ids=[9515, 9516], score=92.5)),
        _seat_marked(_roundup("roundup-fed", "Fed Rates", kicker="ECONOMICS · FED", category="economics", member_ids=[9517, 9518], score=91.5)),
        _theme("story:middle_east_conflict", "Middle East", [9519, 9520], score=90.5),
    ]
    cats = ("entertainment", "football", "tech", "basketball", "baseball")
    for idx in range(len(deck), 65):
        if idx == 50:  # Seat 51 (first card of page 2)!
            deck.append(_route_futures_item(85050, "Aliens reveal by Dec 2026?", category="odd", score=40.0))
        else:
            deck.append(
                _route_futures_item(
                    85000 + idx,
                    f"Seated non-odd card {idx}",
                    category=cats[idx % len(cats)],
                    score=89.0 - idx * 0.5,
                )
            )

    master_redis = _RouteSeededRedis()
    master_p1 = await _drive_phone_feed(
        redis=master_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={1: {"follow"}}, is_authenticated=True),
        query="/api/feed?limit=50&offset=0&event_pct=0.15",
        user=MagicMock(id=99),
        futures_pool=deck,
    )
    master_p1_body = master_p1.json()
    master_p2_url = "/api/feed?limit=50&offset=50&event_pct=0.15"
    if master_p1_body.get("edition"):
        master_p2_url += f"&edition={master_p1_body['edition']}"
    master_p2 = await _drive_phone_feed(
        redis=master_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(team_relations={1: {"follow"}}, is_authenticated=True),
        query=master_p2_url,
        user=MagicMock(id=99),
        futures_pool=deck,
    )
    assert master_p1.status_code == 200 and master_p2.status_code == 200
    assert is_odd_discover_card(master_p1_body["items"][0])
    master_p2_ids = _deck_identity(master_p2.json()["items"])
    assert master_p2_ids[0] == ("futures", 85050)

    guest_redis = _RouteSeededRedis()
    guest_p1 = await _drive_phone_feed(
        redis=guest_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?limit=50&offset=0&event_pct=0.15",
        headers={"x-session-id": "guest-seated-page-check"},
        futures_pool=deck,
    )
    guest_p1_body = guest_p1.json()
    guest_p2_url = "/api/feed?limit=50&offset=50&event_pct=0.15"
    if guest_p1_body.get("edition"):
        guest_p2_url += f"&edition={guest_p1_body['edition']}"
    guest_p2 = await _drive_phone_feed(
        redis=guest_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query=guest_p2_url,
        headers={"x-session-id": "guest-seated-page-check"},
        futures_pool=deck,
    )
    assert guest_p1.status_code == 200 and guest_p2.status_code == 200
    g1_items = guest_p1_body["items"]
    g2_items = guest_p2.json()["items"]

    assert all(not is_odd_discover_card(it) for it in g1_items[:3])
    assert any((it.get("data") or {}).get("id") == "roundup:machinery-long-shots" for it in g1_items[3:10])
    assert _deck_identity(g2_items) == master_p2_ids, "Seated page 2 must match master's page 2 untouched (seat 51 stays first)"

    combined = _deck_identity(g1_items) + _deck_identity(g2_items)
    assert len(combined) == len(deck)
    assert len(set(combined)) == len(deck)
    assert Counter(combined) == Counter(_deck_identity(deck))
