"""#11920 — settled Midterms collection cards carry server-owned settled source_mark."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.utils.midterms_collection import VENUE_SETTLEMENT_SOURCE, blend_card


@pytest.fixture(autouse=True)
def _freeze_test_clock(monkeypatch):
    monkeypatch.setattr("datetime.datetime", datetime, raising=False)  # noqa: ERA001 — pin for #12252/#14091


def test_settled_midterms_card_emits_settled_source_mark_with_contributor_source_and_time():
    primary = {
        "id": 109085,
        "source": "kalshi",
        "status": "resolved",
        "settled_at": "2026-11-04T05:12:00+00:00",
        "outcome_count": 2,
        "top_outcomes": [
            {
                "name": "Roger Marshall",
                "probability": 1.0,
                "is_winner": True,
                "resolution_source": VENUE_SETTLEMENT_SOURCE,
            },
            {
                "name": "Adam Hamilton",
                "probability": 0.0,
                "is_winner": False,
                "resolution_source": VENUE_SETTLEMENT_SOURCE,
            },
        ],
    }
    blended = blend_card(primary, [primary])
    assert blended["settled_winner"] == "Roger Marshall"
    assert blended["source_mark"] == {
        "state": "settled",
        "sources": [],
        "settled": {
            "source": "kalshi",
            "result": "Roger Marshall",
            "at": "2026-11-04T05:12:00Z",
        },
    }


def test_open_midterms_card_does_not_emit_settled_source_mark():
    primary = {
        "id": 109085,
        "source": "kalshi",
        "status": "open",
        "outcome_count": 2,
        "top_outcomes": [
            {"name": "Roger Marshall", "probability": 0.86},
            {"name": "Adam Hamilton", "probability": 0.14},
        ],
    }
    blended = blend_card(primary, [primary])
    assert "settled_winner" not in blended
    assert blended.get("source_mark") is None
