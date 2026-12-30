"""#9083: a pinned mark that copied a refused first price is no mark.

The pin before the first pitch copies the leg's price. Pins written before the
writer's own check (#9083) could copy the middle of an empty book, and the page
kept printing it ("marked 48% and it hit") after the opening itself was refused
when read (#13511). Names, ids and numbers are invented.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies.auth import get_optional_user
from app.routes import events
from app.services.database import get_db, get_db_rw
from tests.integration.test_route_events_seeded import (
    _make_event,
    _make_event_detail_session,
    _make_futures_market,
    _make_outcome,
)

# A game that began an hour ago, whatever the day of the run.
START = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)


def _pin(marks, start=START):
    at = (start - timedelta(minutes=6)).isoformat()
    return {
        "pregame_mark": {
            "captured_at": at,
            "price_observed_at": at,
            "commence_time": start.isoformat(),
            "outcomes": marks,
        }
    }


def _mark(pinned, opening, opening_over, *, over=True, under=False):
    return events._resolve_pregame_mark_with_source(
        SimpleNamespace(market_metadata=_pin({"7": pinned})),
        SimpleNamespace(id=7, opening_probability=opening),
        over,
        under,
        opening_over,
        START,
    )


@pytest.mark.parametrize("opening", [0.48, Decimal("0.480000")])
@pytest.mark.parametrize("over, under", [(True, False), (False, True)])
def test_a_pin_that_copied_a_refused_first_price_is_no_mark(opening, over, under):
    # The callers hand over None for an opening they refused.
    assert _mark(0.48, opening, None, over=over, under=under) == (None, None)


@pytest.mark.parametrize(
    "pinned, opening, opening_over, expected",
    [
        pytest.param(0.31, 0.48, None, 0.31, id="the price moved before the game"),
        pytest.param(0.48, 0.48, 0.48, 0.48, id="the first price was sound"),
        pytest.param(0.48, None, None, 0.48, id="no first price is stored"),
        pytest.param(0.0, 0.0, 0.0, 0.0, id="a sound zero"),
    ],
)
def test_every_other_pin_stays(pinned, opening, opening_over, expected):
    assert _mark(pinned, opening, opening_over) == (expected, "kickoff_pin")


def test_an_unreadable_pin_still_falls_back_to_the_opening():
    assert _mark("n/a", 0.4, 0.4) == (0.4, "opening")


@pytest.mark.asyncio
async def test_the_game_page_prints_no_mark_for_that_leg_only(monkeypatch):
    from app.main import app

    start = datetime.now(UTC) - timedelta(hours=1)
    event = _make_event(
        id=15419083,
        home_team="New York Yankees",
        away_team="Boston Red Sox",
        status="live",
        sport_key="baseball_mlb",
        home_score=3,
        away_score=3,
    )
    event.llm_league = "MLB"
    event.period = "Bot 8th"
    event.commence_time = start
    markets, legs = [], []
    for market_id, name in ((1901, "Extra Innings"), (1902, "Walk-off Win")):
        market = _make_futures_market(
            id=market_id, name=f"Boston at New York: {name}", source="kalshi"
        )
        market.status = "open"
        market.event_id = event.id
        market.market_metadata = _pin({str(market_id * 10): 0.48}, start)
        leg = _make_outcome(
            id=market_id * 10, market_id=market_id, name="Yes", probability=0.31
        )
        leg.opening_probability = 0.48
        markets.append(market)
        legs.append(leg)

    async def refused(_db, _outcomes, _markets):
        return {19010}

    async def session():
        yield _make_event_detail_session(event=event, futures=markets, outcomes=legs)

    async def nobody():
        return None

    monkeypatch.setattr(events, "load_unsupported_opening_ids", refused)
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    monkeypatch.setitem(app.dependency_overrides, get_db_rw, session)
    monkeypatch.setitem(app.dependency_overrides, get_optional_user, nobody)
    events._game_markets_cache.clear()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            answer = await client.get(f"/api/events/{event.id}/game-markets")
    finally:
        events._game_markets_cache.clear()
    assert answer.status_code == 200
    rows = {row["market_name"].split(": ")[1]: row for row in answer.json()["other"]}
    assert rows["Extra Innings"]["probability"] == 0.31
    assert rows["Extra Innings"]["pregame_mark"] is None
    assert rows["Walk-off Win"]["pregame_mark"] == 0.48
