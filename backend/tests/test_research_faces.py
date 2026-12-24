"""Round trip invented cards through the real private-draft import parser."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.services import private_card_drafts as inbox
from tools.research_loop.card_faces import compile_face
from tools.research_loop.push_to_grade import (
    build_singles_payload,
    build_combos_payload,
)

BINARY = dict(
    card_id="fixture",
    prompt="Will the observatory reopen?",
    topic="Science",
    p_market=0.525,
    resolution_date="2020-01-11T16:00:00Z",
)
WHOLE = dict(
    card_id="pair",
    prompt="Which is more likely?",
    topic="Culture",
    member_titles=[
        "Orchid (Grammy Winner: Best Score Soundtrack For Visual Media (Includes Film And Television))",
        "Garden (Grammy Winner: Best New Artist)",
    ],
)


def faces():
    return [
        build_singles_payload({"cards": [BINARY]}),
        build_singles_payload(
            {
                "cards": [
                    dict(
                        BINARY,
                        play="Slide 0–100%",
                        reveal="The dome still needs a roof.",
                    )
                ]
            }
        ),
        build_singles_payload(
            {
                "cards": [
                    dict(
                        BINARY,
                        play="Higher or lower",
                        reveal="The dome still needs a roof.",
                    )
                ]
            }
        ),
        build_singles_payload(
            {
                "cards": [
                    dict(
                        BINARY,
                        prompt="Which flower blooms first?",
                        contenders=[
                            {"label": f"Flower {i}", "p_market": p}
                            for i, p in enumerate([0.4, 0.3, 0.2, 0.1])
                        ],
                    )
                ]
            }
        ),
        build_combos_payload({"cards": [WHOLE]}),
        build_combos_payload(
            {
                "cards": [
                    dict(
                        WHOLE,
                        reveal="The ballots are counted separately.",
                        probabilities=[0.52, 0.51],
                    )
                ]
            }
        ),
        build_combos_payload(
            {
                "cards": [
                    dict(
                        WHOLE,
                        card_id=f"set-{n}",
                        member_titles=[f"Flower {i}" for i in range(n)],
                    )
                    for n in (3, 4, 5)
                ]
            }
        ),
    ]


class Wire:
    def __init__(self, payload):
        self.payload = payload

    async def stream(self):
        yield json.dumps(self.payload).encode()


@pytest.mark.asyncio
async def test_real_import_preserves_each_row_and_reveal():
    for payload in faces():
        batch, items = await inbox._read_import(Wire(payload))
        assert batch.batch_id == payload["batch_id"]
        for record, draft in zip(items, payload["drafts"], strict=True):
            face = draft["card"]
            card = record["card"]
            assert card["title"] == face["prompt_text"] and card["headline"] is None
            assert card["layout"] == face.get("layout", "rows") and not face["sub_text"]
            if {"source", "layout"} <= inbox.Card.model_fields.keys():
                game = face["category"].startswith("Daily · ")
                binary = [r["label"] for r in face["preview_rows"]] == ["Yes", "No"]
                assert (
                    card["source"]
                    == face["source"]
                    == ("guess" if game else "discover")
                )
                assert face["layout"] == ("binary" if binary else "rows")
                assert ("game card" in record["prompt"]) == game
            else:
                assert not {"source", "layout"}.intersection(face)
            for k in ("preview_rows", "category", "date_line", "footer_note"):
                assert card[k] == face[k]
            assert all(
                (r["percent"] is None) != (r["display_value"] is None)
                for r in card["preview_rows"]
            )


def test_real_labels_prices_and_no_research_instructions():
    single, slider, side, field, pair, reveal, _ = [
        b["drafts"][0]["card"] for b in faces()
    ]
    assert single["category"] == "Science" and single["date_line"] == "Jan 11, 2020"
    assert single["footer_note"] is None
    assert [(r["label"], r["percent"]) for r in single["preview_rows"]] == [
        ("Yes", 53),
        ("No", 47),
    ]
    assert [r["percent"] for r in field["preview_rows"]] == [40, 30, 20, 10]
    assert pair["category"] == "Daily · Culture"
    assert [r["label"] for r in pair["preview_rows"]] == [
        "Orchid — Grammy (Best Score)",
        "Garden — Grammy (Best New Artist)",
    ]
    assert [r["display_value"] for r in pair["preview_rows"]] == [
        "Option A",
        "Option B",
    ]
    assert [r["percent"] for r in reveal["preview_rows"]] == [52, 51]
    for face in [slider, side, reveal]:
        assert face["footer_note"].startswith("At the reveal: ")
    assert not pair["footer_note"] and all(
        r["percent"] is None for r in pair["preview_rows"]
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt": "TBD"},
        {"member_titles": ["North", "NORTH!"]},
        {"prompt": "Grade the pairing as a whole"},
        {"member_titles": ["One", "[unknown]"]},
        {"member_titles": ["Orchid — Grammy (Best Score)", WHOLE["member_titles"][0]]},
        {"member_titles": ["One", "Two (22%)?"], "reveal": "Missing numbers"},
        {"probabilities": [0.2, 0.1], "reveal": "Blind research batch"},
        {"topic": "Combinations · 4-way"},
    ],
)
def test_reject_meta_and_invalid_rows(changes):
    with pytest.raises(ValueError):
        compile_face({**WHOLE, **changes}, combo=True)


def test_optional_presentation_does_not_rewrite_or_flip_old_faces(monkeypatch):
    from typing import Literal
    from tools.research_loop.card_faces import validate
    from tools.research_loop.push_to_grade import _project

    # Model the additive schema on checkouts predating E's inbox change.
    class Extended(inbox.Card):
        layout: Literal["rows", "binary"] | None = None
        source: Literal["guess", "discover"] | None = None

    original = compile_face(BINARY, combo=False)
    legacy = {k: v for k, v in original.items() if k not in ("source", "layout")}
    card = {
        "card_id": "legacy",
        "display": {"face": legacy, "prompt": legacy["prompt_text"]},
    }
    before = json.dumps(card, sort_keys=True)
    monkeypatch.setattr(inbox, "Card", Extended)
    face = compile_face(BINARY, combo=False)
    assert (face["source"], face["layout"]) == ("discover", "binary")
    for index in (0, 1):
        rows = [dict(r) for r in face["preview_rows"]]
        rows[index].update(percent=None, display_value="Hidden")
        with pytest.raises(ValueError, match="binary display"):
            validate(dict(face, preview_rows=rows))
    group = compile_face(WHOLE, combo=True)
    assert (group["source"], group["layout"]) == ("guess", "rows")
    for wrong in (dict(face, source="guess"), dict(group, layout="binary")):
        with pytest.raises(ValueError):
            validate(wrong)
    assert (
        _project([card], "label-drafts-legacy", combo=False, frozen=True)["drafts"][0][
            "card"
        ]
        == legacy
    )
    assert json.dumps(card, sort_keys=True) == before
