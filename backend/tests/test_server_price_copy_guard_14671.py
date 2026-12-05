"""#14671 Group 6 guard: scan full calibration server copy surface with allow-list."""

from __future__ import annotations

import re

from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.tasks import precompute_calibration as pc

_PRICE_WORD_RE = re.compile(r"\bpric(?:e|es|ed)\b", re.IGNORECASE)

# Explicit allow-list for the 27 remaining occurrences in `precompute_calibration`.
# Each value is `(expected_occurrences, reason)` where reason is either the List-7
# section it belongs to or `"not in list 7"`.
_CORRECTION_ALLOWLIST: dict[tuple[str, str], tuple[int, str]] = {
    (
        "Kalshi player-prop threshold exclusion \u2014 corrected discriminator (Queue #186)",
        "description",
    ): (3, "not in list 7 (methodology: 'CURVE PRICE', 'cp 0.995' / price quotes)"),
    (
        "Prices nobody could have traded at",
        "title",
    ): (1, "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1295)"),
    (
        "Prices nobody could have traded at",
        "description",
    ): (3, "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1297)"),
    (
        "A price ladder is one forecast, not forty",
        "title",
    ): (1, "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1314)"),
    (
        "The yes-or-no markets we were throwing away are now scored",
        "description",
    ): (3, "not in list 7 (trading input / self-reference methodology sense)"),
}

_RULE_TEXT_ALLOWLIST: dict[str, tuple[int, str]] = {
    "ESPORTS_MULTI_BUNDLE_RULE_TEXT": (2, "not in list 7 (trading input prices / cp-sum methodology)"),
    "EXCLUSIVITY_EVIDENCE_RULE_TEXT": (1, "not in list 7 (methodology: 'per-outcome price sum')"),
    "KALSHI_PROP_THRESHOLD_RULE_TEXT": (5, "not in list 7 (methodology: settled post-game price / threshold)"),
    "NONEXCLUSIVE_BUNDLE_CENSUS_RULE_TEXT": (1, "not in list 7 (methodology: 'price-sum')"),
    "PLAYER_PROPS_PLACEHOLDER_RULE_TEXT": (5, "not in list 7 (methodology: synthetic/traded prices)"),
    "WEATHER_WIDE_SPREAD_RULE_TEXT": (2, "not in list 7 (methodology: quoted spread/midpoint price)"),
}


def test_polymarket_description_has_no_price_for_probability():
    desc = WIN_PROB_SOURCES["polymarket"]["description"]
    assert not _PRICE_WORD_RE.search(desc), desc


def test_all_calibration_corrections_and_rule_texts_are_covered_by_price_guard():
    seen_corrections: dict[tuple[str, str], int] = {}
    for row in pc.CALIBRATION_CORRECTIONS:
        title = row["title"]
        for field in ("title", "description"):
            hits = _PRICE_WORD_RE.findall(row[field])
            if hits:
                seen_corrections[(title, field)] = len(hits)

    seen_rules: dict[str, int] = {}
    rule_names = [name for name in sorted(dir(pc)) if name.endswith("_RULE_TEXT")]
    assert rule_names, "expected *_RULE_TEXT constants in precompute_calibration"
    for name in rule_names:
        text = getattr(pc, name)
        hits = _PRICE_WORD_RE.findall(text)
        if hits:
            seen_rules[name] = len(hits)

    assert set(seen_corrections) == set(_CORRECTION_ALLOWLIST), (
        f"unexpected or stale correction price uses: "
        f"extra={set(seen_corrections) - set(_CORRECTION_ALLOWLIST)}, "
        f"missing={set(_CORRECTION_ALLOWLIST) - set(seen_corrections)}"
    )
    for key, count in seen_corrections.items():
        expected, reason = _CORRECTION_ALLOWLIST[key]
        assert reason
        assert count == expected, f"{key} count {count} != {expected}"

    assert set(seen_rules) == set(_RULE_TEXT_ALLOWLIST), (
        f"unexpected or stale *_RULE_TEXT price uses: "
        f"extra={set(seen_rules) - set(_RULE_TEXT_ALLOWLIST)}, "
        f"missing={set(_RULE_TEXT_ALLOWLIST) - set(seen_rules)}"
    )
    for name, count in seen_rules.items():
        expected, reason = _RULE_TEXT_ALLOWLIST[name]
        assert reason
        assert count == expected, f"{name} count {count} != {expected}"

    assert sum(seen_corrections.values()) + sum(seen_rules.values()) == 27
