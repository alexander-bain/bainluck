"""Server deck ordering on synthetic, offline Rodeo cards."""

from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.utils import guess_rodeo_bank as bank
from app.utils.behavioral_taste_signals import (
    GameCardRatingCounts,
    build_behavioral_taste_profile,
)
from app.utils.live_taste_model import LIVE_TASTE_SCORING_ENABLED_ENV


@pytest.mark.asyncio
async def test_rank_eligible_rodeo_cards_before_limit_and_only_for_current_version(
    monkeypatch,
):
    now = datetime(2018, 1, 1, tzinfo=UTC)
    rows = []
    outcomes = []
    for cid, prompt in enumerate(
        (
            "Harbor reserve guard records three rebounds in the 2018 opener",
            "Harbor Owls win the 2018 NBA Finals",
            "Harbor Owls win the 2018 NBA Finals",  # Exact score tie.
            "Harbor Owls win the 2018 World Cup",
        ),
        start=1,
    ):
        card = bank.GuessRodeoCard(
            id=cid,
            market_id=cid,
            outcome_id=cid,
            topic="Sports",
            prompt=prompt,
            sub="",
            tags={"source": bank.DAILY_STOCK_TAG_SOURCE},
            version=2,
        )
        rows.append((card, bank.FuturesMarket(id=cid, name=prompt)))
        outcomes.append(bank.FuturesOutcome(id=cid, market_id=cid, name="Yes"))

    db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: outcomes)),
        scalar=AsyncMock(return_value=None),
    )
    for name, value in (
        ("withheld_price_outcome_ids_for_markets", {c.id: set() for c, _ in rows}),
        ("_blocked_daily_market_ids_today_and_ahead", set()),
        ("_load_thumbs_down_retired_card_ids", set()),
        ("_load_grade_block_entries", {4: ("drop", now, 1)}),
    ):
        monkeypatch.setattr(bank, name, AsyncMock(return_value=value))
    monkeypatch.setattr(bank, "owner_card_rating_for_statement", lambda _: None)
    monkeypatch.setattr(
        bank, "_market_route_outcome_percents", lambda m, *a, **kw: {m.id: 42}
    )

    async def deal(**kwargs):
        reads = db.execute.await_count
        deck = await bank.load_served_rodeo_cards(db, now_utc=now, limit=2, **kwargs)
        assert db.execute.await_count == db.scalars.await_count == reads + 1
        assert db.scalar.await_count == reads + 1
        return deck

    def profiles(version, reason="not_interesting"):
        key = bank.rodeo_card_item_key(2, version)
        return {
            key: build_behavioral_taste_profile(
                key, "rodeo", card_ratings=GameCardRatingCounts(**{reason: 80})
            )
        }

    def ids(payload):
        return [c["card_id"] for c in payload["cards"]]

    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "0")
    original = await deal()
    assert ids(original) == [1, 2]
    assert await deal(behavioral_profiles=profiles(2)) == original
    monkeypatch.delenv(LIVE_TASTE_SCORING_ENABLED_ENV, raising=False)
    ranked = await deal()
    assert ids(ranked) == [2, 3]
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "")
    assert await deal() == ranked
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    assert await deal() == ranked
    assert ranked == await deal(behavioral_profiles=profiles(1))
    assert ids(await deal(behavioral_profiles=profiles(2))) == [3, 2]
    assert ids(await deal(behavioral_profiles=profiles(2, "unknown_subject"))) == [3, 2]
    assert ranked == await deal(behavioral_profiles=profiles(2, "confusing"))
    assert ids(await deal(include_all=True)) == [1, 2]
    assert ids(await deal(include_waiting_reasons=True)) == [1, 2]
    assert ids(await deal(showdown_recent_ids=set())) == [1, 2]


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_confusing_votes_cannot_change_the_last_rodeo_slot(order):
    cards = [
        {"card_id": cid, "version": 2, "prompt": f"Trial {cid}", "sub": ""}
        for cid in order
    ]
    first, second = (bank.rodeo_card_item_key(cid, 2) for cid in (1, 2))
    for confusing in (0, 3):
        profiles = {
            first: build_behavioral_taste_profile(
                first,
                "rodeo",
                card_ratings=GameCardRatingCounts(
                    up=2, down=confusing, confusing=confusing
                ),
            ),
            second: build_behavioral_taste_profile(
                second, "rodeo", card_ratings=GameCardRatingCounts(up=3)
            ),
        }
        deck = bank._rank_rodeo_cards(cards, limit=1, behavioral_profiles=profiles)
        assert [c["card_id"] for c in deck] == [2]


def test_oversubscribed_rodeo_deck_keeps_each_topic_floor(monkeypatch):
    limit = bank.RODEO_MIN_LIVE_CARDS
    floor = bank.RODEO_MIN_PER_TOPIC
    topics = bank.RODEO_TOPICS
    cards = [
        {"topic": topic, "sub": "", "prompt": "Synthetic card"}
        for topic in topics
        for _ in range(limit if topic == topics[0] else floor)
    ]
    # Even when the best scores all belong to the first topic, keep every floor.
    monkeypatch.setattr(
        bank,
        "card_taste_rank_key",
        lambda c, profile: (int(c["topic"] != topics[0]), 0, 0, 0),
    )
    deck = bank._rank_rodeo_cards(cards, limit=limit)
    assert len(deck) == limit
    assert deck[0] is cards[0]
    counts = Counter(c["topic"] for c in deck)
    assert all(counts[topic] >= floor for topic in topics)
