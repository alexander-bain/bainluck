"""#11920 — settled Midterms collection cards carry server-owned settled source_mark."""

from __future__ import annotations

import pytest

from app.utils.midterms_collection import VENUE_SETTLEMENT_SOURCE, blend_card


def _settled_contributor(
    source: str | None,
    settled_at: str | None = "2026-11-04T05:12:00+00:00",
    winner: str = "Roger Marshall",
) -> dict:
    return {
        "id": 109085,
        "source": source,
        "status": "resolved",
        "settled_at": settled_at,
        "outcome_count": 2,
        "top_outcomes": [
            {
                "name": winner,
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


@pytest.mark.parametrize(
    ("first_source", "first_at", "second_source", "second_at"),
    [
        ("kalshi", None, "polymarket", None),
        ("kalshi", None, None, None),
        ("kalshi", "", "kalshi", None),
        ("kalshi", "2026-11-04T05:12:00+00:00", "polymarket", "2026-11-04T05:12:00+00:00"),
    ],
)
def test_settled_tie_on_stamp_and_winner_never_raises(
    first_source: str | None,
    first_at: str | None,
    second_source: str | None,
    second_at: str | None,
):
    c1 = _settled_contributor(first_source, first_at)
    c2 = _settled_contributor(second_source, second_at)
    blended = blend_card(c1, [c1, c2])
    assert blended["settled_winner"] == "Roger Marshall"
    mark = blended["source_mark"]
    assert mark["state"] == "settled"
    assert mark["settled"]["result"] == "Roger Marshall"
