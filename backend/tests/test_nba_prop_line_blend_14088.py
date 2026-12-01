"""The served NBA prop and script agree on one count from two standard books."""

from datetime import datetime, timedelta, timezone

import pytest

from app.routes.events import _build_game_markets
from tests.test_event_props_matrix_10236 import _db, _event, _market, _outcome


@pytest.fixture
def page():
    async def build(
        *,
        stat="Assists",
        series="KXNBAAST",
        poly_threshold=5.5,
        under_only=False,
        missing_opening=False,
        finished=False,
    ):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        commence = now - timedelta(hours=4) if finished else now + timedelta(hours=1)
        event = _event(
            status="completed" if finished else "scheduled", commence=commence
        )
        event.sport.key = "basketball_nba"
        event.home_team_name, event.away_team_name = "Boston Celtics", "New York Knicks"
        event.period = None
        event.home_score, event.away_score = (108, 101) if finished else (None, None)
        event.completed_at = now - timedelta(hours=2) if finished else None

        kalshi = _market(
            id=51,
            name=f"New York vs Boston: {stat}",
            source="kalshi",
            commence=commence,
        )
        kalshi.external_id = f"{series}-26NOV30NYKBOS"
        poly = _market(
            id=52,
            name=f"Jordan Taylor: {stat} O/U {poly_threshold}",
            source="polymarket",
            commence=commence,
        )
        for market in (kalshi, poly):
            market.llm_sport_category = "basketball"

        kalshi_leg = _outcome(id=511, market_id=51, name="Jordan Taylor: 6+", prob=0.53)
        over_chance = 0.55 if poly_threshold == 5.5 else 0.43
        poly_over = _outcome(id=521, market_id=52, name="Over", prob=over_chance)
        # The Under complement intentionally differs from the direct Over.
        poly_under = _outcome(
            id=522, market_id=52, name="Under", prob=0.97 - over_chance
        )
        kalshi_leg.opening_probability = 0.46
        poly_over.opening_probability = None if missing_opening else 0.50
        poly_under.opening_probability = 0.48
        if finished:
            # Only Polymarket has an official result yet.
            poly.status = "resolved"
            poly_over.current_probability = 0.99
            poly_over.is_winner = True
            poly_over.resolution_source = "api_settlement"
            poly_under.current_probability = 0.01
            poly_under.is_winner = False
            poly_under.resolution_source = "api_settlement"
        observations = {
            511: now - timedelta(minutes=3),
            521: now - timedelta(minutes=2),
            522: now - timedelta(minutes=1),
        }
        outcomes = (
            [kalshi_leg, poly_under]
            if under_only
            else [kalshi_leg, poly_over, poly_under]
        )
        payload, _, _ = await _build_game_markets(
            event.id, _db(event, [kalshi, poly], outcomes, observations)
        )
        return payload, observations

    return build


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stat", "series"),
    [("Points", "KXNBAPTS"), ("Rebounds", "KXNBAREB"), ("Assists", "KXNBAAST")],
)
async def test_one_target_uses_one_reading_per_source(page, stat, series):
    payload, observations = await page(stat=stat, series=series)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["line"]["value"] == row["threshold"] == 6
    assert row["outcome_name"] == script["label"] == "Jordan Taylor: 6+"
    assert row["over_probability"] == script["current"] == 0.54
    assert row["pregame_mark"] == script["pregame_mark"] == 0.48
    assert row["opening_over_probability"] == 0.48
    assert row["pregame_mark_source"] == "opening"
    assert row["observed_at"] == observations[511].isoformat()
    assert row["observed_at_by_source"] == {
        "kalshi": observations[511].isoformat(),
        "polymarket": observations[521].isoformat(),
    }
    assert row["_market_ids"] == [51, 52]
    assert row["contributor_outcome_ids"] == [511, 521]
    assert row["source_mark"] == script["source_mark"]
    assert row["source_mark"]["state"] == "blend"
    assert [
        (source["key"], source["probability"])
        for source in row["source_mark"]["sources"]
    ] == [("kalshi", 0.53), ("polymarket", 0.55)]


@pytest.mark.asyncio
async def test_six_plus_and_over_six_and_a_half_are_distinct(page):
    payload, _ = await page(poly_threshold=6.5)
    assert {row["line"]["value"] for row in payload["player_props"]} == {6, 7}
    assert {row["threshold"] for row in payload["player_props"]} == {6, 6.5}
    assert all(
        row["source_mark"]["state"] == "single" for row in payload["player_props"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stat", "series"),
    [("Assists", "KXNBAASTPROT"), ("Fantasy Points", "KXNBAFANTASY")],
)
async def test_distinct_or_fractional_contracts_stay_separate(page, stat, series):
    payload, _ = await page(stat=stat, series=series)
    assert len(payload["player_props"]) == 3
    assert all(
        row["source_mark"]["state"] == "single" for row in payload["player_props"]
    )


@pytest.mark.asyncio
async def test_lone_under_has_one_vote_on_the_over_axis(page):
    payload, _ = await page(under_only=True)
    (row,) = payload["player_props"]
    assert row["outcome_name"] == "Jordan Taylor: 6+"
    assert row["over_probability"] == 0.555
    assert row["pregame_mark"] == 0.49
    assert row["contributor_outcome_ids"] == [511, 522]


@pytest.mark.asyncio
async def test_no_blended_pregame_chance_without_both_readings(page):
    payload, _ = await page(missing_opening=True)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["over_probability"] == 0.54
    assert row["pregame_mark"] is script["pregame_mark"] is None
    assert row["movement"] is None


@pytest.mark.asyncio
async def test_authoritative_grade_survives_the_fold(page):
    payload, _ = await page(finished=True)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["hit"] is True
    assert row["source_mark"]["state"] == "settled"
    assert script["graded_result"] == "hit"
    assert script["pregame_mark"] == 0.48
