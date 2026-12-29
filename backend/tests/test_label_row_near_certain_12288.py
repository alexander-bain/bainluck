"""An open market never reads 100% while it is graded (#12288).

A collection's preview prints an open market at 99.6% as ">99%". Its grading row carried
only the whole percent, so the grading card printed "100%", as if the market were over.
Each row here takes the real way in: the staged batch, its file, the import's reader.
The website draws the same rows, from the same table.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest
from starlette.requests import Request

from app.services import private_card_drafts as drafts
from app.utils import event_hubs
from app.utils.flagship_event_review import Snapshot, flagship_review_batch
from scripts.stage_flagship_event_hubs import synthetic_snapshot
from tests.test_private_card_drafts_857 import (
    ROOT,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)

TABLE = json.loads(
    (Path(__file__).parents[2] / "contracts/label_row_near_certain.json").read_text()
)


def priced(chance: float, side: int) -> tuple[Snapshot, dict[int, int]]:
    """Four editions whose matchup has one side at `chance`; {market: that side's id}."""
    snapshot, leading = synthetic_snapshot(), {}
    for market in snapshot.markets:
        if len(market["outcomes"]) == 2:
            for n, outcome in enumerate(market["outcomes"]):
                outcome["current_probability"] = (
                    chance if n == side else round(1 - chance, 6)
                )
            leading[market["id"]] = market["outcomes"][side]["id"]
    assert len(leading) == 4
    return snapshot, leading


def tiles(part, found: dict) -> dict:
    """{(market, outcome): what its tile prints}, from anywhere on a preview page."""
    for value in part.values() if isinstance(part, dict) else part:
        if isinstance(value, (dict, list)):
            tiles(value, found)
    if isinstance(part, dict) and "provenance" in part:
        for mark in part.get("marks") or []:
            if "center_label" in mark:
                found[tuple(part["provenance"].values())] = mark["center_label"]
    return found


async def read_back(raw: bytes) -> list[dict]:
    async def receive():
        return {"type": "http.request", "body": raw}

    _, items = await drafts._read_import(Request({"type": "http"}, receive))
    return items


def values(row: dict) -> dict:
    return {key: value for key, value in row.items() if key != "label"}


@pytest.mark.parametrize("side", [0, 1], ids=["first", "second"])
@pytest.mark.parametrize("case", TABLE["open"], ids=lambda case: str(case["price"]))
async def test_a_grading_row_says_what_the_preview_says(case, side):
    snapshot, leading = priced(case["price"], side)
    pages = event_hubs.propose_event_hubs(
        snapshot.markets,
        now=datetime.fromisoformat(snapshot.captured_at),
        covered=set(),
        feedback=(frozenset(), {}, True, True),
    )
    shown = tiles(pages, {})
    batch = flagship_review_batch(snapshot)
    items = await read_back(batch.model_dump_json(exclude_none=True).encode())
    rows = {
        row["label"]: values(row)
        for item in items
        for row in item["card"]["preview_rows"]
    }
    members = [m for page in pages for m in page["members"] if m["id"] in leading]
    assert len(members) == 4
    for member in members:
        assert member["outcome_id"] == leading[member["id"]]
        assert shown[member["id"], member["outcome_id"]] == case["prints"]
        assert rows[member["name"]] == case["row"]


@pytest.mark.parametrize("case", TABLE["settled"])
async def test_a_settled_row_keeps_its_hundred(case):
    given = {key: value for key, value in case["row"].items() if value is not None}
    card = {"prompt_text": "Who won?", "source": "discover", "layout": "rows"}
    draft = {
        "draft_id": "over",
        "card": card | {"preview_rows": [{"label": "Ridge"} | given]},
    }
    batch = {"batch_id": "label-drafts-over", "drafts": [draft]}
    [item] = await read_back(json.dumps(batch).encode())
    assert [values(row) for row in item["card"]["preview_rows"]] == [case["row"]]


@pytest.mark.usefixtures("setup")
@pytest.mark.parametrize("side", [0, 1], ids=["first", "second"])
async def test_the_words_are_still_there_when_the_owner_opens_the_batch(side):
    """And the number with them. The iPhone gives the bold name and the green bar to the
    row with the highest number, so words alone would hand both to the 46% beside it."""
    snapshot, _ = priced(0.997, side)
    batch = flagship_review_batch(snapshot).model_dump(exclude_none=True)
    assert (await upload(batch)).status_code == 200
    async with client("o") as owner:
        answer = await owner.get(f"{ROOT}/batch/{batch['batch_id']}")
    cards = [item["card"]["preview_rows"] for item in answer.json()["items"]]
    assert len(cards) == 4
    for rows in cards:
        assert [row["percent"] for row in rows] == [38, 37, 46, 41, 100]
        assert [row["display_value"] for row in rows] == [None] * 4 + [">99%"]


@pytest.mark.parametrize(
    "percent, words, taken",
    [
        (100, ">99%", True),
        (100, None, True),
        (None, "First", True),
        # Any other pair says two things.
        (99, ">99%", False),
        (62, ">99%", False),
        (100, "Won", False),
        (0, "<1%", False),
    ],
)
def test_a_row_carries_both_only_for_an_open_market_that_rounds_to_100(
    percent, words, taken
):
    given = {"label": "Ridge", "percent": percent, "display_value": words}
    if taken:
        assert drafts.Line(**given).model_dump() == given
    else:
        with pytest.raises(ValueError, match="Choose one representation"):
            drafts.Line(**given)
