"""Offline evidence checks for the development CU reference score."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal
from hashlib import sha256
from typing import Any

from app.utils.cu_junk_flags import (
    _PREFIX_THRESHOLD,
    _threshold,
    cu_junk_flags,
)

PILOT_OUTCOME_LIMIT = 8
_INPUT_PRICE = re.compile(
    r"^- .+: (no price|[0-9]{1,3}%)(?:, 24h [+−-]?[0-9]+(?:\.[0-9]+)?pp)?$"
)
_DOWN = frozenset(
    {"at most", "less than", "fewer than", "below", "under", "<", "<=", "≤", "↓"}
)
_SUFFIX_DOWN = frozenset({"fewer", "less", "lower", "below"})


def directional_cut(
    label: str,
) -> tuple[tuple[str, str, str, str], Decimal] | None:
    """Use the existing cut grammar and keep the direction in its measure key."""
    normalized = " ".join(label.casefold().split())
    cut = _threshold(normalized)
    if cut is None:
        return None
    prefix = _PREFIX_THRESHOLD.fullmatch(normalized)
    if prefix is not None:
        subject_end = prefix.end("subject") if prefix["subject"] else 0
        comparator = normalized[subject_end : prefix.start("currency")].strip()
        direction = "down" if comparator in _DOWN else "up"
    else:
        direction = "down" if normalized.rsplit(" or ", 1)[-1] in _SUFFIX_DOWN else "up"
    measure, value = cut
    return (*measure, direction), value


def reference_format_flags(labels: Iterable[str | None]) -> list[str]:
    """Validate the existing structural flags without combining opposite cuts."""
    names = list(labels)
    flags = cu_junk_flags(names, [])
    if flags == ["ladder"]:
        cuts = {cut[0] for name in names if (cut := directional_cut(name or ""))}
        if len(cuts) != 1:
            return []
    return flags


def classify_input_liveness(
    outcomes: str, *, confirmed_no_price: bool = False
) -> str | None:
    """Score the retained open-market input, allowing for whole-percent rounding."""
    lines = outcomes.strip().splitlines()
    prices = [_INPUT_PRICE.fullmatch(line) for line in lines]
    if not prices or any(match is None for match in prices):
        return None
    priced = [
        int(match[1][:-1])
        for match in prices
        if match is not None and match[1] != "no price"
    ]
    if any(price > 100 for price in priced):
        return None
    if not priced:
        return (
            "unknown"
            if confirmed_no_price or len(lines) < PILOT_OUTCOME_LIMIT
            else None
        )

    closest = max(min(price, 100 - price) for price in priced)
    if closest > 5:
        return "active"
    # An omitted leg can only improve competitiveness. The whole-percent
    # rounding bins centered on the cutoffs straddle two answer categories.
    if len(lines) >= PILOT_OUTCOME_LIMIT or closest in {2, 5}:
        return None
    return "extreme" if closest > 2 else "dead"


def matching_input_liveness(
    replay: dict[str, Any], original_raw: bytes | None
) -> tuple[dict[int, str], dict[str, int]]:
    """Verify the retained input package, then derive evidence without writer outputs."""
    rows = replay["profiles"]
    original = {}
    if original_raw is not None:
        if sha256(original_raw).hexdigest() != replay["source_sha256"]:
            raise ValueError(
                "The original pilot input hash does not match the saved replay"
            )
        archive = json.loads(original_raw)
        original = {
            (row["market_id"], row["sample_position"]): row["outcomes"]
            for row in archive["profiles"]
        }
        expected_ids = {(row["market_id"], row["sample_position"]) for row in rows}
        if len(original) != len(archive["profiles"]) or original.keys() != expected_ids:
            raise ValueError(
                "The original pilot input does not match the replay cohort"
            )

    confirmed = set(replay["confirmed_no_price_positions"])
    refs = {}
    omitted = Counter()
    for row in rows:
        mid, position = row["market_id"], row["sample_position"]
        outcomes = row["outcomes"]
        if position in confirmed:
            answer = classify_input_liveness(outcomes, confirmed_no_price=True)
            if answer != "unknown":
                raise ValueError(
                    f"The no-price confirmation disagrees with input for {mid}"
                )
        elif original.get((mid, position)) == outcomes:
            answer = classify_input_liveness(outcomes)
        else:
            omitted["no verified input from the profile's snapshot"] += 1
            continue
        if answer is None:
            omitted["input is incomplete or a rounded price crosses a cutoff"] += 1
        else:
            refs[mid] = answer
    return refs, dict(omitted)
