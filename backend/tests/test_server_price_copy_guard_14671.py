"""#14671 Group 6 guard: no 'price'/'priced' for probability numbers across covered server strings."""

from __future__ import annotations

import re

from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.tasks.precompute_calibration import (
    CALIBRATION_CORRECTIONS,
    DATAGOLF_OPENING_TIMING_RULE_TEXT,
    GOLF_PLACEHOLDER_RULE_TEXT,
    GOLF_ROUND_TIMING_RULE_TEXT,
    KALSHI_LIQUIDITY_RULE_TEXT,
    KALSHI_WRITER_BAR_RULE_TEXT,
    NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT,
    ORPHAN_PARTITION_RULE_TEXT,
    POLY_PLACEHOLDER_RULE_TEXT,
    SOCCER_THREE_WAY_RULE_TEXT,
)

_PRICE_WORD_RE = re.compile(r"\bpric(?:e|es|ed)\b", re.IGNORECASE)


def test_polymarket_description_has_no_price_for_probability():
    desc = WIN_PROB_SOURCES["polymarket"]["description"]
    assert not _PRICE_WORD_RE.search(desc), desc


def test_calibration_corrections_and_rule_texts_use_probability_wording():
    target_titles = {
        "Polymarket no-bid placeholder exclusion",
        "Golf FIELD one-sided-ask placeholder exclusion",
        "Esports match-bundle exclusion",
    }
    matched = [
        row
        for row in CALIBRATION_CORRECTIONS
        if row["title"] in target_titles
        or row["title"].startswith("Soccer probabilities since ")
    ]
    assert len(matched) == 4
    for row in matched:
        assert not _PRICE_WORD_RE.search(row["title"]), row["title"]
        assert not _PRICE_WORD_RE.search(row["description"]), row["title"]

    rule_texts = {
        "KALSHI_WRITER_BAR_RULE_TEXT": KALSHI_WRITER_BAR_RULE_TEXT,
        "KALSHI_LIQUIDITY_RULE_TEXT": KALSHI_LIQUIDITY_RULE_TEXT,
        "DATAGOLF_OPENING_TIMING_RULE_TEXT": DATAGOLF_OPENING_TIMING_RULE_TEXT,
        "GOLF_ROUND_TIMING_RULE_TEXT": GOLF_ROUND_TIMING_RULE_TEXT,
        "POLY_PLACEHOLDER_RULE_TEXT": POLY_PLACEHOLDER_RULE_TEXT,
        "GOLF_PLACEHOLDER_RULE_TEXT": GOLF_PLACEHOLDER_RULE_TEXT,
        "SOCCER_THREE_WAY_RULE_TEXT": SOCCER_THREE_WAY_RULE_TEXT,
        "NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT": NONEXCLUSIVE_BUNDLE_FILTER_RULE_TEXT,
        "ORPHAN_PARTITION_RULE_TEXT": ORPHAN_PARTITION_RULE_TEXT,
    }
    for name, text in rule_texts.items():
        assert not _PRICE_WORD_RE.search(text), f"{name}: {text}"
