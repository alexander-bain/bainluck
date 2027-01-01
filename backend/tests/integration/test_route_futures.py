"""Contract tests for futures endpoints.

- GET /api/futures/{market_id} — market detail
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _result_unique_all(values):
    result = MagicMock()
    scalars = MagicMock()
    scalars.unique.return_value.all.return_value = values
    result.scalars.return_value = scalars
    return result


def _result_all(values):
    result = MagicMock()
    result.all.return_value = values
    return result


def _result_scalar_one_or_none(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _sport(key="basketball_nba", name="NBA"):
    return SimpleNamespace(key=key, name=name)


def _outcome(
    outcome_id,
    name,
    *,
    probability=0.5,
    american_odds=100,
    rank=1,
    movement=None,
):
    return SimpleNamespace(
        id=outcome_id,
        name=name,
        current_probability=probability,
        # Q480: the display path reads `external_id` to drop a `_yes`/`_no`
        # leg duplicating a bare rung. None = not a leg (pass-through).
        external_id=None,
        current_american_odds=american_odds,
        rank=rank,
        probability_change_24h=movement,
        rank_change_24h=None,
        opening_probability=None,
        opening_american_odds=None,
        is_winner=None,
        # #4788: the detail payload serves this beside `is_winner`, because
        # `is_winner` alone cannot say whether anyone graded the row (the column
        # defaults to `false`, so an omitted write reads as a graded LOSS).
        resolution_source=None,
        last_updated=None,
    )


def _market(
    market_id=42,
    *,
    outcomes=(),
    sport=None,
    canonical_market_key=None,
):
    now = datetime(2026, 5, 17, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=market_id,
        name="NBA Championship Winner",
        description="Winner of the NBA Finals",
        sport=sport or _sport(),
        category="championship",
        llm_sport_category="basketball",
        status="open",
        source="kalshi",
        external_id="KXNBA-CHAMP",
        # The shape field (#194) the detail payload serves — Q478.
        market_type="field",
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=now,
        outcomes=list(outcomes),
        category_tags=["sports", "basketball"],
        created_at=now,
        updated_at=now,
        group_id="nba-champ",
        canonical_market_key=canonical_market_key,
        hook_description="NBA title market",
        image_url="https://example.com/nba.jpg",
    )


class TestFuturesList:
    """GET /api/futures — market list contract."""

    async def test_empty_response_contract(self, client, mock_db):
        mock_db.execute.return_value = _result_unique_all([])

        resp = await client.get("/api/futures")

        assert resp.status_code == 200
        assert resp.json() == {"markets": [], "count": 0}

    async def test_market_summary_shape_filters_placeholders_and_sorts(
        self,
        client,
        mock_db,
    ):
        market = _market(
            outcomes=[
                _outcome(1, "Player A", probability=0.99, rank=1),
                _outcome(2, "Celtics", probability=0.7, rank=2, movement=0.08),
                _outcome(3, "Thunder", probability=0.2, rank=3),
            ],
            canonical_market_key="basketball:nba:championship",
        )
        source_row = SimpleNamespace(
            canonical_market_key="basketball:nba:championship",
            source_count=2,
            sources=["polymarket", "kalshi"],
        )
        mock_db.execute.side_effect = [
            _result_unique_all([market]),
            _result_all([source_row]),
        ]

        resp = await client.get("/api/futures?status=all")

        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        item = body["markets"][0]
        assert set(item) == {
            "id",
            "name",
            "sport",
            "sport_name",
            "category",
            "llm_sport_category",
            "status",
            "source",
            "resolution_date",
            "top_outcomes",
            "outcome_count",
            "category_tags",
            "updated_at",
            "source_count",
            "sources",
        }
        assert item["source_count"] == 2
        assert item["sources"] == ["kalshi", "polymarket"]
        assert item["outcome_count"] == 2
        assert [outcome["name"] for outcome in item["top_outcomes"]] == [
            "Celtics",
            "Thunder",
        ]


class TestFuturesMovers:
    """GET /api/futures/movers — movement list contract."""

    async def test_empty_response_contract(self, client, mock_db):
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        mock_db.execute.return_value = result

        resp = await client.get("/api/futures/movers?hours=12&limit=5")

        assert resp.status_code == 200
        assert resp.json() == {"movers": [], "timeframe_hours": 12}


class TestFuturesMarketDetail:
    """GET /api/futures/{market_id} — single market detail."""

    async def test_mocked_market_detail_contract(self, client, mock_db):
        market = _market(
            outcomes=[
                _outcome(1, "Player B", probability=1.0),
                _outcome(2, "Celtics", probability=0.64, rank=1, movement=0.04),
            ],
        )
        ts = datetime(2026, 6, 1, tzinfo=timezone.utc)
        # TWO executes, not three. The `SELECT DISTINCT bookmaker` that used to
        # sit between these was removed as redundant: `bookmakers` is now derived
        # from the breakdown rows, which know every name the DISTINCT could have
        # returned. The `body["bookmakers"]` assertion below is unchanged and is
        # what proves the derivation agrees with the query it replaced.
        mock_db.execute.side_effect = [
            _result_scalar_one_or_none(market),
            # source_breakdown: latest per (outcome, bookmaker) with rn=1
            _result_all([(2, "Kalshi", 0.62, ts), (2, "Polymarket", 0.66, ts)]),
        ]

        resp = await client.get("/api/futures/42")

        assert resp.status_code == 200
        body = resp.json()
        expected_keys = {
            "id",
            "name",
            "description",
            "sport",
            "sport_name",
            "category",
            "llm_sport_category",
            "status",
            "source",
            "external_id",
            # Q478: the shape field (#194). It was classified and stored but
            # never served, so no surface could dispatch its render kernel off it.
            "market_type",
            "mutually_exclusive",
            "commence_time",
            "resolution_date",
            "outcomes",
            "outcome_count",
            # #8892: a game container's match-winner outcome id, null on every
            # other board. Present for the same reason as the lines below: a
            # probe must be able to tell "no lead" from "this build cannot lead".
            "lead_outcome_id",
            # #10165: the game this board is the Polymarket container of, null on
            # every other board, so the page can send the reader to the game.
            # Present for the same reason as the line above.
            "container_of_event_id",
            # #5539: whether this field's openings were refused as incoherent, so
            # a probe can tell a withheld opening from one that never existed.
            # Always present — its absence would mean an old build, not a
            # coherent field, which is why it belongs in this exhaustive set.
            "openings_withheld",
            # #5611: how many outcomes had a price refused as unsupported by any
            # book or trade. Present for the same reason as the line above — a
            # probe must be able to tell "nothing was withheld" from "this build
            # cannot withhold".
            "prices_withheld",
            # #7274: how many ladder rungs were dropped because their own
            # deadline has passed — the same rule and the same helper the
            # Discover card applies, so the card and this page divide by one
            # set. Present for the same reason as the two lines above.
            "expired_rungs_dropped",
            "ladder_treatment_refused",
            "bookmakers",
            "category_tags",
            "created_at",
            "updated_at",
            "group_id",
            "canonical_market_key",
            "hook_description",
            # #5906: whether a stored hook existed and this response refused to
            # publish it — the detail page now runs the same `is_hook_stale`
            # gate the Discover card has always used. Present for the same
            # reason as the two lines above: a probe must be able to tell "this
            # market never had prose" from "we declined to print it".
            "hook_withheld",
            "image_url",
            "event_concept_key",
            # #1541: the provider edition year of an odds_api board's verified
            # current event. Always present; null on every other board — this
            # one is Kalshi — and on an odds_api board with no verified anchor.
            "edition_year",
            "hub_slug",
            "category_page",
            "sport_page_key",
            "source_breakdown",
            # What kind of closed a closed market is. Always present, and null while
            # the market is open, as this one is: a probe must be able to tell "still
            # open" from "this build cannot say who won".
            "result_state",
        }
        assert set(body) == expected_keys
        assert body["edition_year"] is None
        assert body["result_state"] is None
        assert body["id"] == 42
        assert body["bookmakers"] == ["Kalshi", "Polymarket"]
        assert body["outcome_count"] == 1
        assert body["outcomes"][0]["name"] == "Celtics"
        assert len(body["source_breakdown"]) == 2
        assert body["source_breakdown"][0]["source"] == "Kalshi"
        assert body["source_breakdown"][1]["source"] == "Polymarket"

    async def test_nonexistent_market_returns_404(self, client):
        resp = await client.get("/api/futures/999999")
        assert resp.status_code == 404

    async def test_invalid_id_returns_403(self, client):
        resp = await client.get("/api/futures/not-a-number")
        assert resp.status_code == 422
