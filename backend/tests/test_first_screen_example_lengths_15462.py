"""Guard for #15462: the start page's example card fits a phone only while its lines stay short.

The server picks one example from each group of
``backend/data/guess/first_screen_examples.json``, in the file's order
(``app/utils/guess_examples.py``), and the website draws each one as
"NN% chance that <clause>" in the card on the Play start page
(``frontend/app/guess/FirstScreenHero.tsx``).

On a 375-wide phone that card has room for two-line rows from the first two
groups and one three-line row from the third (#15469, #15474). On a screen
under 600 px tall the third row is not shown at all, so the first two rows
must be the short ones. Nothing but the length of the lines in the data file
keeps that true, and nothing checked it: a longer candidate added to the first
or second group would push "Nothing to bet, nothing to buy." back under the
Play button with every test green.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

DATA_FILE = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "guess"
    / "first_screen_examples.json"
)

# What the page puts in front of every clause.
LEAD_IN = "chance that "

# The longest line that stays on two lines in the card on a 375-wide phone.
# Measured on the live card: 55 characters took two lines and 58 took three.
TWO_LINE_LIMIT = 56

# The third row may run to three lines. Three lines hold more than this; the
# limit is the longest line the data has carried while the layout was drawn
# and measured, so that a longer one is looked at before it ships.
THREE_LINE_LIMIT = 70

GROUPS_THE_CARD_SHOWS = 3


def _groups() -> list[dict[str, Any]]:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    groups = data["groups"]
    assert isinstance(groups, list)
    return groups


def _line(entry: dict[str, Any]) -> str:
    return LEAD_IN + str(entry["clause"]).strip()


def _too_long(group: dict[str, Any], limit: int) -> list[str]:
    return [
        f"{group['key']} market {entry['market_id']}: {len(_line(entry))} characters"
        for entry in group["entries"]
        if len(_line(entry)) > limit
    ]


def test_the_card_has_exactly_the_three_groups_its_layout_was_drawn_for() -> None:
    assert len(_groups()) == GROUPS_THE_CARD_SHOWS


@pytest.mark.parametrize("position", [0, 1])
def test_first_and_second_rows_stay_on_two_lines(position: int) -> None:
    group = _groups()[position]
    assert group["entries"], f"group {group['key']} has no candidates"
    too_long = _too_long(group, TWO_LINE_LIMIT)
    assert not too_long, (
        f"These candidates would wrap to a third line on a 375-wide phone "
        f"(limit {TWO_LINE_LIMIT} with the lead-in): {too_long}. Shorten the clause, "
        f"or move the candidate to the last group, whose row may take three lines."
    )


def test_third_row_stays_within_three_lines() -> None:
    group = _groups()[-1]
    assert group["entries"], f"group {group['key']} has no candidates"
    too_long = _too_long(group, THREE_LINE_LIMIT)
    assert not too_long, (
        f"These candidates are longer than any line the card has been drawn and "
        f"measured with (limit {THREE_LINE_LIMIT} with the lead-in): {too_long}. "
        f"Shorten the clause, or measure the card again at 375 wide and raise the limit."
    )


def test_the_limits_are_ordered_and_the_lead_in_is_counted() -> None:
    assert TWO_LINE_LIMIT < THREE_LINE_LIMIT
    sample = {"clause": "  the Harbor Gulls win the 2027 cup  ", "market_id": 1}
    assert _line(sample) == "chance that the Harbor Gulls win the 2027 cup"
