"""Cross-subject comparisons from cumulative threshold prices, without extrapolation."""

import itertools
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from math import ceil, floor, isfinite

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

# Only titles whose variable slot is a subject. Keep different measures separate
# even when they share the same display unit (e.g. streams and watched hours).
_MEASURES = {
    "opening weekend box office": "USD M",
    "domestic opening weekend box office": "USD M",
    "worldwide opening weekend box office": "USD M",
    "netflix hours": "hours",
    "netflix views": "views",
    "spotify streams": "streams",
    "youtube views": "views",
    "album sales": "copies",
    "revenue": "USD M",
    "market cap": "USD M",
    "win total": "wins",
    "temperature": "°F",
    "temperature (°f)": "°F",
    "temperature (°c)": "°C",
}
# Anchor the entire descriptor after a separator, quoted title or single
# token. Never slide an unknown territory or subcategory into the name.
_TITLE = re.compile(r'(?:"([^"·]+)"(?: ·)?|([^"·]+) ·|([^\s"·]+)) (.+)')
_MEASURE = re.compile(
    r"(" + "|".join(map(re.escape, _MEASURES)) + r")(?: (?:in|on|for) (.+?))?\??",
    re.IGNORECASE,
)
_RUNG = re.compile(
    r"(?P<above>above |>)?(?P<dollar>\$)?(?P<n>-?(?:0|[1-9]\d*)(?:\.\d+)?)"
    r"(?: ?(?P<suffix>million|billion|k|m|b|%|°f|°c|wins|streams|views|hours|copies))?"
    r"(?P<plus>\+| or higher)?",
    re.IGNORECASE,
)
_FACTOR = {"": 1, "k": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}


def _measure(row: Record) -> tuple[str, str, str, str] | None:
    name = text(row.get("name"))
    # The title alone doesn't identify the platform. Require the venue series.
    if (
        key(row.get("source")) == "kalshi"
        and key(row.get("category")) == "entertainment"
        and re.fullmatch(r"KXYTVIEWSHIGH-[A-Z0-9]+", text(row.get("external_id")))
    ):
        views = re.fullmatch(
            r"([^:]+): Highest daily view count \(("
            r"(?:january|february|march|april|may|june|july|august|september|october|november|december) 20[0-9]{2})\)",
            name,
            re.IGNORECASE,
        )
        if views:
            return views[1], "peak daily youtube views", "views", key(views[2])
    title = _TITLE.fullmatch(name)
    if not title:
        return None
    quoted, separated, single, descriptor = title.groups()
    subject = quoted or separated or single
    deadline = instant(row["resolution_date"])
    # An unanchored rolling label can recur across several calendar periods.
    relative = (
        row.get("window")
        and not row.get("window_end")
        and not re.search(r"\b20\d{2}\b", row["window"])
    )
    cohort = deadline.isoformat() if relative else deadline.strftime("%Y-%m")
    if key(descriptor).removesuffix("?") == "rotten tomatoes score":
        # Settlement cohort only. A deadline is not a theatrical release date.
        return subject, "rotten tomatoes score", "%", cohort
    if not (match := _MEASURE.fullmatch(descriptor)):
        return None
    measure, period = match.groups()
    measure = key(measure)
    if "box office" in measure:
        # A relative title qualifier can refer to different weekends even
        # within one month. Preserve the full clock in that case as well.
        if period and not re.search(r"\b20\d{2}\b", period):
            cohort = deadline.isoformat()
        period = (key(period) + " " + cohort).strip()
    elif not period and not (row.get("window") or row.get("window_end")):
        return None
    elif relative or (period and not re.search(r"\b20\d{2}\b", period)):
        # Relative windows must also have exactly the same settlement clock.
        period = f"{key(period)} {deadline.isoformat()}"
    return subject, measure, _MEASURES[measure], key(period)


def _threshold(name: str, unit: str) -> tuple[float, str] | None:
    match = _RUNG.fullmatch(key(name))
    if not match or bool(match["above"]) == bool(match["plus"]):
        return None
    x, suffix = float(match["n"]), match["suffix"] or ""
    direction = ">" if match["above"] else ">="
    if bool(match["dollar"]) != (unit == "USD M"):
        return None
    if unit == "%":
        if suffix not in ("", "%") or not x.is_integer() or not 0 <= x <= 100:
            return None
        # Integer critic scores. "Above 79" and "80+" denote the same event.
        return x + int(direction == ">"), ">="
    if unit in ("°F", "°C"):
        if suffix != unit.casefold():
            return None
    elif suffix in _FACTOR:
        x *= _FACTOR[suffix]
        if unit == "USD M":
            x /= 1e6
    elif suffix != unit:
        return None
    if not isfinite(x) or (x < 0 and not unit.startswith("°")):
        return None
    if unit in {"wins", "copies", "views", "streams"}:
        # Count after unit conversion. Above 8.5 and 9+ are the same event.
        exact = Decimal(match["n"]) * int(_FACTOR.get(suffix, 1))
        if exact >= 2**53:
            return None
        return (floor(exact) + 1 if direction == ">" else ceil(exact)), ">="
    return x, direction


def _score_band(points: list[tuple[float, float]]) -> dict | None:
    """Exact most probable quoted bin, including bounded tails. Keep its mass."""
    if any((x == 0 and p != 1) or (x == 101 and p != 0) for x, p in points):
        return None
    edges = sorted({0: 1.0, 101: 0.0, **dict(points)}.items())
    bins = [
        (round(p - q, 12), a, b - 1) for (a, p), (b, q) in itertools.pairwise(edges)
    ]
    mass, lo, hi = max(bins, key=lambda b: (b[0], -b[1]))
    return {"low": lo, "high": hi, "band_probability": mass}


def _quantiles(points: list[tuple[float, float]]) -> dict | None:
    """Invert the piecewise-linear survival curve. Use the left edge on ties."""
    if points[0][1] < 0.75 or points[-1][1] > 0.25:
        return None

    def invert(target: float) -> float:
        for (x, p), (y, q) in itertools.pairwise(points):
            if p >= target >= q:
                if p == target:
                    return x
                weight = (p - target) / (p - q)
                return (1 - weight) * x + weight * y
        raise ValueError("unbracketed quantile")

    return {"low": invert(0.75), "median": invert(0.5), "high": invert(0.25)}


def _summarize(row: Record, unit: str, now: datetime) -> dict | None:
    points = {}
    directions = set()
    for leg in row["outcomes"]:
        parsed = _threshold(leg.get("name"), unit)
        price = probability(leg)
        if not parsed or not live(leg, now, parent=row) or price is None:
            return None
        threshold, direction = parsed
        if threshold in points:
            return None
        directions.add(direction)
        points[threshold] = price
    curve = sorted(points.items())
    if (
        len(curve) < 3
        or len(directions) != 1
        or any(a[1] < b[1] for a, b in itertools.pairwise(curve))
    ):
        return None
    return _score_band(curve) if unit == "%" else _quantiles(curve)


def build_ladder_cards(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """Use the native quantity parent once. Ignore binary children and range bins."""
    groups = defaultdict(list)
    for row, now, scope in markets(rows, as_of):
        if (
            row.get("market_type") != "quantity"
            or row.get("mutually_exclusive") is not False
        ):
            continue
        if not (parsed := _measure(row)):
            continue
        subject, metric, unit, period = parsed
        if key(subject) and key(subject) not in {"other", "yes", "no"}:
            groups[scope, metric, unit, period].append((subject, row, now))

    cards = []
    for (scope, metric, unit, period), group in sorted(groups.items()):
        counts = Counter(key(name) for name, _, _ in group)
        identities = Counter(
            str(r["subject_id"]) for _, r, _ in group if r.get("subject_id")
        )
        subjects = []
        for name, row, now in group:
            if "subject_id" in row and (
                not row["subject_id"] or identities[str(row["subject_id"])] != 1
            ):
                continue
            if counts[key(name)] != 1 or not (stats := _summarize(row, unit, now)):
                continue
            subjects.append({"name": name, "market_id": identifier(row), **stats})
        if len(subjects) < 3:
            continue
        subjects.sort(
            key=lambda s: (-s.get("median", s["low"]), -s["high"], key(s["name"]))
        )
        # Partition without repeats or avoidable one/two-subject leftovers.
        start = 0
        while start < len(subjects):
            remaining = len(subjects) - start
            size = remaining if remaining <= 6 else min(6, remaining - 3)
            batch = subjects[start : start + size]
            start += size
            low, high = (
                (0, 100)
                if unit == "%"
                else (min(s["low"] for s in batch), max(s["high"] for s in batch))
            )
            if not high > low:
                continue
            cards.append(
                {
                    "kind": "shared_ladder",
                    "measure": metric,
                    "unit": unit,
                    **scope._asdict(),
                    "period": period,
                    "method": "peak_quoted_bin" if unit == "%" else "linear_quartiles",
                    "axis": [low, high],
                    "rows": batch,
                }
            )
    return cards
