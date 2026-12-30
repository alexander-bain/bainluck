"""#12490: a Yes/No card with one banked leg still dates today's move."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.futures_market_snapshot import (
    DATED_BASIS_METADATA_KEY,
    normalized_field_comparisons,
)

NOW = datetime(2020, 11, 9, 20, tzinfo=timezone.utc)
YES, NO = 1, 2


def _compare(banked: dict[int, float], names: tuple[str, str] = ("Yes", "No")):
    at = (NOW - timedelta(hours=19)).isoformat()
    market = SimpleNamespace(
        name="Will the candidate be on the ballot?",
        status="open",
        mutually_exclusive=True,
        market_metadata={
            DATED_BASIS_METADATA_KEY: {str(k): [v, at] for k, v in banked.items()}
        },
        outcomes=[],
    )
    rows = [
        {
            "id": YES,
            "name": names[0],
            "probability": 0.2485,
            "probability_change_24h": 0.19,
        },
        {
            "id": NO,
            "name": names[1],
            "probability": 0.7515,
            "probability_change_24h": None,
        },
    ]
    return normalized_field_comparisons(market, rows, now=NOW)


def test_the_banked_yes_leg_returns_its_dated_move():
    result = _compare({YES: 0.058})
    assert result[YES]["probability_change_24h"] == pytest.approx(0.1905)
    # Deriving No's earlier price does not give No a claim of its own.
    assert result[NO]["probability_change_24h"] is None


@pytest.mark.parametrize(
    "banked, names",
    [
        ({}, ("Yes", "No")),
        ({YES: 0.058}, ("Ada Lovelace", "Alan Turing")),
        ({YES: 1.4}, ("Yes", "No")),
    ],
)
def test_nothing_is_derived_without_a_valid_yes_no_observation(banked, names):
    assert _compare(banked, names)[YES]["probability_change_24h"] is None
