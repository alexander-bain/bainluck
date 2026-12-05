"""#14671 Group 5 guard: no 'question' wording for markets in server reader copy."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from app.tasks.precompute_calibration import (
    CALIBRATION_CORRECTIONS,
    NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT,
)
from app.utils.series_hub import (
    FAMILY_SERIES_TOTAL_GAMES,
    series_family_distribution_contract,
)
from app.utils.tournament_grid import CELL_UNREGISTERED, _price_cell

_QUESTION_RE = re.compile(r"\bquestions?\b", re.IGNORECASE)


def test_series_hub_total_games_note_uses_market_wording():
    contract = series_family_distribution_contract(FAMILY_SERIES_TOTAL_GAMES)
    note = contract["sum_note"]
    assert note
    assert not _QUESTION_RE.search(note)
    assert "yes-or-no market" in note


def test_tournament_grid_unregistered_note_uses_round_wording():
    cell = _price_cell(
        [{"source": "kalshi", "status": "unknown"}],
        prices={},
        now=datetime(2025, 9, 1, tzinfo=timezone.utc),
        cell_label="SF",
    )
    assert cell["state"] == CELL_UNREGISTERED
    assert not _QUESTION_RE.search(cell["note"])
    assert "this round" in cell["note"]


def test_calibration_corrections_and_bundle_rule_avoid_question_wording():
    matching = [
        row
        for row in CALIBRATION_CORRECTIONS
        if row["title"]
        in {
            "Multi-candidate probability normalization",
            "A price ladder is one forecast, not forty",
        }
        or row["title"].startswith(("Soccer prices since ", "Soccer probabilities since "))
    ]
    assert len(matching) == 3
    for row in matching:
        assert not _QUESTION_RE.search(row["description"]), row["title"]

    assert not _QUESTION_RE.search(NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT)
    assert "independent markets were packed into one" in NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT
