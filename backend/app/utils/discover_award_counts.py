"""Whole-number awards from cumulative Kalshi contracts, with no interpolation."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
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
from app.utils.film_poster_art import lookup_award_poster_art

_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
_SERIES = re.compile(r"(KXOSCARNOMSCOUNT|KXGGCOUNT)-(\d{2})([A-Z]{3})(\d{2})[A-Z0-9]+")
_NOMS = re.compile(r"How many Oscar nominations will (.+) get\?")
_WINS = re.compile(
    r"How many awards will (.+) win at the ([1-9]\d{0,2}(?:st|nd|rd|th)) Golden Globe Awards\?"
)


def _event(row: Record) -> tuple[str, datetime, str, str] | None:
    series = _SERIES.fullmatch(text(row.get("external_id")))
    if not series:
        return None
    try:
        day = datetime(
            2000 + int(series[4]),
            _MONTHS.index(series[3]) + 1,
            int(series[2]),
            tzinfo=UTC,
        )
    except ValueError:
        return None
    name = text(row.get("name"))
    if series[1] == "KXOSCARNOMSCOUNT":
        if match := _NOMS.fullmatch(name):
            return "oscar_nominations", day, "", match[1]
    elif match := _WINS.fullmatch(name):
        return "golden_globe_wins", day, match[2], match[1]
    return None


def _curve(row: Record, now: datetime, measure: str, name: str) -> dict | None:
    nominations = measure == "oscar_nominations"
    syntax = r"Above (0|[1-9]\d?)" if nominations else r"At least ([1-9]\d?)"
    points = {}
    for leg in row["outcomes"]:
        match = re.fullmatch(syntax, text(leg.get("name")))
        p = probability(leg)
        if match is None or p is None or not live(leg, now, parent=row):
            return None
        # "Above 4" is the same integer event as "At least 5".
        n = int(match[1]) + int(nominations)
        if n in points:
            return None
        points[n] = (p, identifier(leg))
    counts = sorted(points)
    if len(counts) < 3 or any(
        b != a + 1 or points[a][0] < points[b][0] for a, b in pairwise(counts)
    ):
        return None
    # F(k) = 1 - P(count >= k+1). A count cannot be negative. For
    # ladders starting above 1 we must observe the left bracket too.
    if (counts[0] > 1 and points[counts[0]][0] <= 0.75) or points[counts[-1]][0] > 0.25:
        return None
    low, median, high = (
        next(n - 1 for n in counts if points[n][0] <= target)
        for target in (0.75, 0.5, 0.25)
    )
    return {
        "name": name,
        "market_id": identifier(row),
        "low": low,
        "median": median,
        "high": high,
        "points": points,
    }


def build_award_counts(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """Keep ceremony, date, venue, scope, settlement and measure distinct."""
    groups = defaultdict(list)
    for row, now, scope in markets(rows, as_of):
        if (
            scope.source != "kalshi"
            or scope.category != "entertainment"
            or row.get("market_type") != "quantity"
            or row.get("mutually_exclusive") is not False
        ):
            continue
        event = _event(row)
        if event:
            measure, day, edition, name = event
            # Settlement can lag by weeks. Stop before the event date in
            # the ticker because the ceremony start time is unknown.
            if day <= now:
                continue
            if key(name) not in {"", "other", "none", "yes", "no"}:
                groups[
                    scope, measure, day, edition, instant(row["resolution_date"])
                ].append((name, row, now))
    cards = []
    for (scope, measure, day, edition, _), group in sorted(groups.items()):
        names = Counter(key(name) for name, _, _ in group)
        contracts = Counter(text(row["external_id"]) for _, row, _ in group)
        identities = Counter(
            str(row["subject_id"]) for _, row, _ in group if row.get("subject_id")
        )
        subjects = []
        for name, row, now in group:
            if names[key(name)] != 1 or contracts[text(row["external_id"])] != 1:
                continue
            if "subject_id" in row and (
                not row["subject_id"] or identities[str(row["subject_id"])] != 1
            ):
                continue
            if subject := _curve(row, now, measure, name):
                subjects.append(subject)
        if not 3 <= len(subjects) <= 6:
            continue
        common = sorted(set.intersection(*(set(s["points"]) for s in subjects)))
        if not common:
            continue
        # If everyone quotes at least one win, show that chance. Otherwise
        # choose the central shared threshold without inspecting the prices.
        target = 1 if common[0] == 1 else common[len(common) // 2]
        for s in subjects:
            s["probability"], s["outcome_id"] = s.pop("points")[target]
        # Only January ceremonies have a supported prior-year film window.
        # Don't illustrate two distinct subjects with the same poster.
        if day.month == 1:
            posters = [
                lookup_award_poster_art(s["name"], film_year=day.year - 1)
                for s in subjects
            ]
            uses = Counter(p["url"] for p in posters if p)
            for s, poster in zip(subjects, posters, strict=True):
                if poster and uses[poster["url"]] == 1:
                    s["art"] = poster
        subjects.sort(key=lambda s: (-s["median"], -s["probability"], key(s["name"])))
        cards.append(
            {
                "source": scope.source,
                "kind": "award_count",
                "measure": measure,
                "year": day.year,
                "event_cutoff": day.isoformat(),
                "edition": edition,
                "threshold": target,
                "axis": [0, max(target, max(s["high"] for s in subjects))],
                "rows": subjects,
            }
        )
    return cards
