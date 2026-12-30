"""#13608: the quick price refresh does not call a card updated when it held its chances back.

A game with a draw shows home, draw and away together or not at all. When one of the
three is missing the refresh sends three empty chances, and said "updated" all the same.
"""

from unittest.mock import AsyncMock

import pytest

from app.routes import feed
from app.routes import feed_prices as route
from tests.test_feed_price_cards_9515 import NOW, event, result

HOME_ONLY = {"kalshi": {"value": 0.62, "updated_at": NOW.isoformat()}}


async def _card(monkeypatch, *, sport, status="scheduled", books=None):
    """One card through the real refresh. ``books``: the sportsbooks' (home, away)."""
    game = event()
    game.sport.key = sport
    game.status = status
    if books:
        game.opening_home_probability, game.opening_away_probability = books
    if status == "live":
        game.home_score, game.away_score = 1, 0
        game.period, game.game_clock = "1st Half", "31'"
    db = AsyncMock()
    db.execute.return_value = result([game])
    monkeypatch.setattr(
        route,
        "folded_probability_sources_with_revision",
        AsyncMock(return_value=(HOME_ONLY, {"1": 9})),
    )
    monkeypatch.setattr(feed, "enrich_event_team_data", AsyncMock())
    items, said = await route._event_cards(db, [1], NOW)
    return items[0]["data"], said["event-1"]


@pytest.mark.asyncio
async def test_a_coming_match_without_its_draw_is_withheld(monkeypatch):
    data, said = await _card(monkeypatch, sport="soccer_epl")

    assert data["hero_probability"] is data["hero_probability_draw"] is None
    assert set(data["current_odds"].values()) & {0.62, 0.38} == set()
    assert said == "withheld"


@pytest.mark.asyncio
async def test_a_match_with_all_three_chances_is_updated(monkeypatch):
    data, said = await _card(monkeypatch, sport="soccer_epl", books=(0.6, 0.15))

    chances = [data[f"hero_probability{side}"] for side in ("", "_draw", "_away")]
    assert sum(chances) == pytest.approx(1) and chances[0] == pytest.approx(0.62)
    assert said == "updated"


@pytest.mark.asyncio
async def test_a_live_match_stays_updated_because_its_score_is(monkeypatch):
    """The league and event lists drop a withheld card whole, its score and clock too."""
    data, said = await _card(monkeypatch, sport="soccer_epl", status="live")

    assert data["hero_probability_draw"] is None
    assert (data["home_score"], data["away_score"]) == (1, 0)
    assert said == "updated"


@pytest.mark.asyncio
async def test_a_sport_without_a_draw_is_untouched(monkeypatch):
    data, said = await _card(monkeypatch, sport="americanfootball_nfl")

    assert data["hero_probability"] == pytest.approx(0.62)
    assert said == "updated"
