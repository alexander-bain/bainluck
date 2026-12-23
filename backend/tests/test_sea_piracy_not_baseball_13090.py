"""#13090: sea pirates are not the Pittsburgh Pirates."""

import pytest

from app.tasks.polymarket import resolve_event_category
from app.utils.futures_categorization import categorize_by_rules

SOMALI = "Will Somali pirates successfully seize a vessel before the deadline?"


@pytest.mark.parametrize(
    "name",
    [
        SOMALI,
        "Will pirates hijack a tanker before the deadline?",
        "Pirates seize a cargo ship in the Gulf of Aden?",
    ],
)
def test_sea_piracy_is_geopolitics(name: str) -> None:
    assert categorize_by_rules(name) == "geopolitics"


@pytest.mark.parametrize(
    "name",
    ["Pirates vs Cubs", "Pittsburgh Pirates to win the World Series"],
)
def test_the_club_stays_baseball(name: str) -> None:
    assert categorize_by_rules(name) == "baseball"


def test_untagged_polymarket_event_is_restamped_off_the_baseball_shelf() -> None:
    category, sport, _arm = resolve_event_category("other", "other", SOMALI, [])
    assert (category, sport) == ("other", "geopolitics")
