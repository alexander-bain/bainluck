"""Budget balances share a signed percentage-of-GDP axis within one release."""

import math
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise

from app.utils.discover_comparison_inputs import Record, identifier, instant, live, text
from app.utils.discover_kalshi_ranks import MAX_AGE, _book
from app.utils.discover_ladders import _quantiles
from app.utils.discover_milestones import _eligible, _ordered

# The US ticker has no country suffix. Only accept it with the explicit US title.
_COUNTRIES = {
    "": "US",
    "CN": "China",
    "DE": "Germany",
    "FR": "France",
    "GB": "United Kingdom",
    "IT": "Italy",
    "JP": "Japan",
}
_RELEASE = re.compile(r"KXGOVBAL-([0-9]{2})APR20([A-Z]{0,2})")
_THRESHOLD = re.compile(r"Above (-[1-9]?[0-9]\.[05])% of GDP")


def _balance(m, now):
    # Require the complete seven half-point rungs. Never bridge a missing,
    # stale or inverted threshold, including a tail beyond the middle 50%.
    if len(m["outcomes"]) != 7:
        return None
    points = {}
    for leg in m["outcomes"]:
        match = _THRESHOLD.fullmatch(text(leg.get("name")))
        if (
            not match
            or match[0] != leg["name"]
            or leg.get("external_id") != f"{m['external_id']}-T{match[1]}"
            or str(leg.get("market_id", identifier(m))) != identifier(m)
            or not re.fullmatch("[1-9][0-9]*", identifier(leg))
            or not live(leg, now, parent=m)
            or not _book(leg, now)
        ):
            return None
        value = float(match[1])
        if value >= 0 or value in points:
            return None
        points[value] = leg
    values = sorted(points)
    if any(b - a != 0.5 for a, b in pairwise(values)) or not _ordered(
        [points[x] for x in values]
    ):
        return None
    return _quantiles([(x, points[x]["current_probability"]) for x in values])


def build_budget_balances(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    now = instant(as_of)
    if not now:
        raise ValueError("as_of must include a time zone")
    groups = defaultdict(list)
    for scope, m in _eligible(rows, now, r"^KXGOVBAL-"):
        event = _RELEASE.fullmatch(m["external_id"])
        if (
            not event
            or event[2] not in _COUNTRIES
            or scope.category != "economics"
            or m.get("event_id") is not None
            or m.get("market_type") != "quantity"
            or not re.fullmatch("[1-9][0-9]*", identifier(m))
        ):
            continue
        end = instant(m["resolution_date"])
        year = 1999 + int(event[1])
        country = _COUNTRIES[event[2]]
        prefix = country + "’s" if event[2] else country
        if (
            (end.year, end.month, end.day) != (year + 1, 4, 20)
            or year > now.year
            or m["name"] != f"{prefix} government budget balance in {year}"
        ):
            continue
        if stats := _balance(m, now):
            row = dict(name=country, market_id=identifier(m), **stats)
            groups[end, scope].append((row, m))
    for (end, scope), group in sorted(groups.items()):
        if len(group) < 3:
            continue
        group.sort(key=lambda pair: (-pair[0]["median"], pair[0]["name"]))
        chosen = group[:6]
        subjects = [r for r, _ in chosen]
        parents = [m for _, m in chosen]
        legs = [o for m in parents for o in m["outcomes"]]
        oldest = min(instant(o["last_updated"]) for o in legs)
        expires = min(
            [oldest + MAX_AGE, end]
            + [
                instant(m[k])
                for m in parents + legs
                for k in ("expiration_time", "expires_at", "close_time", "window_end")
                if m.get(k)
            ]
        )
        return [
            dict(
                kind="shared_ladder",
                measure="government budget balance",
                method="linear_quartiles",
                period=str(end.year - 1),
                unit="% of GDP",
                **scope._asdict(),
                axis=[2 * math.floor(min(r["low"] for r in subjects) / 2), 0],
                rows=subjects,
                oldest_quote=oldest.isoformat(),
                expires_at=expires.isoformat(),
            )
        ]
    return []
