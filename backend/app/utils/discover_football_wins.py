"""Compare the same three regular-season win targets across NFL clubs."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    live,
    markets,
    probability,
    text,
)

# Venue title fragment and club name. Both the city and ticker must match.
_CLUBS = {
    "ARI": ("Arizona", "Cardinals"),
    "ATL": ("Atlanta", "Falcons"),
    "BAL": ("Baltimore", "Ravens"),
    "BUF": ("Buffalo", "Bills"),
    "CAR": ("Carolina", "Panthers"),
    "CHI": ("Chicago", "Bears"),
    "CIN": ("Cincinnati", "Bengals"),
    "CLE": ("Cleveland", "Browns"),
    "DAL": ("Dallas", "Cowboys"),
    "DEN": ("Denver", "Broncos"),
    "DET": ("Detroit", "Lions"),
    "GB": ("Green Bay", "Packers"),
    "HOU": ("Houston", "Texans"),
    "IND": ("Indianapolis", "Colts"),
    "JAC": ("Jacksonville", "Jaguars"),
    "KC": ("Kansas City", "Chiefs"),
    "LAC": ("Los Angeles C", "Chargers"),
    "LAR": ("Los Angeles R", "Rams"),
    "LV": ("Las Vegas", "Raiders"),
    "MIA": ("Miami", "Dolphins"),
    "MIN": ("Minnesota", "Vikings"),
    "NE": ("New England", "Patriots"),
    "NO": ("New Orleans", "Saints"),
    "NYG": ("New York G", "Giants"),
    "NYJ": ("New York J", "Jets"),
    "PHI": ("Philadelphia", "Eagles"),
    "PIT": ("Pittsburgh", "Steelers"),
    "SEA": ("Seattle", "Seahawks"),
    "SF": ("San Francisco", "49ers"),
    "TB": ("Tampa Bay", "Buccaneers"),
    "TEN": ("Tennessee", "Titans"),
    "WAS": ("Washington", "Commanders"),
}
_TARGETS = (9, 10, 11)
_FRESH = timedelta(days=1)


def _prices(row: Record, now: datetime) -> dict | None:
    # The last leg says "17 wins" because 17 is the regular-season ceiling.
    # Check every rung, including tails we don't display.
    legs = row["outcomes"]
    if len(legs) != 17:
        return None
    by_line = {o.get("name"): o for o in legs if isinstance(o.get("name"), str)}
    previous = 1.0
    stamps, prices, ids = [], [], []
    for n in range(1, 18):
        leg = by_line.get("17 wins" if n == 17 else f"{n}+ wins")
        if not leg or leg.get("external_id") != f"{row['external_id']}-{n}":
            return None
        p = probability(leg)
        if p is None or p > previous or not live(leg, now, parent=row):
            return None
        previous = p
        if n not in _TARGETS:
            continue
        stamp = instant(leg.get("last_updated"))
        bid, ask = leg.get("current_yes_bid"), leg.get("current_yes_ask")
        if (
            not stamp
            or stamp + _FRESH <= now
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


def build_football_wins(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """One matrix per shelf. Never combine seasons or fill gaps with estimates."""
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
            r"KXNFLWINS-([0-9]{2})([A-Z]{2,3})", text(row.get("external_id"))
        )
        if not ticker or ticker[2] not in _CLUBS:
            continue
        label, club = _CLUBS[ticker[2]]
        end = instant(row["resolution_date"])
        # Venue settlement can trail the final week. Retire before January games.
        if (
            text(row.get("name")) != f"Pro Football: {label} Total Wins"
            or end.year != 2000 + int(ticker[1])
            or end.month != 1
            or now.year != end.year - 1
        ):
            continue
        city = (
            label.rsplit(" ", 1)[0]
            if ticker[2] in {"NYJ", "NYG", "LAR", "LAC"}
            else label
        )
        groups[end, scope].append((row, now, city, club))

    for (end, scope), group in sorted(groups.items()):
        names = Counter(club for _, _, _, club in group)
        subjects = Counter(str(r.get("subject_id")) for r, *_ in group)
        legs = Counter(identifier(o) for r, *_ in group for o in r["outcomes"])
        teams = []
        for row, now, city, club in group:
            if names[club] != 1 or any(
                legs[identifier(o)] != 1 for o in row["outcomes"]
            ):
                continue
            if "subject_id" in row and (
                not row["subject_id"] or subjects[str(row["subject_id"])] != 1
            ):
                continue
            if prices := _prices(row, now):
                teams.append({"city": city, "name": club, **prices})
        if len(teams) < 3:
            continue
        teams.sort(
            key=lambda t: (-t["probabilities"][1], -t["probabilities"][2], t["name"])
        )
        teams = teams[:6]
        oldest = min(t.pop("oldest") for t in teams)
        cutoff = min(datetime(end.year, 1, 1, tzinfo=UTC), oldest + _FRESH)
        return [
            {
                "kind": "football_wins",
                "source": scope.source,
                "year": end.year - 1,
                "thresholds": list(_TARGETS),
                "oldest_quote": oldest.isoformat(),
                "event_cutoff": cutoff.isoformat(),
                "rows": teams,
            }
        ]
    return []
