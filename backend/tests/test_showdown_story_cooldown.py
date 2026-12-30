"""Synthetic Showdown deals, including a bank rotation between rematches."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.models.models import GuessRodeoCard
from app.routes import guess_showdown as showdown
from app.utils import guess_rodeo_bank, live_taste_model
from app.utils.showdown_card_memory import split_by_memory
from tests.test_guess_rodeo_bank_and_route_14919 import _make_session, _seed_market
from tests.test_showdown_card_memory_16428 import _bank, world as world


def test_cluster_window_is_twenty_per_player_and_exact_ids_always_count():
    first, sibling, fresh = _bank(3)
    sibling["cluster"] = first["cluster"]
    cards = [sibling, first, fresh]
    twenty = [1, *range(10, 29)]
    older = [*twenty, 29]
    for histories in ([twenty, older], [older, twenty]):
        assert split_by_memory(cards, histories, need=2) == ([fresh], [sibling])
    assert split_by_memory(cards, [older], need=2) == ([sibling, fresh], [])
    assert split_by_memory(cards, [twenty], need=3) == ([fresh, sibling], [first])


@pytest.mark.parametrize("score", [False, True])
@pytest.mark.parametrize("fresh_count", [7, 9, 10])
def test_taste_and_topic_spread_cannot_swap_out_fresher_cards(monkeypatch, score, fresh_count):
    first, sibling, other, *fresh = _bank(3 + fresh_count)
    first["market_name"] = "Super Bowl Winner"
    sibling["market_name"] = other["market_name"] = "NFL Champion"
    for card in fresh:
        card["topic"] = "Sports"
    monkeypatch.setattr(showdown._SYSTEM_RNG, "shuffle", lambda cards: None)
    monkeypatch.setattr(live_taste_model, "is_live_taste_scoring_enabled", lambda: score)
    monkeypatch.setattr(
        live_taste_model, "score_standalone_taste", lambda text, topic: float(topic != "Sports")
    )
    selected = showdown._select_round_cards([first, sibling, other, *fresh], histories=[[1]])
    ids = [c["card_id"] for c in selected]
    assert len(set(ids)) == 10
    assert {c["card_id"] for c in fresh} <= set(ids)
    if fresh_count == 7:
        assert ids[-1] == 1
    else:
        assert 1 not in ids
        assert not {2, 3}.intersection(ids[:fresh_count])


@pytest.mark.asyncio
async def test_rematch_keeps_story_when_the_seen_id_leaves_the_bank(world, monkeypatch):
    monkeypatch.setattr(showdown._SYSTEM_RNG, "shuffle", lambda cards: None)
    code = await world.create()
    token = await world.play(code)
    seen = set(world.cards(code))
    old = next(c for c in world.bank if c["card_id"] in seen)
    world.bank[:] = [c for c in world.bank if c["card_id"] not in seen]
    sibling = world.bank[0]
    sibling["cluster"] = old["cluster"]
    child = await world.rematch(code, token)
    assert sibling["card_id"] not in world.cards(child)


@pytest.mark.asyncio
@pytest.mark.parametrize("inactive", [False, True])
async def test_showdown_uses_board_metadata_even_for_seen_ids_outside_the_deal(monkeypatch, inactive):
    now = datetime(2024, 1, 10, 12, tzinfo=timezone.utc)
    db, sync = _make_session()
    monkeypatch.setattr(
        guess_rodeo_bank, "_blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())
    )
    try:
        for mid, name, venue in [(1, "Super Bowl Winner", "kalshi"), (2, "NFL Champion", "polymarket")]:
            outcome = _seed_market(
                sync, market_id=mid, name=name, source=venue, probability=0.43,
                metadata=None, last_updated=now,
            )
            sync.add(GuessRodeoCard(
                id=mid, market_id=mid, outcome_id=outcome.id, topic="Sports",
                prompt="Harbor Owls win the title.", sub="Playoffs begin next month.",
                tags={}, active=True, version=1,
            ))
        sync.commit()
        ordinary = await guess_rodeo_bank.load_served_rodeo_cards(db, include_all=True, now_utc=now)
        assert [c["cluster"] for c in ordinary["cards"]] == ["market:1", "market:2"]
        assert "recent_clusters" not in ordinary
        if inactive:
            sync.get(GuessRodeoCard, 2).active = False
            sync.commit()
        bank = await guess_rodeo_bank.load_served_rodeo_cards(
            db, include_all=True, now_utc=now, limit=2 if inactive else 1, showdown_recent_ids={2}
        )
        assert [c["card_id"] for c in bank["cards"]] == [1]
        assert bank["recent_clusters"] == [bank["cards"][0]["cluster"]]
    finally:
        sync.close()
