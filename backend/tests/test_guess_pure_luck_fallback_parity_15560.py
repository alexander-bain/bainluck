"""Shared Pure Luck fallback parity test (#15560).

Verifies that ``pure_luck_answers_for_pack``, ``score_answers``, and
``build_pure_luck_board_row`` match the shared fixture
``shared/guess/pure_luck_fallback_parity_15560.json`` when both draws are
present and when ``coinTaps`` and/or ``coinSliders`` are omitted.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.utils.guess_daily import (
    build_pure_luck_board_row,
    pure_luck_answers_for_pack,
    score_answers,
)

FIXTURE_PATH = (
    Path(__file__).resolve().parents[2]
    / "shared"
    / "guess"
    / "pure_luck_fallback_parity_15560.json"
)


@pytest.mark.parametrize(
    ("case_key", "drop_keys"),
    [
        ("with_draws", ()),
        ("missing_taps", ("coinTaps",)),
        ("missing_sliders", ("coinSliders",)),
        ("missing_both", ("coinTaps", "coinSliders")),
    ],
)
def test_pure_luck_fallback_parity_15560(case_key: str, drop_keys: tuple[str, ...]):
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    pack = copy.deepcopy(fixture["pack"])
    for key in drop_keys:
        pack.pop(key, None)

    expected = fixture["expected"][case_key]
    answers = pure_luck_answers_for_pack(pack)
    assert answers == expected["answers"]

    scored = score_answers(pack, answers, [0, 0, 0])
    assert scored["points"] == expected["points"]
    assert scored["step_points"] == expected["step_points"]

    board_row = build_pure_luck_board_row(pack, [])
    assert board_row is not None
    assert board_row["points"] == expected["points"]
    assert board_row["step_points"] == expected["step_points"]
