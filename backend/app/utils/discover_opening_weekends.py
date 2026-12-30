"""Side-by-side opening weekends from disjoint venue bins, never cumulative odds."""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    key,
    live,
    markets,
    probability,
    text,
)

_TITLE = re.compile(r'"([^"]+)" Opening Weekend Box Office', re.IGNORECASE)
_AMOUNT = r"([1-9][0-9]{0,3})m"


def _bins(row: Record, now: datetime) -> dict:
    """Require a complete partition from the lower tail through the upper tail."""
    bins = {}
    for leg in row["outcomes"]:
        p = probability(leg)
        if p is None or not live(leg, now, parent=row):
            return {}
        label = key(leg.get("name"))
        if match := re.fullmatch("<" + _AMOUNT, label):
            lo, hi = 0, int(match[1])
        elif match := re.fullmatch(_AMOUNT + r"\+", label):
            lo, hi = int(match[1]), float("inf")
        elif match := re.fullmatch(_AMOUNT + "-" + _AMOUNT, label):
            lo, hi = map(int, match.groups())
        else:
            return {}
        if hi <= lo or (lo, hi) in bins:
            return {}
        bins[lo, hi] = (p, identifier(leg))
    ordered = sorted(bins)
    if ordered[0][0] != 0 or ordered[-1][1] != float("inf"):
        return {}
    if any(a[1] != b[0] for a, b in pairwise(ordered)):
        return {}
    return bins


def build_opening_weekends(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """Compare each film's own opening weekend within a common settlement month.

    Display only identical finite ranges. The venue quotes need not sum to
    one, so don't aggregate tails, normalize the overlap, or infer a median.
    """
    groups = defaultdict(list)
    for row, now, scope in markets(rows, as_of):
        if (
            scope.source != "polymarket"
            or scope.category != "entertainment"
            or row.get("market_type") != "quantity"
            or row.get("mutually_exclusive") is not True
        ):
            continue
        match = _TITLE.fullmatch(text(row.get("name")))
        if not match or not text(match[1]):
            continue
        month = instant(row["resolution_date"]).strftime("%Y-%m")
        groups[scope, month].append((text(match[1]), row, _bins(row, now)))

    cards = []
    for (scope, month), group in sorted(groups.items()):
        if len(group) != 2:
            continue
        group.sort(key=lambda item: key(item[0]))
        names, parents, bins = zip(*group, strict=True)
        if key(names[0]) == key(names[1]) or not all(bins):
            continue
        if any("subject_id" in p for p in parents) and (
            not all(p.get("subject_id") for p in parents)
            or len({str(p["subject_id"]) for p in parents}) != 2
        ):
            continue
        common = sorted(
            (a, b)
            for a, b in bins[0].keys() & bins[1].keys()
            if a and b != float("inf")
        )
        if not 2 <= len(common) <= 6:
            continue
        # Don't hide a more likely band outside the comparison.
        if any(max(col[k][0] for k in common) < max(col.values())[0] for col in bins):
            continue
        cards.append(
            {
                "kind": "opening_weekend",
                "source": scope.source,
                "period": month,
                "unit": "USD M",
                "market_ids": [identifier(p) for p in parents],
                "films": list(names),
                "rows": [
                    {
                        "low": lo,
                        "high": hi,
                        "probabilities": [col[lo, hi][0] for col in bins],
                        "outcome_ids": [col[lo, hi][1] for col in bins],
                    }
                    for lo, hi in common
                ],
            }
        )
    return cards
