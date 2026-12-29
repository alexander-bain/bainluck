"""#16893: what the website's results page draws of one Search answer.

The nightly check of family-phrased searches read "the first market" off the flat list and
"the page shows something" off any non-empty list. The page draws neither that way: a
family's member is inside its headline's card, a closed market comes after the open ones,
a team with no league is not listed and a collection alone is something to show. The
website's own functions answer the same made-up cases in
``frontend/__tests__/searchResultsPage16893.test.ts``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.utils import search_results_page as page

SHARED = json.loads(
    (
        Path(__file__).resolve().parents[2] / "contracts/search_results_page.json"
    ).read_text()
)
NOW = datetime.fromisoformat(SHARED["now"].replace("Z", "+00:00"))
CASES = SHARED["cases"]


def test_the_shared_file_is_read_whole():
    assert NOW.tzinfo is not None and NOW.utcoffset() == timedelta(0)
    assert len(CASES) >= 20 and len({case["name"] for case in CASES}) == len(CASES)
    assert any(not case["shows"] for case in CASES) and any(
        case["first"] for case in CASES
    )


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_market_cards_of_each_section_in_the_order_they_are_drawn(case):
    drawn = page.page_markets(case["answer"], NOW)
    assert {
        section: [m["name"] for m in rows] for section, rows in drawn.items()
    } == case["markets"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_first_market_card(case):
    first = page.first_market(case["answer"], NOW)
    assert (first["name"] if first else None) == case["first"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_whether_the_page_has_anything_on_it(case):
    assert page.shows_anything(case["answer"]) is case["shows"]


@pytest.mark.parametrize("answer", [None, [], "down", 7])
def test_an_answer_that_is_not_one_draws_nothing(answer):
    assert page.page_markets(answer, NOW) == {"open": [], "other": [], "past": []}
    assert page.first_market(answer, NOW) is None
    assert page.shows_anything(answer) is False and page.shown_kinds(answer) == []


def test_the_sections_are_drawn_open_then_other_then_past():
    assert page.SECTIONS == ("open", "other", "past")


def test_a_closing_time_is_read_against_the_clock_it_is_given():
    market = {"id": 1, "status": "open", "resolution_date": SHARED["now"]}
    assert page.market_period(market, NOW - timedelta(seconds=1)) == "open"
    assert page.market_period(market, NOW) == "past", "closing now is closed"
    assert page.market_period({**market, "resolution_date": "soon"}, NOW) == "other"
    assert (
        page.market_period({**market, "resolution_date": "not-a-day T99:00:00Z"}, NOW)
        == "other"
    )
    assert page.market_period({**market, "resolution_date": 20310301}, NOW) == "other"


def test_with_no_clock_given_the_page_is_read_as_of_now():
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    gone = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    answer = {
        "futures": [
            {"id": 1, "status": "open", "name": "gone", "resolution_date": gone},
            {"id": 2, "status": "open", "name": "soon", "resolution_date": soon},
        ]
    }
    assert page.first_market(answer)["name"] == "soon"


def test_what_the_page_has_is_named_by_kind():
    answer = {
        "results": [{"id": 1}],
        "futures_families": [{"headline": {"id": 2}, "members": []}],
        "teams": [{"name": "Quay Rovers", "sport_key": "soccer_harbor"}],
        "event_concepts": [{"key": "event:golf:pier-open"}],
    }
    assert page.shown_kinds(answer) == ["games", "markets", "teams", "tournaments"]


@pytest.mark.parametrize(
    "change",
    [
        {"id": True},
        {"revision": 0},
        {"name": "  "},
        {"slug": "Harbor Cup"},
        {
            "destination": {
                "kind": "event",
                "slug": "harbor-cup-week",
                "web": "/containers/harbor-cup-week",
            }
        },
        {
            "destination": {
                "kind": "container",
                "slug": "harbor-cup-week",
                "web": "https://elsewhere.test/x",
            }
        },
        {"game_count": -1},
        {"question_count": "1"},
    ],
    ids=lambda c: next(iter(c)),
)
def test_a_collection_that_breaks_one_rule_is_not_listed(change):
    [listed] = [
        c["answer"]["collections"][0]
        for c in CASES
        if c["name"].startswith("a published")
    ]
    assert page.collection_is_listed(listed)
    assert not page.collection_is_listed({**listed, **change})
