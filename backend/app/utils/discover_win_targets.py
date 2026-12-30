"""Validate regular-season ladders before showing named win targets."""

from collections import Counter
from datetime import datetime, timedelta

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    live,
    probability,
)

FRESH_FOR = timedelta(days=1)


def _prices(
    row: Record, now: datetime, lines: dict[int, str], targets: tuple[int, ...]
) -> dict | None:
    # Check every rung, including tails we don't display. In particular,
    # an exact season ceiling is a different label from an open threshold.
    legs = row["outcomes"]
    if len(legs) != len(lines) or not all(n in lines for n in targets):
        return None
    by_line = {o.get("name"): o for o in legs if isinstance(o.get("name"), str)}
    previous = 1.0
    stamps, prices, ids = [], [], []
    for n, label in sorted(lines.items()):
        leg = by_line.get(label)
        if not leg or leg.get("external_id") != f"{row['external_id']}-{n}":
            return None
        p = probability(leg)
        if p is None or p > previous or not live(leg, now, parent=row):
            return None
        previous = p
        if n not in targets:
            continue
        stamp = instant(leg.get("last_updated"))
        bid, ask = leg.get("current_yes_bid"), leg.get("current_yes_ask")
        if (
            not stamp
            or stamp + FRESH_FOR <= now
            or bid is None
            or ask is None
            or not 0 < bid <= p <= ask < 1
            or ask - bid > 0.10 + 1e-12
        ):
            return None
        stamps.append(stamp)
        prices.append(p)
        ids.append(identifier(leg))
    return {
        "oldest": min(stamps),
        "market_id": identifier(row),
        "outcome_ids": ids,
        "probabilities": prices,
    }


def priced_teams(
    group: list[tuple[Record, dict]],
    now: datetime,
    *,
    ladders: dict[int, dict[int, str]],
    targets: tuple[int, ...],
) -> list[dict]:
    """Reject ambiguous teams and reused legs before filtering unpriced entries."""
    names = Counter(team["name"] for _, team in group)
    subjects = Counter(str(r.get("subject_id")) for r, _ in group)
    legs = Counter(identifier(o) for r, _ in group for o in r["outcomes"])
    teams = []
    for row, team in group:
        if names[team["name"]] != 1 or any(
            legs[identifier(o)] != 1 for o in row["outcomes"]
        ):
            continue
        if "subject_id" in row and (
            not row["subject_id"] or subjects[str(row["subject_id"])] != 1
        ):
            continue
        lines = ladders.get(len(row["outcomes"]))
        if lines and (prices := _prices(row, now, lines, targets)):
            teams.append({**team, **prices})
    return teams
