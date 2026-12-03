"""The verified detail shows evidence from both exact settled Kansas Senate boards."""

import pytest

from tests.test_futures_verified_title_9387 import (
    POLLED,
    VERIFIED,
    _market,
    _outcome,
    _route_io as _route_io,
    detail,
)

VENUES = ["kalshi", "polymarket"]


def _graded_outcome(outcome_id, name, winner, external_id):
    outcome = _outcome(outcome_id, name, float(winner), POLLED, external_id=external_id)
    outcome.is_winner = winner
    outcome.resolution_source = "api_settlement"
    return outcome


def _kansas_markets():
    kalshi = _market(
        109085, "kalshi", "SENATEKS-26", "Kansas Senate winner?",
        [
            _graded_outcome(1595212, "Adam Hamilton", True, "SENATEKS-26-D"),
            _graded_outcome(1595211, "Roger Marshall", False, "SENATEKS-26-R"),
        ],
        metadata={"kalshi_event_ticker": "SENATEKS-26"},
        status="resolved",
    )
    polymarket = _market(
        113093, "polymarket", "57648", "Kansas Senate Election Winner",
        [
            _graded_outcome(1627294, "Adam Hamilton (D)", True, f"0x{1627294:064x}"),
            _graded_outcome(1627293, "Roger Marshall (R)", False, f"0x{1627293:064x}"),
            _graded_outcome(69760745, "Other", False, f"0x{69760745:064x}"),
        ],
        metadata={
            "polymarket_event_id": "57648",
            "polymarket_event_slug": "kansas-senate-election-winner",
            "resolution_source": "resolution_date_elapsed_no_venue_result",
        },
        status="resolved",
    )
    for market in (kalshi, polymarket):
        market.category = "politics"
        market.llm_sport_category = None
    kalshi.canonical_market_key = "politics:US:championship:2027"
    polymarket.canonical_market_key = "politics:US:championship:2026"
    return kalshi, polymarket


@pytest.mark.parametrize("market_id", [109085, 113093])
async def test_both_sources_attest_the_same_official_result(market_id):
    markets = _kansas_markets()
    source_only, _ = await detail(market_id, markets, "source")
    payload, db = await detail(market_id, markets, VERIFIED)

    assert payload["representation"] == VERIFIED
    assert payload["question_identity"]["edition"] == "2026"
    assert payload["bookmakers"] == payload["contributing_sources"] == VENUES
    assert payload["source"] == source_only["source"]
    assert "candidates" not in db.kinds
    assert "roster" not in db.kinds

    original = {row["id"]: row for row in source_only["outcomes"]}
    assert {row["id"] for row in payload["outcomes"]} == original.keys()
    for row in payload["outcomes"]:
        paired = row["name"] != "Other"
        assert row["contributing_sources"] == (VENUES if paired else ["polymarket"])
        for key in ("is_winner", "probability", "resolution_source", "source_mark"):
            assert row[key] == original[row["id"]][key]
    assert [row["name"].removesuffix(" (D)") for row in payload["outcomes"] if row["is_winner"]] == [
        "Adam Hamilton"
    ]


@pytest.mark.parametrize(
    "change",
    ["missing_peer", "wrong_id", "primary_slug", "open", "unverified", "disagreement", "extra_outcome"],
)
async def test_unproved_or_disagreeing_results_stay_in_source_mode(change):
    kalshi, polymarket = _kansas_markets()
    if change == "wrong_id":
        polymarket.external_id = "57649"
    elif change == "primary_slug":
        polymarket.market_metadata["polymarket_event_slug"] = "kansas-senate-primary"
    elif change == "open":
        polymarket.status = "open"
    elif change == "unverified":
        polymarket.outcomes[0].resolution_source = None
    elif change == "disagreement":
        polymarket.outcomes[0].is_winner = False
        polymarket.outcomes[0].current_probability = 0.0
        polymarket.outcomes[1].is_winner = True
        polymarket.outcomes[1].current_probability = 1.0
    elif change == "extra_outcome":
        polymarket.outcomes.append(_graded_outcome(12, "New candidate", False, f"0x{12:064x}"))
    markets = (kalshi,) if change == "missing_peer" else (kalshi, polymarket)

    payload, _ = await detail(109085, markets, VERIFIED)

    assert payload["representation"] == "source"
    assert payload["representation_fallback"] == "settled_pair_not_proved"
    assert "contributing_sources" not in payload
    assert next(row for row in payload["outcomes"] if row["is_winner"])["id"] == 1595212


async def test_open_board_does_not_advertise_a_shared_current_price():
    kalshi, polymarket = _kansas_markets()
    kalshi.status = "open"

    payload, db = await detail(109085, (kalshi, polymarket), VERIFIED)

    assert payload["representation"] == "source"
    assert db.kinds.count("market") == 1
    assert "contributing_sources" not in payload
