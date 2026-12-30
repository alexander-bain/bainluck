"""Compare teams on one season's five-win or five-point Kalshi lines."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    live,
    markets,
    probability,
    text,
)

# Match the venue label as well as the team code. In particular, LA has
# two different basketball contracts. Unknown spellings wait for review.
_NBA = {
    "ATL": "Atlanta",
    "BKN": "Brooklyn",
    "BOS": "Boston",
    "CHA": "Charlotte",
    "CHI": "Chicago",
    "CLE": "Cleveland",
    "DAL": "Dallas",
    "DEN": "Denver",
    "DET": "Detroit",
    "GSW": "Golden State",
    "HOU": "Houston",
    "IND": "Indiana",
    "LAC": "Los Angeles C",
    "LAL": "Los Angeles L",
    "MEM": "Memphis",
    "MIA": "Miami",
    "MIL": "Milwaukee",
    "MIN": "Minnesota",
    "NOP": "New Orleans",
    "NYK": "New York",
    "OKC": "Oklahoma City",
    "ORL": "Orlando",
    "PHI": "Philadelphia",
    "PHX": "Phoenix",
    "POR": "Portland",
    "SAC": "Sacramento",
    "SAS": "San Antonio",
    "TOR": "Toronto",
    "UTA": "Utah",
    "WAS": "Washington",
}
_NHL = {
    "ANA": "Ducks",
    "BOS": "Bruins",
    "BUF": "Sabres",
    "CAR": "Hurricanes",
    "CBJ": "Blue Jackets",
    "CGY": "Flames",
    "CHI": "Blackhawks",
    "COL": "Avalanche",
    "DAL": "Stars",
    "DET": "Red Wings",
    "EDM": "Oilers",
    "MIN": "Wild",
    "MTL": "Canadiens",
    "NJ": "Devils",
    "NSH": "Predators",
    "NYR": "Rangers",
    "SEA": "Kraken",
    "SJ": "Sharks",
    "TB": "Lightning",
    "TOR": "Maple Leafs",
    "UTA": "Mammoth",
    "VGK": "Golden Knights",
    "WSH": "Capitals",
}
_PRICE_LIFETIME = timedelta(days=1)
_SERIES = re.compile(r"(KXNBAWINS|KXNHLSEASONPTS)-([0-9]{2})([A-Z]{2,3})")


def _team(row: Record, now: datetime, name: str, target: int) -> dict | None:
    unit, maximum = ("wins", 82) if target == 50 else ("points", 164)
    points = {}
    stamps = {}
    for leg in row["outcomes"]:
        line = re.fullmatch(r"([1-9][0-9]{0,2})\+ " + unit, text(leg.get("name")))
        p = probability(leg)
        if line is None or p is None or not live(leg, now, parent=row):
            return None
        n = int(line[1])
        if (
            n > maximum
            or n % 5
            or n in points
            or leg.get("external_id") != f"{row['external_id']}-{n}"
        ):
            return None
        stamp = instant(leg.get("last_updated"))
        if stamp is None:
            return None
        stamps[n] = stamp
        points[n] = (Decimal(str(p)), identifier(leg))

    steps = sorted(points)
    if len(steps) < 3 or target not in points:
        return None
    for a, b in pairwise(steps):
        if b != a + 5 or points[a][0] < points[b][0]:
            return None
    # Never price a band across a stale line. Use the contiguous fresh
    # interval around the quoted target. The tails below must still prove
    # the peak even if their entire mass lands in one five-unit range.
    if stamps[target] + _PRICE_LIFETIME <= now:
        return None
    left = right = target
    while left - 5 in stamps and stamps[left - 5] + _PRICE_LIFETIME > now:
        left -= 5
    while right + 5 in stamps and stamps[right + 5] + _PRICE_LIFETIME > now:
        right += 5
    if right - left < 10:
        return None
    steps = range(left, right + 1, 5)
    # P(45–49 wins) = P(45+) - P(50+). Integer results, no interpolation.
    # Decimal keeps identical differences tied even at different prices.
    bands = {a: points[a][0] - points[b][0] for a, b in pairwise(steps)}
    peak = max(bands.values())
    # A tail could conceal a larger bin. Never pick one of two equal peaks.
    if (
        peak <= max(1 - points[steps[0]][0], points[steps[-1]][0])
        or list(bands.values()).count(peak) != 1
    ):
        return None
    low = max(bands, key=bands.__getitem__)
    return {
        "oldest": min(stamps[n] for n in steps),
        "name": name,
        "market_id": identifier(row),
        "outcome_id": points[target][1],
        "probability": float(points[target][0]),
        "low": low,
        "high": low + 4,
        "band_probability": float(peak),
        "band_outcome_ids": [points[low][1], points[low + 5][1]],
    }


def build_season_totals(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """At most one comparison per league, with a common quoted threshold."""
    groups = defaultdict(list)
    for row, now, scope in markets(rows, as_of):
        if (
            scope.source != "kalshi"
            or scope.category != "championship"
            or row.get("market_type") != "field"
            or row.get("mutually_exclusive") is not False
        ):
            continue
        ticker = _SERIES.fullmatch(text(row.get("external_id")))
        if not ticker:
            continue
        basketball = ticker[1] == "KXNBAWINS"
        code = ticker[3]
        name = (_NBA if basketball else _NHL).get(code)
        if not name:
            continue
        title = (
            f"Pro Basketball: {name} Total Wins"
            if basketball
            else f"NHL: {code} {name} Total Points"
        )
        end = instant(row["resolution_date"])
        if (
            text(row.get("name")) != title
            or end.year != 2000 + int(ticker[2])
            or end.month not in (4, 5, 6)
        ):
            continue
        # The venue can settle weeks after the regular season ends.
        # Retire the comparison before the final games in April.
        if now >= datetime(end.year, 4, 1, tzinfo=UTC):
            continue
        groups[end, scope, basketball].append((row, now, name))

    cards = []
    seen = set()
    for (end, scope, basketball), group in sorted(groups.items()):
        if basketball in seen:
            continue
        target = 50 if basketball else 100
        names = Counter(name for _, _, name in group)
        identities = Counter(
            str(r["subject_id"]) for r, _, _ in group if r.get("subject_id")
        )
        teams = []
        for row, now, name in group:
            if names[name] != 1:
                continue
            if "subject_id" in row and (
                not row["subject_id"] or identities[str(row["subject_id"])] != 1
            ):
                continue
            if team := _team(row, now, name, target):
                teams.append(team)
        if len(teams) < 3:
            continue
        teams.sort(key=lambda team: (-team["probability"], team["name"]))
        teams = teams[:6]
        low = min(target, *(t["low"] for t in teams))
        high = max(target, *(t["high"] + 1 for t in teams))
        oldest = min(t.pop("oldest") for t in teams)
        cutoff = min(datetime(end.year, 4, 1, tzinfo=UTC), oldest + _PRICE_LIFETIME)
        cards.append(
            {
                "event_cutoff": cutoff.isoformat(),
                "oldest_quote": oldest.isoformat(),
                "kind": "season_total",
                "source": scope.source,
                "year": end.year,
                "measure": "nba_wins" if basketball else "nhl_points",
                "threshold": target,
                "axis": [max(0, low - 5), high + 5],
                "rows": teams,
            }
        )
        seen.add(basketball)
    return cards
