"""The served NBA prop and script agree on one count from two standard books."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routes import events
from app.utils.game_prop_sources import blend_nba_prop_rows
from app.utils.source_mark import no_source_mark, quote_source_mark, settled_source_mark
from tests.test_event_props_matrix_10236 import _db, _event, _market, _outcome


@pytest.fixture
def frozen_clock(monkeypatch):
    now = datetime(2026, 12, 2, 2, 38, tzinfo=timezone.utc)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(events, "datetime", FrozenDateTime)
    return now


@pytest.fixture
def page(frozen_clock):
    async def build(
        *,
        stat="Assists",
        series="KXNBAAST",
        poly_threshold=5.5,
        under_only=False,
        missing_opening=None,
        missing_current=None,
        finished=False,
        live=False,
        poly_lag_minutes=2,
        over_hit=True,
    ):
        now = frozen_clock
        commence = now + timedelta(hours=-4 if finished else -1 if live else 1)
        status = "completed" if finished else "live" if live else "scheduled"
        event = _event(status=status, commence=commence)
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
        kalshi_leg.opening_probability = None if missing_opening == "kalshi" else 0.46
        poly_over.opening_probability = (
            None if missing_opening in {"polymarket", "polymarket_over"} else 0.50
        )
        poly_under.opening_probability = (
            None if missing_opening == "polymarket" else 0.48
        )
        if missing_current == "kalshi":
            kalshi_leg.current_probability = None
        elif missing_current == "polymarket":
            poly_over.current_probability = poly_under.current_probability = None
        if finished:
            # Only Polymarket has an official result yet.
            poly.status = "resolved"
            poly_over.current_probability = 0.99 if over_hit else 0.01
            poly_over.is_winner = over_hit
            poly_over.resolution_source = "api_settlement"
            poly_under.current_probability = 0.01 if over_hit else 0.99
            poly_under.is_winner = not over_hit
            poly_under.resolution_source = "api_settlement"
        observations = {
            511: now - timedelta(minutes=3),
            521: now - timedelta(minutes=poly_lag_minutes),
            522: now - timedelta(minutes=poly_lag_minutes - 1),
        }
        outcomes = (
            [kalshi_leg, poly_under]
            if under_only
            else [kalshi_leg, poly_over, poly_under]
        )
        payload, _, _ = await events._build_game_markets(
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
    assert row["all_sources"] == ["kalshi", "polymarket"]
    assert row["source_count"] == 2
    assert row["pregame_source_mark"] == script["pregame_source_mark"]
    assert row["pregame_source_mark"]["state"] == "blend"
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
@pytest.mark.parametrize(
    ("poly_lag_minutes", "probability", "state", "sources"),
    [
        (16, 0.53, "single", ["kalshi"]),
        (2, 0.54, "blend", ["kalshi", "polymarket"]),
    ],
)
async def test_the_live_row_grid_and_script_use_the_same_current_quotes(
    page, poly_lag_minutes, probability, state, sources
):
    payload, _ = await page(live=True, poly_lag_minutes=poly_lag_minutes)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    grid = next(
        q
        for q in payload["during_player_props"]["rows"]
        if q["predicate"]["side"] == "over"
    )
    assert row["over_probability"] == probability
    assert script["current"] == probability
    assert grid["current"]["probability"] == probability
    for item in (row, script, grid):
        assert item["source_mark"]["state"] == state
        assert [source["key"] for source in item["source_mark"]["sources"]] == sources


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
    assert len(payload["player_props"]) == 2
    assert {row["source"] for row in payload["player_props"]} == {"kalshi", "polymarket"}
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
@pytest.mark.parametrize("finished", [False, True])
@pytest.mark.parametrize(
    ("missing", "available", "probability"),
    [("kalshi", "polymarket", 0.50), ("polymarket", "kalshi", 0.46)],
)
async def test_one_pregame_reading_survives_with_its_source(
    page, finished, missing, available, probability
):
    payload, _ = await page(missing_opening=missing, finished=finished)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["opening_over_probability"] == probability
    assert row["pregame_mark"] == script["pregame_mark"] == probability
    assert row["pregame_mark_source"] == "opening"
    assert row["movement"] is None
    assert row["pregame_source_mark"] == script["pregame_source_mark"]
    assert row["pregame_source_mark"]["state"] == "single"
    (reading,) = row["pregame_source_mark"]["sources"]
    assert (reading["key"], reading["probability"]) == (available, probability)
    if not finished:
        assert row["over_probability"] == 0.54
        assert row["source_mark"]["state"] == "blend"


@pytest.mark.asyncio
async def test_pregame_uses_the_same_market_under_when_over_has_no_reading(page):
    payload, _ = await page(missing_opening="polymarket_over")
    (row,) = payload["player_props"]
    assert row["over_probability"] == 0.54
    assert row["pregame_mark"] == row["opening_over_probability"] == 0.49
    assert row["pregame_source_mark"]["state"] == "blend"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["kalshi", "polymarket"])
async def test_one_current_source_reaches_the_page_by_itself(page, missing):
    payload, _ = await page(missing_current=missing)
    rows = payload["player_props"]
    assert rows
    assert {row["line"]["value"] for row in rows} == {6}
    assert {row["source"] for row in rows} == ({"polymarket", "kalshi"} - {missing})
    assert all(row["source_mark"]["state"] == "single" for row in rows)
    assert len(payload["props_script"]) == len(rows)


@pytest.mark.asyncio
async def test_authoritative_grade_survives_the_fold(page):
    payload, _ = await page(finished=True)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["hit"] is True
    assert row["source_mark"]["state"] == "settled"
    assert row["source_mark"]["settled"]["result"] == "Won"
    assert script["graded_result"] == "hit"
    assert script["pregame_mark"] == 0.48


@pytest.mark.asyncio
async def test_proved_under_win_grades_the_over_as_lost(page):
    payload, _ = await page(finished=True, under_only=True, over_hit=False)
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["hit"] is False
    assert row["source_mark"]["settled"]["result"] == "Lost"
    assert script["graded_result"] == "miss"
    assert script["source_mark"]["settled"]["result"] == "Lost"


@pytest.fixture
def quotes():
    def quote(source, market_id, *, stat="assists", inverted=False):
        return {
            "player": {"key": "jordan taylor"},
            "stat": {"key": stat},
            "period": "full_game",
            "line": {"kind": "count_at_least", "value": 6},
            "source": source,
            "_market_id": market_id,
            "_inverted": inverted,
            "over_probability": 0.55,
            "source_mark": quote_source_mark([{"key": source, "probability": 0.55}]),
        }

    markets = {
        51: SimpleNamespace(external_id="KXNBAAST-26NOV30NYKBOS"),
        53: SimpleNamespace(external_id="KXNBAAST-26NOV30NYKBOS"),
        54: SimpleNamespace(external_id="KXNBAREB-26NOV30NYKBOS"),
    }
    return quote, markets


def test_same_player_and_count_on_different_stats_do_not_fold(quotes):
    quote, markets = quotes
    rows = [quote("kalshi", 54, stat="rebounds"), quote("polymarket", 52)]
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


@pytest.mark.parametrize(
    ("live", "kalshi_lag", "poly_lag", "sources", "probability"),
    [
        (True, 0, 13, ["kalshi"], 0.875),
        (True, 13, 0, ["polymarket"], 0.465),
        (True, 0, 10, ["kalshi", "polymarket"], 0.67),
        (True, 0, None, ["kalshi", "polymarket"], 0.67),
        (False, 0, 13, ["kalshi", "polymarket"], 0.67),
    ],
)
def test_nba_current_quotes_apply_the_live_recency_rule(
    quotes, frozen_clock, live, kalshi_lag, poly_lag, sources, probability
):
    quote, markets = quotes
    kalshi = quote("kalshi", 51)
    poly = quote("polymarket", 52)
    for leg, lag, current, pregame in (
        (kalshi, kalshi_lag, 0.875, 0.485),
        (poly, poly_lag, 0.465, 0.465),
    ):
        stamp = (
            (frozen_clock - timedelta(minutes=lag)).isoformat()
            if lag is not None
            else None
        )
        leg.update(
            observed_at=stamp,
            over_probability=current,
            pregame_mark=pregame,
            source_mark=quote_source_mark(
                [{"key": leg["source"], "probability": current, "observed_at": stamp}]
            ),
        )

    (row,) = blend_nba_prop_rows(
        [kalshi, poly], markets=markets, sport_key="basketball_nba", is_live=live
    )
    assert row["over_probability"] == probability
    assert row["all_sources"] == sources
    assert row["source_count"] == len(sources)
    assert row["source"] == sources[0]
    assert [entry["key"] for entry in row["source_mark"]["sources"]] == sources
    assert row["pregame_mark"] == 0.475
    assert row["pregame_source_mark"]["state"] == "blend"


def test_incomplete_current_evidence_does_not_make_a_blend(quotes):
    quote, markets = quotes
    rows = [quote("kalshi", 51), quote("polymarket", 52)]
    rows[1]["source_mark"] = no_source_mark("source_evidence_incomplete")
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


def test_disagreeing_proved_results_do_not_fold(quotes):
    quote, markets = quotes
    rows = [quote("kalshi", 51), quote("polymarket", 52)]
    rows[0].update(hit=True, source_mark=settled_source_mark("kalshi", "Won"))
    rows[1].update(hit=False, source_mark=settled_source_mark("polymarket", "Lost"))
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


def test_two_kalshi_rows_are_ambiguous(quotes):
    quote, markets = quotes
    rows = [quote("kalshi", 51), quote("kalshi", 53), quote("polymarket", 52)]
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


def test_polymarket_legs_from_different_markets_are_ambiguous(quotes):
    quote, markets = quotes
    rows = [
        quote("kalshi", 51),
        quote("polymarket", 52),
        quote("polymarket", 55, inverted=True),
    ]
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


@pytest.mark.parametrize(
    "unmatched_shape",
    [
        {"period": "first_half"},
        {"line": {"kind": "over", "value": 6}},
        {"line": {"kind": "count_at_least", "value": 6.5}},
    ],
)
def test_count_fold_stays_inside_the_game_period_and_integer_predicate(
    quotes, unmatched_shape
):
    quote, markets = quotes
    rows = [quote("kalshi", 51), quote("polymarket", 52)]
    for row in rows:
        row.update(unmatched_shape)
    assert (
        blend_nba_prop_rows(rows, markets=markets, sport_key="basketball_nba") == rows
    )


def test_other_sports_do_not_use_the_nba_fold(quotes):
    quote, markets = quotes
    rows = [quote("kalshi", 51), quote("polymarket", 52)]
    assert blend_nba_prop_rows(rows, markets=markets, sport_key="icehockey_nhl") == rows
