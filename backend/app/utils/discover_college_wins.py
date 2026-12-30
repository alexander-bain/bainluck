"""Compare two directly quoted men's college basketball regular-season targets."""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime

from app.utils.discover_comparison_inputs import Record, instant, markets, text
from app.utils.discover_win_targets import FRESH_FOR, priced_teams

# The men's contract uses the starting year. Match both halves of the identity.
_SCHOOLS = {
    "ARIZ": "Arizona",
    "ARK": "Arkansas",
    "DUKE": "Duke",
    "GONZ": "Gonzaga",
    "ILL": "Illinois",
    "KU": "Kansas",
    "LOU": "Louisville",
    "UCLA": "UCLA",
    "UVA": "Virginia",
}
_TARGETS = (24, 27)
_LADDERS = {
    size: {n: f"{n}+ wins" for n in range(15, 15 + 3 * size, 3)} for size in (5, 6)
}


def build_college_wins(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """Select at most one cohort with a common season and settlement instant."""
    groups = defaultdict(list)
    for row, now, scope in markets(rows, as_of):
        if (
            scope.source != "kalshi"
            or scope.category != "championship"
            or row.get("market_type") != "field"
            or row.get("mutually_exclusive") is not False
        ):
            continue
        ticker = re.fullmatch(
            r"KXNCAAMBWINS-([0-9]{2})([A-Z]{2,4})", text(row.get("external_id"))
        )
        if not ticker or ticker[2] not in _SCHOOLS:
            continue
        school = _SCHOOLS[ticker[2]]
        start = 2000 + int(ticker[1])
        end = instant(row["resolution_date"])
        # Settlement trails the regular season. Stop before conference tournaments.
        if (
            text(row.get("name"))
            != f"College Basketball (M): {school} Regular Season Wins"
            or (end.year, end.month) != (start + 1, 3)
            or not datetime(start, 11, 1, tzinfo=UTC)
            <= now
            < datetime(start + 1, 3, 1, tzinfo=UTC)
        ):
            continue
        groups[end, scope, now].append((row, {"name": school}))

    for (end, scope, now), group in sorted(groups.items()):
        schools = priced_teams(group, now, ladders=_LADDERS, targets=_TARGETS)
        if len(schools) < 3:
            continue
        schools.sort(
            key=lambda r: (-r["probabilities"][0], -r["probabilities"][1], r["name"])
        )
        schools = schools[:6]
        oldest = min(r.pop("oldest") for r in schools)
        cutoff = min(datetime(end.year, 3, 1, tzinfo=UTC), oldest + FRESH_FOR)
        return [
            {
                "kind": "college_wins",
                "source": scope.source,
                "year": end.year - 1,
                "thresholds": list(_TARGETS),
                "oldest_quote": oldest.isoformat(),
                "event_cutoff": cutoff.isoformat(),
                "rows": schools,
            }
        ]
    return []
