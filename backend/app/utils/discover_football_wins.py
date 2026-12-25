"""Compare the same three regular-season win targets across NFL clubs."""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime

from app.utils.discover_comparison_inputs import Record, instant, markets, text
from app.utils.discover_win_targets import FRESH_FOR, priced_teams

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
_LADDERS = {17: {**{n: f"{n}+ wins" for n in range(1, 17)}, 17: "17 wins"}}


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
        groups[end, scope, now].append((row, {"city": city, "name": club}))

    for (end, scope, now), group in sorted(groups.items()):
        teams = priced_teams(group, now, ladders=_LADDERS, targets=_TARGETS)
        if len(teams) < 3:
            continue
        teams.sort(
            key=lambda t: (-t["probabilities"][1], -t["probabilities"][2], t["name"])
        )
        teams = teams[:6]
        oldest = min(t.pop("oldest") for t in teams)
        cutoff = min(datetime(end.year, 1, 1, tzinfo=UTC), oldest + FRESH_FOR)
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
