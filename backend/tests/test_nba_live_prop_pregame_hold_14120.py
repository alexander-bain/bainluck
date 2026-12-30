"""Replay #14120 on the player list, Props Script and live grid."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

import pytest

from app.routes import events
from tests.test_event_props_matrix_10236 import _db, _event, _market, _outcome

TIP = datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Quote:
    current: float | None
    pin: float | None
    observed_minute: float | None
    changed_minute: float | None
    pin_minute: float | None = -10
    book: tuple[float, float] | None = None


def _at(minute: float) -> datetime:
    return TIP + timedelta(minutes=minute)


@pytest.fixture
def replay(monkeypatch):
    async def page(player, count, stat, kalshi, polymarket, *, live=True):
        now = _at(75 if live else -1)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        monkeypatch.setattr(events, "datetime", FrozenDateTime)
        event = _event(status="live" if live else "scheduled", commence=TIP)
        event.sport.key = "basketball_nba"
        event.home_team_name, event.away_team_name = "Miami Heat", "Washington Wizards"
        event.period = None
        event.home_score, event.away_score = (72, 63) if live else (None, None)

        series = {"Points": "KXNBAPTS", "Rebounds": "KXNBAREB"}[stat]
        markets, outcomes, observations = [], [], {}
        for mid, source, quote, market_name, outcome_name in (
            (
                51,
                "kalshi",
                kalshi,
                f"Washington vs Miami: {stat}",
                f"{player}: {count}+",
            ),
            (
                52,
                "polymarket",
                polymarket,
                f"{player}: {stat} O/U {count - 0.5}",
                "Over",
            ),
        ):
            if quote is None:
                continue
            oid = mid * 10 + 1
            pin = None
            if quote.pin is not None:
                pin = {
                    "outcomes": {str(oid): quote.pin},
                    "commence_time": TIP.isoformat(),
                }
                if quote.pin_minute is not None:
                    pin["observed_at"] = _at(quote.pin_minute).isoformat()
            market = _market(
                id=mid, name=market_name, source=source, commence=TIP, pin=pin
            )
            market.llm_sport_category = "basketball"
            if source == "kalshi":
                market.external_id = f"{series}-26DEC03WASMIA"
            markets.append(market)
            outcome = _outcome(
                id=oid, market_id=mid, name=outcome_name, prob=quote.current
            )
            outcome.opening_probability = (
                quote.pin if quote.pin is not None else quote.current
            )
            outcome.price_changed_at = (
                _at(quote.changed_minute) if quote.changed_minute is not None else None
            )
            if quote.book is not None:
                outcome.current_yes_bid, outcome.current_yes_ask = quote.book
            outcomes.append(outcome)
            if quote.observed_minute is not None:
                observations[oid] = _at(quote.observed_minute)

        payload, _, _ = await events._build_game_markets(
            event.id, _db(event, markets, outcomes, observations)
        )
        return payload

    return page


def _assert_chance(payload, chance, sources):
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["over_probability"] == script["current"] == chance
    assert row["all_sources"] == sources
    assert row["source_count"] == len(sources)
    items = [row, script]
    if payload["during_player_props"] is not None:
        (grid,) = payload["during_player_props"]["rows"]
        assert grid["current"]["probability"] == chance
        assert [reading["source"] for reading in grid["contributors"]] == sources
        assert grid["contributor_outcome_ids"] == row["contributor_outcome_ids"]
        items.append(grid)
    for item in items:
        assert item["source_mark"]["state"] == (
            "single" if len(sources) == 1 else "blend"
        )
        assert [source["key"] for source in item["source_mark"]["sources"]] == sources


# The current probabilities, reported quote times and known pins come from
# Fable's #14120 comment 7398030195 and the saved Dec 1 Barnes read. A missing
# pin stays absent in the Hield replay. Unreported pins and movement times
# needed to exercise a rule are fixture inputs here.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("player", "count", "stat", "kalshi", "polymarket", "chance", "sources"),
    [
        pytest.param(
            "AJ Dybantsa",
            12,
            "Rebounds",
            Quote(0.76, 0.44, 52 + 26 / 60, 52),
            Quote(0.075, 0.075, 56 + 5 / 60, -5 - 19 / 60),
            0.76,
            ["kalshi"],
            id="dybantsa-12-reread-at-the-pin",
        ),
        pytest.param(
            "AJ Dybantsa",
            14,
            "Rebounds",
            Quote(0.565, 0.39, 52 + 26 / 60, 52),
            Quote(0.10, 0.078, 59 + 8 / 60, 59),
            0.3325,
            ["kalshi", "polymarket"],
            id="dybantsa-14-both-moved",
        ),
        pytest.param(
            "Buddy Hield",
            6,
            "Rebounds",
            Quote(0.335, None, 54 + 57 / 60, None),
            Quote(0.095, None, 60 + 9 / 60, None),
            0.215,
            ["kalshi", "polymarket"],
            id="hield-no-pins-in-the-receipt",
        ),
        pytest.param(
            "Jarrett Allen",
            16,
            "Rebounds",
            Quote(0.31, 0.42, 52 + 26 / 60, 52),
            Quote(0.055, 0.055, 50, -9),
            0.31,
            ["kalshi"],
            id="allen-before-the-ten-minute-gap",
        ),
        pytest.param(
            "Scottie Barnes",
            25,
            "Points",
            Quote(0.875, 0.485, 67 + 59 / 60, 67),
            Quote(0.465, 0.465, 54 + 36 / 60, -9),
            0.875,
            ["kalshi"],
            id="barnes-dec-1-capture",
        ),
    ],
)
async def test_live_game_replays(
    replay, player, count, stat, kalshi, polymarket, chance, sources
):
    payload = await replay(player, count, stat, kalshi, polymarket)
    _assert_chance(payload, chance, sources)


KALSHI_HOLD = Quote(0.55, 0.55, 56, -4)
POLY_MOVE = Quote(0.80, 0.75, 52, 51)
BOTH = ["kalshi", "polymarket"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kalshi", "polymarket"),
    [
        pytest.param(KALSHI_HOLD, POLY_MOVE, id="post-tip-change-with-newer-held-quote"),
        pytest.param(
            replace(KALSHI_HOLD, observed_minute=-1),
            replace(POLY_MOVE, observed_minute=3, changed_minute=2),
            id="held-quote-last-read-before-tip",
        ),
        pytest.param(
            Quote(0.55, 0.41, 35, 33),
            POLY_MOVE,
            id="earlier-mover-now-ten-minutes-behind",
        ),
    ],
)
async def test_one_source_can_stand_alone_in_either_direction(
    replay, kalshi, polymarket
):
    payload = await replay("Jordan Taylor", 8, "Rebounds", kalshi, polymarket)
    _assert_chance(payload, 0.80, ["polymarket"])


@pytest.mark.asyncio
@pytest.mark.parametrize("held_by", ["polymarket", "kalshi"])
async def test_a_rung_listed_after_the_tip_is_moving_without_a_pin(replay, held_by):
    """A hot shooter's new rung has no number from before the game, and the other
    venue's old one must not be averaged into it (read live: 34% and 8.5% drew 21%)."""
    new_rung = Quote(0.34, None, 24, 23)
    held = Quote(0.085, 0.085, 19, -5)
    pair = (new_rung, held) if held_by == "polymarket" else (held, new_rung)
    payload = await replay("Jordan Taylor", 35, "Points", *pair)
    _assert_chance(payload, 0.34, ["kalshi" if held_by == "polymarket" else "polymarket"])


@pytest.mark.asyncio
async def test_two_rungs_that_moved_in_the_game_still_combine_without_pins(replay):
    """The other direction: no pin on either side, both alive, one combined number."""
    payload = await replay(
        "Jordan Taylor", 35, "Points", Quote(0.34, None, 24, 23), Quote(0.30, None, 22, 21)
    )
    _assert_chance(payload, 0.32, BOTH)


@pytest.mark.asyncio
async def test_a_moving_quote_keeps_its_source_when_it_returns_toward_the_pin(replay):
    six_points = replace(POLY_MOVE, current=0.81)
    four_points = replace(POLY_MOVE, current=0.79, observed_minute=54, changed_minute=54)
    for quote in (six_points, four_points):
        payload = await replay("Jordan Taylor", 8, "Rebounds", KALSHI_HOLD, quote)
        _assert_chance(payload, quote.current, ["polymarket"])


@pytest.mark.asyncio
async def test_live_empty_player_book_has_no_current_price_or_legacy_card(replay):
    empty = Quote(None, 0.11, -3, 65, book=(0, 1))
    payload = await replay("Donovan Clingan", 16, "Rebounds", None, empty)
    assert not payload["player_props"]
    assert not payload["props_script"]
    (grid,) = payload["during_player_props"]["rows"]
    assert grid["current"]["state"] == "unavailable"
    assert grid["current"]["reason"] == "no_recent_probability"
    assert grid["current"]["probability"] is None
    assert grid["current"]["observed_at"] is None

    paired = await replay("Donovan Clingan", 16, "Rebounds", KALSHI_HOLD, empty)
    (row,) = paired["player_props"]
    (script,) = paired["props_script"]
    (grid,) = paired["during_player_props"]["rows"]
    assert row["over_probability"] == script["current"] == grid["current"]["probability"] == 0.55
    assert [reading["source"] for reading in grid["contributors"]] == ["kalshi"]
    for item in (row, script, grid):
        assert [reading["key"] for reading in item["source_mark"]["sources"]] == ["kalshi"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kalshi", "polymarket", "chance"),
    [
        pytest.param(
            KALSHI_HOLD, Quote(0.75, 0.75, 52, -7), 0.65, id="two-steady-quotes"
        ),
        pytest.param(
            replace(KALSHI_HOLD, changed_minute=52),
            POLY_MOVE,
            0.675,
            id="returned-to-the-pin",
        ),
    ],
)
async def test_two_recent_quotes_still_combine_without_a_proved_hold(
    replay, kalshi, polymarket, chance
):
    payload = await replay("Jordan Taylor", 8, "Rebounds", kalshi, polymarket)
    _assert_chance(payload, chance, BOTH)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kalshi", "polymarket"),
    [
        pytest.param(
            replace(KALSHI_HOLD, pin=None), POLY_MOVE, id="opening-line-is-not-a-pin"
        ),
        pytest.param(
            replace(KALSHI_HOLD, changed_minute=None),
            POLY_MOVE,
            id="missing-last-change",
        ),
        pytest.param(
            replace(KALSHI_HOLD, observed_minute=None),
            POLY_MOVE,
            id="missing-observation",
        ),
        pytest.param(
            replace(KALSHI_HOLD, pin_minute=None), POLY_MOVE, id="missing-pin-clock"
        ),
        pytest.param(replace(KALSHI_HOLD, pin_minute=4), POLY_MOVE, id="late-pin"),
        pytest.param(
            KALSHI_HOLD,
            replace(POLY_MOVE, changed_minute=53),
            id="change-after-observation",
        ),
        pytest.param(
            replace(KALSHI_HOLD, pin=0.54),
            POLY_MOVE,
            id="changed-clock-disagrees-with-pin",
        ),
    ],
)
async def test_missing_or_conflicting_evidence_preserves_the_recent_pair(
    replay, kalshi, polymarket
):
    payload = await replay("Jordan Taylor", 8, "Rebounds", kalshi, polymarket)
    _assert_chance(payload, 0.675, BOTH)


@pytest.mark.asyncio
async def test_scheduled_page_still_combines_with_advanced_source_clocks(replay):
    payload = await replay(
        "Jordan Taylor", 8, "Rebounds", KALSHI_HOLD, POLY_MOVE, live=False
    )
    _assert_chance(payload, 0.675, BOTH)
