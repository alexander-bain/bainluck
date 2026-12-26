"""Offline CU v2 comparisons of directly quoted Polymarket targets.

A container member is a binary market with its own link, never the price
of a missing rung or an exact finishing position inferred from a top-N bet.
Use the independent review envelope from discover_cu_ladders.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from math import isclose
from typing import NamedTuple

from app.utils.cu_frame import sanitize_cu_frame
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
from app.utils.discover_cu_ladders import _subject

DAY = timedelta(days=1)
MEASURES = (
    "market_cap",
    "nomination",
    "wins",
    "ranking",
    "touchdowns",
    "points",
    "goals",
)


class Target(NamedTuple):
    measure: str
    kind: str
    category: str
    name: str
    period: str
    metric: str
    value: str | None
    unit: str | None
    comparator: str
    label: str
    cutoff: datetime | None = None

    @property
    def curve(self):
        return self.measure, self.metric, self.period, key(self.name)

    def event_key(self, event: str):
        return event if self.measure in ("goals", "points", "nomination") else None

    @property
    def strike(self):
        if self.value is None:
            return Decimal(0)
        if self.measure == "market_cap":
            return Decimal(self.value[:-1]) * (1000 if self.unit == "T" else 1)
        if self.measure == "touchdowns":
            return Decimal(self.value).to_integral_value(rounding=ROUND_CEILING)
        return Decimal(self.value)


def _target(title: str) -> Target | None:
    """Require a literal period or award edition. Parse before looking at CU
    so a missing review cannot hide a crossed rung.
    """
    if m := re.fullmatch(
        r"Will (.+)'s market cap be at least \$([1-9]\d{0,3}(?:\.\d{1,3})?)([BT]) on ([A-Za-z]+ \d{1,2}, 20\d\d)\?",
        title,
    ):
        name, amount, unit, day = m.groups()
        try:
            cutoff = datetime.strptime(day, "%B %d, %Y").replace(tzinfo=UTC)
        except ValueError:
            return None
        return Target(
            "market_cap",
            "org",
            "economics",
            name,
            day,
            "Market cap",
            amount + unit,
            unit,
            "gte",
            "Market cap of at least $" + amount + unit,
            cutoff,
        )

    if m := re.fullmatch(
        r'Will ("[^"]+"|[^"]+) be nominated for (Best [A-Za-z ]+) at the ([1-9]\d{1,2}(?:th|nd|st|rd) Academy Awards)\?',
        title,
    ):
        subject, category, edition = m.groups()
        person = category in {
            "Best Director",
            "Best Actor",
            "Best Actress",
            "Best Supporting Actor",
            "Best Supporting Actress",
        }
        if person == subject.startswith('"'):
            return None
        return Target(
            "nomination",
            "person" if person else "work",
            "entertainment",
            subject.strip('"'),
            edition,
            category,
            None,
            None,
            "eq",
            category + " nomination",
        )

    if m := re.fullmatch(
        r"Will the (.+) have more than (\d{1,2}\.5) wins during the (20\d\d) NFL season\?",
        title,
    ):
        name, line, year = m.groups()
        if float(line) < 17:
            return Target(
                "wins",
                "team",
                "football",
                name,
                year + " NFL season",
                "Wins",
                line,
                "wins",
                "gt",
                f"More than {line} wins",
            )
        return None

    season = re.search(r"\b(20\d\d)-(\d\d)\b", title)
    if not season or (int(season[1]) + 1) % 100 != int(season[2]):
        return None
    year = season[0]
    if m := re.fullmatch(
        rf"Will (.+) win ([1-9]\d?)\+ games in the {year} NBA regular season\?", title
    ):
        if int(m[2]) <= 82:
            return Target(
                "wins",
                "team",
                "basketball",
                m[1],
                year + " NBA regular season",
                "Wins",
                m[2],
                "games",
                "gte",
                f"{m[2]}+ wins",
            )
        return None
    if m := re.fullmatch(
        rf"Will (.+) finish in the top ([1-9]\d?) of the {year} (Bundesliga|Ligue 1|English Premier League) season\?",
        title,
    ):
        return Target(
            "ranking",
            "team",
            "soccer",
            m[1],
            f"{year} {m[3]} season",
            "Rank",
            m[2],
            None,
            "lte",
            f"Top {m[2]} finish",
        )
    if m := re.fullmatch(
        rf"Will (.+) have (\d{{1,2}}(?:\.5)?)\+ (passing|rushing|receiving) touchdowns in the {year} NFL regular season\?",
        title,
    ):
        return Target(
            "touchdowns",
            "person",
            "football",
            m[1],
            year + " NFL regular season",
            m[3],
            m[2],
            "touchdowns",
            "gte",
            f"{m[2]}+ {m[3]} touchdowns",
        )
    if m := re.fullmatch(
        rf"Will (.+) record ([1-9]\d{{0,2}})\+ (points|goals) in the {year} regular season\?",
        title,
    ):
        return Target(
            m[3],
            "person",
            "hockey",
            m[1],
            year + " hockey regular season",
            m[3],
            m[2],
            m[3],
            "gte",
            f"{m[2]}+ {m[3]}",
        )
    return None


def _agrees(t: Target, row: Record, profile: Record) -> bool:
    frame = profile.get("frame")
    if not isinstance(frame, dict):
        return False
    # A normalized date need not be a literal token. Supply the original
    # date to the same writer sanitizer and require the identical result.
    raw = dict(frame)
    if t.cutoff:
        raw["window_date"] = t.period
        if frame.get("horizon_kind") not in ("annual", "multi_year"):
            return False
    else:
        if frame.get("horizon_kind") not in (None, "annual"):
            return False
        if frame.get("window_date") not in (
            None,
            # The season as the title writes it: "2026-27", or "2026" for one year.
            t.period.split()[0] if t.measure != "nomination" else None,
        ):
            return False
    clean, reason = sanitize_cu_frame(raw, title=row["name"])
    return (
        not reason
        and clean == frame
        and profile.get("junk_flags") == []
        and frame["measure"] == t.measure
        and frame["value"] == t.value
        and frame["comparator"] == t.comparator
        and frame["unit"] in (None, t.unit)
        and (not t.cutoff or frame["unit"] == t.unit)
        and row.get("llm_sport_category") == t.category
        and profile.get("topic")
        == (t.category if t.category in ("economics", "entertainment") else "sports")
    )


def _pair(row: Record, now: datetime):
    contract = row.get("external_id")
    volume = row.get("volume_24h")
    if (
        type(volume) not in (int, float)
        or not 0 < volume < float("inf")
        or not isinstance(contract, str)
        or not re.fullmatch(r"0x[0-9a-f]{64}", contract)
        or len(row["outcomes"]) != 2
    ):
        return None
    legs = {text(o.get("name")): o for o in row["outcomes"]}
    if set(legs) != {"Yes", "No"}:
        return None
    deadlines = []
    updates = []
    for leg in [row, *legs.values()]:
        for field in (
            "resolution_date",
            "expiration_time",
            "expires_at",
            "close_time",
            "window_end",
        ):
            if leg.get(field) is not None:
                end = instant(leg.get(field))
                if not end or end <= now:
                    return None
                deadlines.append(end)
        if leg is row:
            continue
        updated = instant(leg.get("last_updated"))
        p = probability(leg)
        bid, ask = leg.get("current_yes_bid"), leg.get("current_yes_ask")
        if (
            not live(leg, now, parent=row)
            or not re.fullmatch("[1-9][0-9]*", identifier(leg))
            or str(leg.get("market_id")) != identifier(row)
            or leg["name"] not in ("Yes", "No")
            or leg.get("external_id") != contract + "_" + leg["name"].lower()
            or not updated
            or not now - DAY < updated <= now
            or p is None
            or bid is None
            or ask is None
            or not 0 < bid <= p <= ask < 1
            or ask - bid > 0.10 + 1e-12
        ):
            return None
        updates.append(updated)
    yes, no = legs["Yes"], legs["No"]
    for a, b in [
        ("probability", "probability"),
        ("yes_bid", "yes_ask"),
        ("yes_ask", "yes_bid"),
    ]:
        if not isclose(yes["current_" + a] + no["current_" + b], 1, abs_tol=1e-9):
            return None
    return yes, min(updates), min(min(updates) + DAY, *deadlines)


class Point(NamedTuple):
    target: Target
    market_id: str
    entity: int
    quote: Record
    oldest: datetime
    expires: datetime
    scope: tuple
    event: str


def _monotone(pairs: list[tuple[Target, Record]]) -> bool:
    # Finishing in the top 10 is easier than finishing in the top 4.
    ordered = sorted(
        pairs, key=lambda pair: pair[0].strike, reverse=pairs[0][0].measure == "ranking"
    )
    return len({t.strike for t, _ in ordered}) == len(ordered) and all(
        left[field] >= right[field]
        for (_, left), (_, right) in zip(ordered, ordered[1:])
        for field in ("current_probability", "current_yes_bid", "current_yes_ask")
    )


def _card(points: list[Point]) -> dict:
    t = points[0].target
    return {
        "kind": "common_target",
        "source": "polymarket",
        "measure": t.measure,
        "period": t.period,
        "target": t.label,
        "oldest_quote": min(p.oldest for p in points).isoformat(),
        "expires_at": min(p.expires for p in points).isoformat(),
        "rows": [
            {
                "name": p.target.name,
                "market_id": p.market_id,
                "outcome_id": identifier(p.quote),
                "probability": p.quote["current_probability"],
            }
            for p in points
        ],
    }


def build_cu_targets(
    rows: Iterable[Record],
    reviews: Iterable[Record],
    *,
    as_of: datetime,
    reserved_market_ids: Iterable[str | int],
) -> list[dict]:
    """Return at most one 3–6 subject comparison per identical question.
    An invalid or unreviewed sibling invalidates the subject's entire curve.
    Reserve all existing links before selecting rows.
    """
    reserved = {str(mid) for mid in reserved_market_ids}
    by_id = defaultdict(list)
    for review in reviews:
        if isinstance(review, Mapping):
            by_id[str(review.get("market_id"))].append(review)
    items = [r for r in rows if isinstance(r, Mapping)]
    legs = [
        o
        for r in items
        if isinstance(r.get("outcomes"), (list, tuple))
        for o in r["outcomes"]
        if isinstance(o, Mapping)
    ]
    counts = Counter(map(identifier, items))
    contracts = Counter(text(r.get("external_id")) for r in items)
    outcomes = Counter(map(identifier, legs))
    tickers = Counter(text(o.get("external_id")) for o in legs)
    valid = {identifier(row): (now, scope) for row, now, scope in markets(items, as_of)}
    curves = defaultdict(list)
    required = Counter()
    for row in items:
        if row.get("source") != "polymarket":
            continue
        t = _target(text(row.get("name")))
        if not t:
            continue
        curve = t.curve
        required[curve] += 1
        mid = identifier(row)
        if (
            mid not in valid
            or counts[mid] != 1
            or not re.fullmatch("[1-9][0-9]*", mid)
            or contracts[text(row.get("external_id"))] != 1
            or len(by_id[mid]) != 1
            or text(row.get("name")) != row.get("name")
            or row.get("market_type") != "container_member"
            or row.get("category") != "game_prop"
            or row.get("mutually_exclusive") is not True
            or row.get("group_id") != text(row.get("group_id"))
            or not re.fullmatch(r"polymarket:[1-9][0-9]*", text(row.get("group_id")))
            or any(
                outcomes[identifier(o)] != 1 or tickers[text(o.get("external_id"))] != 1
                for o in row["outcomes"]
            )
        ):
            continue
        now, scope = valid[mid]
        review = by_id[mid][0]
        subject = _subject(row, review, now)
        if not subject:
            continue
        name, entity, kind, stamp = subject
        profile = review["profile"]
        if (
            name.casefold() != t.name.casefold()
            or kind != t.kind
            or not _agrees(t, row, profile)
        ):
            continue
        pair = _pair(row, now)
        if not pair:
            continue
        yes, oldest, expires = pair
        expires = min(expires, stamp + DAY)
        if t.cutoff:
            if instant(row["resolution_date"]) < t.cutoff:
                continue
            expires = min(t.cutoff, expires)
        elif t.measure != "nomination":
            year = int(t.period[:4])
            if not year <= instant(row["resolution_date"]).year <= year + 1:
                continue
        if expires <= now:
            continue
        # NFL teams have separate venue groups. Only an explicit league,
        # season and statistic can bridge different groups. For hockey and
        # nominations the venue event is also part of the comparison key.
        frame = profile["frame"]
        group = (
            scope,
            key(profile["geography"]),
            frame["horizon_kind"],
            frame["window_date"],
            instant(row["resolution_date"]),
        )
        curves[curve].append(
            Point(t, mid, entity, yes, oldest, expires, group, text(row["group_id"]))
        )

    # Aliases across *different* strikes cannot split a single curve.
    names = defaultdict(set)
    for curve, points in curves.items():
        for p in points:
            names[curve[:3], p.entity].add(curve[3])
    groups = defaultdict(list)
    for curve, points in curves.items():
        if (
            len(names[curve[:3], points[0].entity]) != 1
            or len(points) != required[curve]
            or len({p.entity for p in points}) != 1
            or len({p.scope for p in points}) != 1
            or not _monotone([(p.target, p.quote) for p in points])
        ):
            continue
        for p in points:
            t = p.target
            event = t.event_key(p.event)
            groups[(p.scope, t.measure, t.period, t.label, event)].append(p)
    cards = []
    for points in groups.values():
        entities = Counter(p.entity for p in points)
        unique = [
            p for p in points if entities[p.entity] == 1 and p.market_id not in reserved
        ]
        if len(unique) >= 3:
            unique.sort(
                key=lambda p: (
                    -p.quote["current_probability"],
                    key(p.target.name),
                    p.market_id,
                )
            )
            cards.append(_card(unique[:6]))
    return sorted(
        cards,
        key=lambda c: (
            c["period"],
            c["measure"],
            c["target"],
            c["rows"][0]["market_id"],
        ),
    )
