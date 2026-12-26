"""#1206: one answer of the dropdown, three search boxes. The rows that the nightly check
reads for each box are the rows that the box draws: the website's two real boxes answer the
same cases in ``frontend/__tests__/components/searchBoxFirstRow1206.test.tsx``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.utils.search_box_rows import APP, BOXES, PHONE_WEB, WIDE_WEB, rows_by_box

SHARED = json.loads(
    (
        Path(__file__).resolve().parents[2] / "contracts/search_box_first_row.json"
    ).read_text()
)
BOX_IN_FILE = {APP: "app", PHONE_WEB: "phone website", WIDE_WEB: "wide website"}


@pytest.mark.parametrize("box", BOXES)
@pytest.mark.parametrize("case", SHARED["cases"], ids=lambda c: c["name"])
def test_each_box_lists_what_the_shared_case_says(case, box):
    rows = rows_by_box(case["answer"], case["query"])[box]
    assert [row["text"] for row in rows] == case["rows"][BOX_IN_FILE[box]]


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        "down",
        {},
        {"suggestions": None},
        {"error": "timeout"},
        {"suggestions": [], "degraded": ["futures"]},
        {
            "suggestions": [{"type": "team", "text": "Harbor Bears"}],
            "degraded": ["futures"],
        },
    ],
)
def test_an_answer_without_a_whole_list_says_nothing(answer):
    assert rows_by_box(answer, "harbor") == dict.fromkeys(BOXES)


def test_without_the_collections_only_the_app_is_known():
    team = {"type": "team", "text": "Harbor Bears"}
    rows = rows_by_box({"suggestions": [team], "degraded": ["collections"]}, "harbor")
    assert rows == {APP: [team], PHONE_WEB: None, WIDE_WEB: None}


def test_a_lost_bonus_lane_is_what_readers_get_all_day():
    """Some words lose the lane for option names on every request (#3399)."""
    team = {"type": "team", "text": "Harbor Bears"}
    rows = rows_by_box({"suggestions": [team], "degraded": ["outcome_names"]}, "harbor")
    assert rows == dict.fromkeys(BOXES, [team])
