"""Offline checks for the event hierarchy, using invented markets only."""

import json
from datetime import UTC, datetime

import pytest

from app.utils.container_presentation import market_destination
from app.utils.container_proposer import display_shape
from app.utils.event_hubs import build_event_page
from app.utils.kit_v1_spec import validate_kit_v1_card

NOW = datetime(2030, 1, 1, tzinfo=UTC)
FIELD = [("Alpha", 0.38), ("Beta", 0.27), ("Gamma", 0.20), ("Delta", 0.15)]
DUEL = [("Alpha", 0.65), ("Gamma", 0.35)]
OPTION = {"id": 41, "canonical_name": "Alpha", "kind": "person", "role": "option"}


@pytest.fixture(autouse=True)
def freeze_interest_clock(monkeypatch):
    # Keep the scorer on the same instant as the event clock used by the Kit.
    class ReplayTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr("app.utils.market_interestingness.datetime", ReplayTime)


def _market(mid, options, **extra):
    return {
        "id": mid,
        "name": f"Market {mid}",
        "source": "synthetic",
        "outcomes": [
            {"id": mid * 100 + i, "name": name, "current_probability": price}
            for i, (name, price) in enumerate(options)
        ],
        **extra,
    }


def _page(markets):
    return build_event_page("sample", "Sample event", markets, NOW)


def test_sections_are_stable_and_every_member_links_to_the_displayed_outcome():
    markets = [
        _market(1, FIELD, market_entities=[OPTION]),
        _market(2, [("Beta", 0.25), ("Gamma", 0.55), ("Delta", 0.20)]),
        _market(3, [("5-9", 0.45), ("10+", 0.40), ("Under 5", 0.15)]),
        _market(4, DUEL),
        _market(5, [("No", 0.75), ("Yes", 0.25)]),
    ]
    page = _page(markets)
    assert page["state"] == "preview"
    assert page == _page([{**m, "outcomes": m["outcomes"][::-1]} for m in reversed(markets)])
    assert '"picture"' not in json.dumps(page, allow_nan=False)
    sections = page["sections"]
    assert [(s["level"], s["layout"]) for s in sections] == [
        ("headline", "stack"),
        ("fields", "grid"),
        ("comparisons", "axis"),
        ("schedule", "grid"),
        ("related", "stack"),
    ]
    assert all(validate_kit_v1_card(s) == (True, []) for s in sections)
    ids = [m["id"] for m in markets]
    assert [mid for s in sections for mid in s["market_ids"]] == page["covered_market_ids"] == ids
    assert [link["id"] for link in page["members"]] == ids
    for m, link in zip(markets, page["members"]):
        option = next(o for o in m["outcomes"] if o["id"] == link["outcome_id"])
        assert m["name"] in link["name"] and option["name"] in link["name"]
        assert link["probability"] == pytest.approx(option["current_probability"])
        assert link["href"] == market_destination(m["id"])["web"]
    cells = sections[1]["body"]["rows"][0]["cells"]
    assert [c["marks"][0]["top_label"] for c in cells] == ["Gamma", "Beta", "Delta"]
    assert cells[0]["provenance"] == {"market_id": 2, "outcome_id": 201}
    series = sections[2]["body"]["series"]
    assert [s["leading"][0]["text"] for s in series] == ["Under 5", "5-9", "10+"]


def test_interest_breaks_equal_width_ties_and_participation_stays_independent():
    multi = _market(3, [("Alpha", 0.8), ("Beta", 0.58), ("Delta", 0.62)], expected_winners=2)
    assert display_shape(multi) == "participation"
    page = _page([_market(1, FIELD), _market(2, FIELD, volume_24h=100000), multi])
    assert page["sections"][0]["market_ids"] == [2]
    series = page["sections"][-1]["body"]["series"]
    assert [s["marks"][-1]["display"] for s in series] == ["80%", "62%", "58%"]


def test_dated_comparisons_follow_the_calendar_instead_of_price_order():
    rungs = [("By Mar 20, 2030", 0.7), ("By Feb 10, 2030", 0.3)]
    page = _page([_market(1, FIELD), _market(2, rungs, mutually_exclusive=False)])
    series = page["sections"][-1]["body"]["series"]
    assert [s["leading"][0]["text"] for s in series] == [rungs[1][0], rungs[0][0]]


def test_schedule_uses_event_times_and_leaves_unverified_listing_clocks_blank():
    page = _page(
        [
            _market(1, FIELD),
            _market(2, DUEL, commence_time="2030-01-02T00:00:00Z"),
            _market(3, DUEL, event_start="2030-01-05T00:00:00Z"),
            _market(4, DUEL, market_metadata={"venue_game_start": "2030-01-03T00:00:00Z"}),
        ]
    )
    schedule = page["sections"][-1]
    assert schedule["market_ids"] == [4, 3, 2]
    rows = schedule["body"]["rows"]
    assert all(len(row["cells"]) == 2 for row in rows)
    assert [row["leading"][0].get("secondary_text") for row in rows] == [
        "Jan 2 · 4:00 PM PT",
        "Jan 4 · 4:00 PM PT",
        None,
    ]


def test_claims_show_yes_and_link_only_on_shared_identity():
    title = {**OPTION, "role": "title"}
    page = _page(
        [
            _market(1, FIELD, market_entities=[OPTION]),
            _market(2, [("No", 0.75), ("Yes", 0.25)], market_entities=[title]),
            _market(3, [("Yes", 0.6)], market_entities=[{**title, "id": 42}]),
        ]
    )
    claims = page["sections"][-1]["body"]["items"]
    marks = {item["provenance"]["market_id"]: item["marks"] for item in claims}
    assert marks[2][-1]["display"] == "25%"
    assert marks[2][0]["secondary_text"] == "Alpha also appears in Market 1"
    assert marks[3][-1]["display"] == "60%"
    assert "secondary_text" not in marks[3][0]


def test_repeated_option_index_counts_distinct_markets_without_duplicating_members():
    page = _page(
        [
            _market(1, FIELD, market_entities=[OPTION, OPTION]),
            _market(2, DUEL, market_entities=[OPTION]),
            _market(3, FIELD, market_entities=[{**OPTION, "id": 42}]),
        ]
    )
    related = page["sections"][-1]
    assert related["level"] == "related" and related["market_ids"] == []
    (item,) = related["body"]["items"]
    assert item["referenced_market_ids"] == [1, 2]
    assert item["marks"][-1]["text"] == "2 of 3"
    assert len(page["members"]) == page["market_count"] == 3


@pytest.mark.parametrize(
    "bad",
    [
        _market(1, DUEL),  # duplicate market
        _market(2, []),
        _market(2, [("Alpha", 0.7)]),
        _market(2, [("Yes", 0.4), ("Gamma", 0.6)]),
        _market(2, [("Alpha", 0.4), (" ALPHA ", 0.6)]),
        _market(2, [("Alpha", 0.4), ("Gamma", None)]),
    ],
)
def test_ambiguous_or_incomplete_market_refuses_the_page(bad):
    assert _page([_market(1, FIELD), bad]) is None
