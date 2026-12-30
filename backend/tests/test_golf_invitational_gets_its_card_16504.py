"""#16504 — a tournament called "... Invitational" gets its card on the golf page.

The word "invitational" stood in the list that keeps side markets out of the
winner field. It was put there for one venue market, "Augusta National
Invitational", which asks who will take part. It also refused every tournament
with the word in its name, so `/categories/golf` had no winner market for it and
drew no card.

Every tournament and player here is made up, except the name of that one market.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes import golf

FIELD = (
    ("Ann Archer", 0.40),
    ("Cal Chipper", 0.30),
    ("Dee Driver", 0.18),
    ("Eli Green", 0.12),
)
#: Who will take part: nearly everybody, so the prices sum far over one.
TAKING_PART = tuple((name, 0.90) for name, _ in FIELD) + (("Fay Fairway", 0.85),)


def _market(mid: int, name: str, players) -> SimpleNamespace:
    return SimpleNamespace(
        id=mid,
        name=name,
        source="kalshi",
        external_id=f"KXPGATOUR-HP{mid}",
        outcomes=[
            SimpleNamespace(
                id=mid * 100 + n,
                name=player,
                current_probability=price,
                current_yes_bid=price - 0.01,
                current_yes_ask=price + 0.01,
                opening_probability=None,
                probability_change_24h=None,
            )
            for n, (player, price) in enumerate(players)
        ],
        commence_time=None,
        resolution_date=None,
        status="open",
        llm_sport_category="golf",
        market_tier=1,
        market_metadata=None,
        mutually_exclusive=players is FIELD,
    )


async def _golf_page(monkeypatch, *markets) -> dict[str, dict]:
    """The golf page's own build over these stored markets, by tournament name."""
    stored, nothing = MagicMock(), MagicMock()
    stored.scalars.return_value.unique.return_value.all.return_value = list(markets)
    nothing.__iter__ = lambda _self: iter(())
    answers = iter([stored])

    async def _execute(*_args, **_kwargs):
        return next(answers, nothing)

    async def _no_schedule():
        return []

    monkeypatch.setattr(golf, "_get_golf_schedule", _no_schedule)
    session = AsyncMock()
    session.execute.side_effect = _execute
    page = await golf.get_golf(db=session)
    return {t["name"]: t for t in page["tournaments"]}


@pytest.mark.parametrize("kind", ["Invitational", "Open", "Classic", "Championship"])
async def test_the_word_in_the_name_makes_no_difference(monkeypatch, kind):
    cards = await _golf_page(
        monkeypatch, _market(1, f"Harbor Point {kind} Winner", FIELD)
    )
    (card,) = cards.values()
    assert kind in card["name"]
    assert {g["name"]: g["probability"] for g in card["golfers"]} == dict(FIELD)


async def test_who_takes_part_is_still_no_winner_field(monkeypatch):
    """Alone it makes no card, and beside the winner market it changes no chance."""
    for name in (
        "Augusta National Invitational",
        "Golfers to compete in the Harbor Point Invitational",
        "Who will participate in the Harbor Point Invitational",
    ):
        assert await _golf_page(monkeypatch, _market(1, name, TAKING_PART)) == {}

    cards = await _golf_page(
        monkeypatch,
        _market(1, "Harbor Point Invitational Winner", FIELD),
        _market(2, "Golfers to compete in the Harbor Point Invitational", TAKING_PART),
    )
    chances = [
        {g["name"]: g["probability"] for g in card["golfers"]}
        for card in cards.values()
        if card["golfers"]
    ]
    assert chances == [dict(FIELD)]


@pytest.mark.parametrize(
    "side_market",
    [
        "Harbor Point Invitational Top 10",
        "Harbor Point Invitational - Make the Cut",
        "Harbor Point Invitational End of Round 2 Leader",
        "Harbor Point Invitational Hole-in-One",
        "Harbor Point Invitational Winning Score",
        "Harbor Point Invitational Margin of Victory",
        "Harbor Point Invitational: Nationality of Winner",
    ],
)
def test_the_side_markets_of_an_invitational_stay_out(side_market):
    assert golf._NON_WINNER_MARKET_RE.search(side_market)


def test_its_chart_and_its_discover_card_read_the_same_field():
    from app.routes.feed import _tournament_blended_market_ids

    name = "Harbor Point Invitational Winner"
    assert golf._is_phase1_winner_candidate(
        name, "harbor_point_invitational", "harbor_point_invitational"
    )
    card = {"market_ids": [1, 2], "market_names": [name, f"{name}'s Tour"]}
    assert _tournament_blended_market_ids(card) == {1}
