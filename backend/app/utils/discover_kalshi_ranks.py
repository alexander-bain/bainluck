"""Kalshi comparisons across exact places, team selections and nested ranks."""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import NamedTuple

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

# Also used to narrow the SQL scan. A prefix alone never authorizes a join.
RANK_PATTERN = (
    r"^KX(NFLDRAFTQB|WNBADRAFTPICK|FRPRES1R(1ST|2ND|3RD)|NCAAMBALLAMER|"
    r"NCAAMBAPRANK|CHESSFIDERATING(TOP)?|W?NBATOPDRAFT|NCAAFTOPAPRANK|"
    r"NCAAMBTOPAPRANK|NCAAMBKENPOMTOP|NBAJERSEYTOP|NFLTOPSALES|NBAMERCHTOP|"
    r"NFLFFLEADERTOP)-"
)
MAX_AGE = timedelta(days=1)
MIN_ROWS = 4
_ORD = ("", "1st", "2nd", "3rd")
_MONTHS = "January February March April May June July August September October November December".split()
_CHESS = {
    "": "World Top Chess Players",
    "BLITZ": "Blitz Top Chess Players",
    "WOMEN": "Standard Top Women Chess Players",
}
_SALES = {
    "KXNBAJERSEYTOP": ("Players: End-of-Season Jersey Sales", "NBA jersey sales"),
    "KXNBAMERCHTOP": (
        "Teams: End-of-Season Team Merchandise Sales",
        "NBA team merchandise sales",
    ),
    "KXNFLTOPSALES": ("Players: Merchandise Sales", "NFL merchandise sales"),
}


class Column(NamedTuple):
    topic: str
    title: str
    mode: str
    cutoff: datetime
    rank: int


def _dated(family, period, year, label, mode, end, now):
    """Match the date in the title against the venue's month or day code."""
    topic, cutoff = family, end
    if ("TOP" in family) != (mode == "top"):
        return None
    month = next(
        (i for i, s in enumerate(_MONTHS, 1) if s[:3].upper() == period[:3]),
        None,
    )
    if not month:
        return None
    if family.startswith("KXCHESS"):
        discipline = _CHESS.get(period[3:])
        if not discipline or (end.year, end.month) != (year, month):
            return None
        topic = f"FIDE {discipline}"
        date = f"{_MONTHS[month-1]} {year}"
        name = f"{topic}: {label} Rated in {date}"
        title = f"{topic} · {date}"
    else:
        if not re.fullmatch(r"[A-Z]{3}[0-9]{2}", period):
            return None
        try:
            cutoff = datetime(year, month, int(period[3:]), tzinfo=UTC)
        except ValueError:
            return None
        if not now < cutoff <= end < cutoff + timedelta(days=31):
            return None
        date = f"{_MONTHS[month-1][:3]} {cutoff.day}"
        if family == "KXNCAAMBKENPOMTOP":
            name = f"KenPom Ratings on {date}: {label} Teams"
            title = f"KenPom ratings · {date}, {year}"
        else:
            topic = "Men’s basketball AP poll"
            noun = "Teams" if mode == "top" else "Team"
            name = f"College Basketball (M): {label} Ranked {noun} on {date} AP Poll"
            title = f"{topic} · {date}, {year}"
    return topic, name, title, cutoff


def _column(m: Record, now: datetime) -> Column | None:
    ticker = text(m.get("external_id"))
    end = instant(m["resolution_date"])
    if not end or m.get("market_type") != "field" or not re.match(RANK_PATTERN, ticker):
        return None
    family, code = ticker.split("-", 1)
    if not re.fullmatch(r"[0-9]{2}.+", code):
        return None
    year, tail = 2000 + int(code[:2]), code[2:]
    french = family.startswith("KXFRPRES")
    if m.get("category") != ("politics" if french else "championship"):
        return None
    if ticker != m["external_id"] or end.year not in (year, year + 1):
        return None
    if (
        family in ("KXNFLDRAFTQB", "KXWNBADRAFTPICK", "KXNCAAMBALLAMER")
        and end.year != year
    ):
        return None

    mode, cutoff, topic = "place", end, family
    if french and re.fullmatch(r"-[123]", tail):
        n = int(tail[-1])
        if family != "KXFRPRES1R" + _ORD[n].upper():
            return None
        topic = "France"
        name = f"Next French presidential election: {_ORD[n]} place (1st round)"
        title = f"French presidential election · First round {year}"
    elif family == "KXNCAAMBALLAMER" and tail in ("1ST", "2ND", "3RD"):
        mode, n = "team", int(tail[0])
        name = f"Men’s College Basketball AP All-America {_ORD[n]} Team"
        title = f"Men’s college basketball · AP All-America teams {year}"
    elif family in ("KXNFLDRAFTQB", "KXWNBADRAFTPICK") and re.fullmatch("P[123]", tail):
        n = int(tail[1])
        if family == "KXNFLDRAFTQB":
            name = f"Pro Football {_ORD[n]} Quarterback Drafted in {year}"
            title = f"First quarterbacks drafted · NFL {year}"
        else:
            name = f"Women's Pro Basketball #{n} Overall Pick"
            title = f"WNBA draft order · {year}"
    else:
        part = re.fullmatch(r"([A-Z0-9]*)(R[123]|T5|T10|T25)", tail)
        if not part:
            return None
        period, slot = part.groups()
        mode = "top" if slot.startswith("T") else "place"
        n = int(slot[1:])
        label = f"Top {n}" if mode == "top" else f"#{n}"
        if family in (
            "KXNCAAMBAPRANK",
            "KXNCAAMBTOPAPRANK",
            "KXNCAAMBKENPOMTOP",
            "KXCHESSFIDERATING",
            "KXCHESSFIDERATINGTOP",
        ):
            matched = _dated(family, period, year, label, mode, end, now)
            if not matched:
                return None
            topic, name, title, cutoff = matched
        elif mode != "top" or (end.year != year and family not in _SALES):
            return None
        elif family == "KXNCAAFTOPAPRANK" and period == "FINAL":
            name = f"College Football: {label} Ranked Teams on Final AP Poll"
            title = f"College football · Final AP poll {year}"
        elif family in ("KXNBATOPDRAFT", "KXWNBATOPDRAFT") and not period:
            women = family == "KXWNBATOPDRAFT"
            prefix = "Women's " if women else ""
            name = f"{prefix}Pro Basketball Players Drafted {label}"
            title = f"{'WNBA' if women else 'NBA'} draft · {year}"
        elif family == "KXNFLFFLEADERTOP" and period == "ROOK":
            name = f"{label} Fantasy Rookies"
            title = f"NFL fantasy rookies · {year-1} season"
        elif family in _SALES and period == str(year + 1)[2:] and end.year == year + 1:
            item, subject = _SALES[family]
            name = f"{label} {item}"
            if family == "KXNFLTOPSALES":
                name += f" {year}"
            title = f"{subject} · {year}–{period}"
        else:
            return None
    if name != text(m.get("name")) or m.get("mutually_exclusive") is not (
        mode == "place"
    ):
        return None
    return Column(topic, title, mode, cutoff, n)


def _book(o: Record, now: datetime) -> bool:
    # #2024 POLLER ALIVE. A repeated observation of an unchanged price
    # qualifies. price_changed_at would discard steady, actively read books.
    stamp = instant(o.get("last_updated"))
    p = probability(o)
    bid, ask = o.get("current_yes_bid"), o.get("current_yes_ask")
    return (
        stamp is not None
        and now - MAX_AGE < stamp <= now
        and p is not None
        and bid is not None
        and ask is not None
        and 0 < bid <= p <= ask < 1
        and ask - bid <= 0.10 + 1e-12
    )


def _index(group, columns, now):
    """Bind each cell to an unambiguous parent and outcome before comparing prices."""
    pools = []
    seen_ids = set()
    for n in columns:
        m = group[n]
        mid = identifier(m)
        if not re.fullmatch("[1-9][0-9]*", mid):
            return None
        pool, labels = {}, set()
        for o in m["outcomes"]:
            oid = identifier(o)
            label = key(o.get("name"))
            code = re.fullmatch(
                re.escape(m["external_id"]) + r"-([A-Z0-9]+)",
                text(o.get("external_id")),
            )
            if (
                not code
                or code[0] != o["external_id"]
                or code[1] in pool
                or not label
                or label in labels
                or not re.fullmatch("[1-9][0-9]*", oid)
                or oid in seen_ids
                or str(o.get("market_id", mid)) != mid
                or not live(o, now, parent=m)
            ):
                return None
            seen_ids.add(oid)
            labels.add(label)
            pool[code[1]] = o
        pools.append(pool)

    return pools


def _table(spec: Column, group: dict[int, Record], now: datetime) -> dict | None:
    columns = sorted(group)
    top = spec.mode == "top"
    pools = _index(group, columns, now)
    if not pools:
        return None
    unmatched = dict(pools[0])
    rows = []
    for code in set.intersection(*(set(pool) for pool in pools)):
        legs = [p[code] for p in pools]
        if (
            key(legs[0]["name"])
            in {
                "other",
                "others",
                "field",
                "the field",
                "any other",
                "yes",
                "no",
                "none",
                "someone else",
                "anyone else",
                "none of the above",
            }
            or any(
                any(k in o for o in legs)
                and (not legs[0].get(k) or any(o.get(k) != legs[0][k] for o in legs))
                for k in ("name", "entity_id", "artist")
            )
            or not all(_book(o, now) for o in legs)
        ):
            continue
        values = [o["current_probability"] for o in legs]
        if top:
            if any(
                a[k] > b[k]
                for a, b in pairwise(legs)
                for k in ("current_probability", "current_yes_bid", "current_yes_ask")
            ):
                continue
        elif sum(values) > 1 + 1e-12:
            continue
        del unmatched[code]
        rows.append(
            {
                "name": text(legs[0]["name"]),
                "probabilities": values,
                "outcome_ids": [identifier(o) for o in legs],
                "stamp": min(instant(o["last_updated"]) for o in legs),
                "close": min(
                    [spec.cutoff]
                    + [
                        instant(o[k])
                        for o in legs
                        for k in ("expiration_time", "close_time", "expires_at")
                        if o.get(k)
                    ]
                ),
            }
        )
    # A missing exact-place favorite must not promote another candidate.
    # Top-N and team tables expressly compare a subset with complete books.
    if spec.mode == "place" and rows and unmatched:
        limit = max(probability(o) or 0 for o in unmatched.values())
        rows = [r for r in rows if r["probabilities"][0] >= limit]
        if not any(r["probabilities"][0] > limit for r in rows):
            return None
    if len(rows) < MIN_ROWS:
        return None

    def order(row):
        p = row["probabilities"]
        tie = -p[1] if top else sum(i * v for i, v in enumerate(p, 1)) / sum(p)
        return -p[0], tie, key(row["name"])

    rows.sort(key=order)
    rows = rows[:6]
    oldest = min(row.pop("stamp") for row in rows)
    expires = min(
        [spec.cutoff, oldest + MAX_AGE]
        + [row.pop("close") for row in rows]
        + [
            instant(m[k])
            for m in group.values()
            for k in (
                "expiration_time",
                "resolution_date",
                "window_end",
                "expires_at",
                "close_time",
            )
            if m.get(k)
        ]
    )
    # Missing books can hide a favorite. Never promote a subset leader or
    # expose an unusable quote in the outside-the-table caption.
    highs = []
    for i, pool in enumerate(pools):
        best = max(row["probabilities"][i] for row in rows)
        higher = any(
            o.get("current_probability") is not None
            and (probability(o) is None or o["current_probability"] > best)
            for o in pool.values()
        )
        highs.append(None if higher else best)
    return {
        "kind": "podium",
        "field_highs": highs,
        "rank_type": spec.mode,
        "source": "kalshi",
        "title": spec.title,
        "market_ids": [identifier(group[n]) for n in columns],
        "columns": columns,
        "rows": rows,
        "oldest_quote": oldest.isoformat(),
        "expires_at": expires.isoformat(),
    }


def _cohorts(rows: Iterable[Record], as_of: datetime):
    groups = defaultdict(dict)
    for m, now, scope in markets(rows, as_of):
        if scope.source != "kalshi" or not (col := _column(m, now)):
            continue
        group = groups[scope, instant(m["resolution_date"]), col._replace(rank=0)]
        group[col.rank] = None if col.rank in group else m
    for (_, _, spec), group in groups.items():
        allowed = (
            ([5, 10], [5, 25], [5, 10, 25]) if spec.mode == "top" else ([1, 2, 3],)
        )
        if all(group.values()) and sorted(group) in allowed:
            yield spec, group


def build_kalshi_ranks(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """One nearest qualifying date per list. Never join a final to a weekly poll."""
    choices = {}
    for spec, group in _cohorts(rows, as_of):
        if not (card := _table(spec, group, as_of)):
            continue
        priority = (spec.cutoff, -len(card["rows"]), card["market_ids"])
        if spec.topic not in choices or priority < choices[spec.topic][0]:
            choices[spec.topic] = priority, card
    return [c for _, c in sorted(choices.values())]
