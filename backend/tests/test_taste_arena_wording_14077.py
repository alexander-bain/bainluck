"""Regression tests for #14077: Arena first display preserves distinguishing draft wording.

Covers Cloud B (#14077#issuecomment-8024199948) and Checker (#14077#issuecomment-8024315738):
prompt_text (159/160/161/500), date_line (39/40/41/80), category (39/40/41/60), and
sub_text/subtitle (10/700) across both binary Yes/No and 3-option cards, in both input
orders and across JSON round-trips, with odds hidden and stable option bindings intact.
All wording and identifiers are strictly invented.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.services.taste_arena_service import (
    _draft_item_to_duel_card,
    _strip_odds_for_client,
)
from app.utils.game_cards_label_batch import _game_card_triage_item


def _pad_last(length: int, suffix: str, *, prefix: str = "Harbor ") -> str:
    body_len = max(0, length - len(prefix) - len(suffix))
    return f"{prefix}{'x' * body_len}{suffix}"


def _make_draft_item(
    *,
    item_key: str,
    prompt_text: str,
    sub_text: str = "",
    category: str = "Discover",
    date_line: str = "Open market",
    footer_note: str | None = None,
    multi: bool = False,
) -> dict[str, Any]:
    if multi:
        preview_rows = [
            {"label": "Harbor Crew", "percent": 48, "display_value": "48%"},
            {"label": "Beacon Club", "percent": 32, "display_value": "32%"},
            {"label": "Ridge Team", "percent": 20, "display_value": "20%"},
        ]
    else:
        preview_rows = [
            {"label": "Yes", "percent": 55, "display_value": "55%"},
            {"label": "No", "percent": 45, "display_value": "45%"},
        ]
    return _game_card_triage_item(
        item_key=item_key,
        category=category,
        date_line=date_line,
        prompt_text=prompt_text,
        sub_text=sub_text,
        preview_rows=preview_rows,
        footer_note=footer_note,
        source="discover",
    )


def _client_signature(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare first-display fields by stable option ID, ignoring card ID and list order."""
    return {
        "title": payload["title"],
        "subtitle": payload.get("subtitle"),
        "category": payload["category"],
        "date_line": payload["date_line"],
        "kind": payload["kind"],
        "options": {
            str(opt["id"]): str(opt["label"])
            for opt in payload["options"]
        },
    }


def _convert_and_strip(batch_id: str, item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_copy = json.loads(json.dumps(item))
    duel_card = _draft_item_to_duel_card(batch_id, raw_copy)
    assert duel_card is not None
    client = _strip_odds_for_client(json.loads(json.dumps(duel_card)))
    return duel_card, json.loads(json.dumps(client))


def _build_28_case_specs() -> list[tuple[str, str, int, bool]]:
    cases: list[tuple[str, str, int, bool]] = []
    for field, lengths in (
        ("prompt", (159, 160, 161, 500)),
        ("date_line", (39, 40, 41, 80)),
        ("category", (39, 40, 41, 60)),
        ("subtitle", (10, 700)),
    ):
        for length in lengths:
            for multi in (False, True):
                cases.append((field, f"{field}_{length}_{'multi' if multi else 'bin'}", length, multi))
    return cases


@pytest.mark.parametrize("field,case_id,length,multi", _build_28_case_specs())
def test_arena_first_display_preserves_distinguishing_wording_28_cases(
    field: str, case_id: str, length: int, multi: bool
) -> None:
    """All 28 boundary pairs stay distinguishable in both input orders with no odds leaked."""
    assert len(_build_28_case_specs()) == 28

    base_prompt = "Will Harbor Club win the invented regional trophy this autumn?"
    base_sub = ""
    base_category = "Regional Cup"
    base_date = "Autumn 2027"

    kwargs_a: dict[str, Any] = {
        "prompt_text": base_prompt,
        "sub_text": base_sub,
        "category": base_category,
        "date_line": base_date,
        "multi": multi,
    }
    kwargs_b = dict(kwargs_a)

    if field == "prompt":
        kwargs_a["prompt_text"] = _pad_last(length, "A", prefix="Prompt ")
        kwargs_b["prompt_text"] = _pad_last(length, "B", prefix="Prompt ")
    elif field == "date_line":
        kwargs_a["date_line"] = _pad_last(length, "A", prefix="Date ")
        kwargs_b["date_line"] = _pad_last(length, "B", prefix="Date ")
    elif field == "category":
        kwargs_a["category"] = _pad_last(length, "A", prefix="Cat ")
        kwargs_b["category"] = _pad_last(length, "B", prefix="Cat ")
    elif field == "subtitle":
        kwargs_a["sub_text"] = _pad_last(length, "A", prefix="Sub ")
        kwargs_b["sub_text"] = _pad_last(length, "B", prefix="Sub ")
    else:
        raise AssertionError(field)

    batch_id = "label-drafts-test-14077"
    item_a = _make_draft_item(item_key=f"{case_id}-a", **kwargs_a)
    item_b = _make_draft_item(item_key=f"{case_id}-b", **kwargs_b)

    for first, second in ((item_a, item_b), (item_b, item_a)):
        _duel_1, pub_1 = _convert_and_strip(batch_id, first)
        _duel_2, pub_2 = _convert_and_strip(batch_id, second)

        assert _client_signature(pub_1) != _client_signature(pub_2), (
            f"Lost distinguishing {field} at length {length} (multi={multi})"
        )

        for pub in (pub_1, pub_2):
            assert "pct" not in pub
            assert "percent" not in pub
            assert "probability" not in pub
            assert "footer_note" not in pub
            for opt in pub["options"]:
                assert set(opt.keys()) == {"index", "id", "label"}
            if field != "subtitle":
                assert "subtitle" not in pub
            else:
                assert "subtitle" in pub


def test_arena_preserves_footer_note_limit_and_omits_empty_subtitle() -> None:
    note_600 = _pad_last(600, "Z", prefix="Note ")
    item_plain = _make_draft_item(
        item_key="plain-1",
        prompt_text="Will Beacon Club top the winter table?",
        sub_text="   ",
        footer_note=note_600,
        multi=False,
    )
    duel_card, pub = _convert_and_strip("label-drafts-test-14077", item_plain)
    assert duel_card["footer_note"] == note_600
    assert len(duel_card["footer_note"]) == 600
    assert "subtitle" not in duel_card
    assert "subtitle" not in pub

    item_with_sub = _make_draft_item(
        item_key="sub-1",
        prompt_text="Will Beacon Club top the winter table?",
        sub_text="Regular season points only, tiebreakers excluded.",
        multi=True,
    )
    duel_sub, pub_sub = _convert_and_strip("label-drafts-test-14077", item_with_sub)
    assert duel_sub["title"] == "Will Beacon Club top the winter table?"
    assert duel_sub["subtitle"] == "Regular season points only, tiebreakers excluded."
    assert pub_sub["title"] == duel_sub["title"]
    assert pub_sub["subtitle"] == duel_sub["subtitle"]
    assert [opt["id"] for opt in pub_sub["options"]] == ["opt_0", "opt_1", "opt_2"]
