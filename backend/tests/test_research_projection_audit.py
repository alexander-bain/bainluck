"""Aggregate comparison of invented source reviews with actual parser output."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.test_research_faces import BINARY, WHOLE, Wire, inbox
from tools.research_loop.projection_audit import compare_projection
from tools.research_loop.push_to_grade import (
    build_combos_payload,
    build_singles_payload,
)
from tools.research_loop.schema import sha256_json


def pinned(reviewed, frozen, saved):
    inputs = {"reviewed": reviewed, "frozen": frozen, "saved": saved}
    return dict(**inputs, pins={key: sha256_json(obj) for key, obj in inputs.items()})


@pytest.mark.asyncio
@pytest.mark.parametrize("combo", [False, True])
async def test_compare_import_and_saved_by_position(combo):
    if combo:
        cards = [dict(WHOLE, card_id=str(i)) for i in range(50)]
        reviewed = build_combos_payload({"cards": cards})
    else:
        cards = []
        for i in range(50):
            card = dict(
                BINARY,
                card_id=str(i),
                topic=["Weather", "Science", "Culture", "World", "Politics"][i % 5],
                llm_sport_category="not_a_sport",
            )
            if i >= 28:
                card["contenders"] = [
                    {"label": f"Fixture {j}", "p_market": p}
                    for j, p in enumerate([0.5, 0.3, 0.2])
                ]
            cards.append(card)
        reviewed = build_singles_payload({"cards": cards})
    for i, draft in enumerate(reviewed["drafts"]):
        draft["card"].update(
            source="guess" if combo else "discover",
            layout="rows" if combo or i >= 28 else "binary",
        )
    frozen = deepcopy(reviewed)
    for entry in frozen["drafts"]:
        face = entry["card"]
        del face["source"], face["layout"]
        if not combo:
            face["category"] = "Sports"
    batch, items = await inbox._read_import(Wire(frozen))
    saved = {"batch_id": batch.batch_id, "items": items}
    args = pinned(reviewed, frozen, saved)
    result = compare_projection(**args)
    assert result["positions"] == result["affected"] == 50
    assert "Fixture" not in json.dumps(result) and "item_key" not in json.dumps(result)
    diff = result["mismatches"]["review_to_saved"]
    assert (
        diff["labels"] == diff["values"] == diff["hidden_odds"] == diff["prompt"] == 0
    )
    assert diff["layout"] == (0 if combo else 28)
    assert (
        diff["category"]
        == diff["source"]
        == diff["instruction"]
        == (0 if combo else 50)
    )

    for key in ("what_to_check", "footer"):
        changed = deepcopy(saved)
        for item in changed["items"]:
            if key == "what_to_check":
                item["card"]["what_to_check"][0] = "Changed instruction"
            else:
                item["card"]["footer_note"] = "Changed note"
        test = compare_projection(**pinned(reviewed, frozen, changed))
        assert test["mismatches"]["import_to_saved"][key] == 50

    changed = deepcopy(saved)
    for item in changed["items"]:
        item["kind"] = "assigned_card"
        item["card"]["what_to_check"].append("Not printed")
    result = compare_projection(**pinned(reviewed, frozen, changed))
    assert result["extra_saved_instructions"] == 50
    compared = result["mismatches"]["review_to_saved"]
    assert (
        compared["badge_kind"] == 50
        and compared["what_to_check"] == diff["what_to_check"]
    )
    assert diff["badge_kind"] == 0
    draft = items[0]["card"]
    draft["preview_rows"].reverse()
    items[1]["card"]["title"] = "Changed title"
    if combo:
        items[2]["card"]["preview_rows"][0].update(percent=51, display_value=None)
    with pytest.raises(ValueError):
        compare_projection(**args)
    diff = compare_projection(**pinned(reviewed, frozen, saved))["mismatches"][
        "import_to_saved"
    ]
    assert diff["labels"] == diff["prompt"] == 1
    assert diff["values"] == 1 + int(combo)
    assert diff["hidden_odds"] == int(combo)
    items.reverse()
    with pytest.raises(ValueError):
        compare_projection(**pinned(reviewed, frozen, saved))
    items.pop()
    with pytest.raises(ValueError):
        compare_projection(**pinned(reviewed, frozen, saved))
    if {"source", "layout"} <= inbox.Card.model_fields.keys():
        batch, items = await inbox._read_import(Wire(reviewed))
        assert (
            compare_projection(
                **pinned(
                    reviewed, reviewed, {"batch_id": batch.batch_id, "items": items}
                )
            )["affected"]
            == 0
        )
