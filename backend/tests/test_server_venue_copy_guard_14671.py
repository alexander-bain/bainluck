"""Guard #14671 Group 9/9: keep exchange venue names out of server prose."""

import re

from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.tasks.precompute_calibration import (
    CALIBRATION_CORRECTIONS,
    GOLF_ROUND_TIMING_RULE_TEXT,
    KALSHI_LIQUIDITY_RULE_TEXT,
    KALSHI_WRITER_BAR_RULE_TEXT,
    NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT,
    POLY_PLACEHOLDER_RULE_TEXT,
)
from app.utils.calibration_source_labels import CALIBRATION_SOURCE_LABELS
from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028

_VENUE_RE = re.compile(r"\b(?:kalshi|polymarket)\b", re.IGNORECASE)

# Titles preserved as lookup keys for the website's title override map.
_ALLOWED_TITLE_KEYS = {
    "Polymarket hockey sign-flip",
    "Polymarket no-bid placeholder exclusion",
    "Kalshi player-prop threshold exclusion \u2014 corrected discriminator (Queue #186)",
}


def test_win_prob_sources_prose_has_no_venue_names():
    """Prose descriptions and methodologies stay venue-neutral; labels stay source credits."""
    assert WIN_PROB_SOURCES["kalshi"]["display_name"] == "Kalshi"
    assert WIN_PROB_SOURCES["kalshi"]["attribution_name"] == "Kalshi"
    assert WIN_PROB_SOURCES["polymarket"]["display_name"] == "Polymarket"
    assert WIN_PROB_SOURCES["polymarket"]["attribution_name"] == "Polymarket"

    for key in ("kalshi", "polymarket", "bainluck_aggregate"):
        entry = WIN_PROB_SOURCES[key]
        for field in ("description", "methodology"):
            text = entry[field]
            assert not _VENUE_RE.search(text), f"{key}.{field} kept venue copy: {text!r}"


def test_calibration_source_labels_keep_allowed_credits():
    """Source badge labels remain explicit attribution labels."""
    assert CALIBRATION_SOURCE_LABELS["kalshi"] == "Kalshi"
    assert CALIBRATION_SOURCE_LABELS["polymarket"] == "Polymarket"


def test_registered_futures_settlement_note_has_no_venue_names():
    """PRESIDENTIAL_RACE_2028 settlement copy stays venue-neutral."""
    note = PRESIDENTIAL_RACE_2028.settlement_note
    assert not _VENUE_RE.search(note), f"settlement_note kept venue copy: {note!r}"


def test_calibration_corrections_descriptions_have_no_venue_names():
    """All calibration correction descriptions omit venue names."""
    titles = {row["title"] for row in CALIBRATION_CORRECTIONS}
    assert _ALLOWED_TITLE_KEYS.issubset(titles)

    for row in CALIBRATION_CORRECTIONS:
        desc = row["description"]
        assert not _VENUE_RE.search(desc), (
            f"CALIBRATION_CORRECTIONS[{row['title']!r}].description kept venue copy: {desc!r}"
        )


def test_calibration_rule_texts_have_no_venue_names():
    """All calibration filter rule disclosures omit venue names."""
    rules = {
        "KALSHI_WRITER_BAR_RULE_TEXT": KALSHI_WRITER_BAR_RULE_TEXT,
        "KALSHI_LIQUIDITY_RULE_TEXT": KALSHI_LIQUIDITY_RULE_TEXT,
        "GOLF_ROUND_TIMING_RULE_TEXT": GOLF_ROUND_TIMING_RULE_TEXT,
        "POLY_PLACEHOLDER_RULE_TEXT": POLY_PLACEHOLDER_RULE_TEXT,
        "NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT": NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT,
    }
    for name, text in rules.items():
        assert not _VENUE_RE.search(text), f"{name} kept venue copy: {text!r}"
