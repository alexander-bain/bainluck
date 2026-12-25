"""Direct quotes for the same three levels on different dates. No interpolation."""

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from itertools import pairwise
from typing import NamedTuple
from zoneinfo import ZoneInfo

from app.utils.discover_comparison_inputs import Record, identifier, instant, live
from app.utils.discover_kalshi_ranks import MAX_AGE, MIN_ROWS, _book
from app.utils.discover_milestones import _eligible, _ordered


class Series(NamedTuple):
    section: str
    title: str
    prefix: str
    sizes: tuple[int, ...]
    decimals: int
    step: int


# Steps in tenths of a percent, basis points and ten-thousandths of a dollar.
_SERIES = {
    "KXCPI": Series("Monthly inflation", "US consumer prices · CPI", "CPI in ", (15,), 1, 1),
    "KX10YRRATEEVENT": Series(
        "Treasury yields", "US 10-year Treasury yield", "US 10Y Treasury yield at ", (13,), 2, 5
    ),
    "KXEURUSDEVENT": Series(
        "Exchange rates", "Euro in US dollars · EUR/USD", "EUR/USD at ", (13, 21), 4, 25
    ),
}
ECONOMIC_PATTERN = "^(" + "|".join(_SERIES) + ")-"
_EASTERN = ZoneInfo("America/New_York")


def _date(m, series, suffix):
    close = instant(m["resolution_date"]).astimezone(_EASTERN)
    if not 2000 <= close.year < 2100 or close.second or close.microsecond:
        return None
    if series == _SERIES["KXCPI"]:
        # The contract names the measured month. The release is the next month.
        month = close.replace(day=1) - timedelta(days=1)
        if (close.hour, close.minute) != (8, 29) or suffix != month.strftime("%y%b").upper():
            return None
        if m["name"] != series.prefix + month.strftime("%B"):
            return None
        return month.strftime("%b %Y")
    # The Treasury book closes one minute before the quoted time, FX at it.
    observed = close + timedelta(minutes=int(series == _SERIES["KX10YRRATEEVENT"]))
    clock = observed.strftime("%I:%M%p").lstrip("0").lower()
    prefix = f"{series.prefix}{clock} ET · "
    if suffix != observed.strftime("%d%b%y%H%M").upper() or not m["name"].startswith(prefix):
        return None
    if not m["name"][len(prefix) :].strip():
        return None
    return f"{observed:%b} {observed.day}, {observed:%Y} {clock}"


def _curve(m, series, now):
    if len(m["outcomes"]) not in series.sizes:
        return None
    points = {}
    for o in m["outcomes"]:
        name = o.get("name")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"Above -?[0-9]{1,3}\.[0-9]{1,4}%?", name)
            or not re.fullmatch("[1-9][0-9]*", str(o.get("id")))
            or str(o.get("market_id", identifier(m))) != identifier(m)
            or not live(o, now, parent=m)
            or not _book(o, now)
        ):
            return None
        value = name[6:].removesuffix("%")
        level = int(value.replace(".", ""))
        fmt = f"{level / 10**series.decimals:.{series.decimals}f}"
        unit = "" if series == _SERIES["KXEURUSDEVENT"] else "%"
        code = fmt if series == _SERIES["KXCPI"] else str(level)
        if (
            name != f"Above {fmt}{unit}"
            or o.get("external_id") != f"{m['external_id']}-T{code}"
            or level % series.step
            or level in points
        ):
            return None
        points[level] = o
    levels = sorted(points)
    if any(b - a != series.step for a, b in pairwise(levels)):
        return None
    return points if _ordered([points[x] for x in levels]) else None


def _table(series, dates):
    if len(dates) < MIN_ROWS:
        return None
    # Keep the nearest dates. Pick useful columns from their exact intersection,
    # even when the venue has moved the endpoints between releases.
    selected = sorted(dates, key=lambda d: instant(d[1]["resolution_date"]))[:6]
    common = set.intersection(*(set(curve) for _, _, curve in selected))
    if len(common) < 3:
        return None
    means = {
        x: sum(curve[x]["current_probability"] for _, _, curve in selected) / len(selected)
        for x in common
    }
    levels = [min(common, key=lambda x: (abs(means[x] - target), x)) for target in (0.7, 0.5, 0.3)]
    if not levels[0] < levels[1] < levels[2]:
        return None
    parents = [m for _, m, _ in selected]
    legs = [leg for m in parents for leg in m["outcomes"]]
    oldest = min(instant(o["last_updated"]) for o in legs)
    # Every rung was used to validate the curve. Even an undisplayed tail
    # aging out must retire the cached table.
    expires = min(
        [oldest + MAX_AGE]
        + [
            instant(record[k])
            for record in parents + legs
            for k in (
                "resolution_date",
                "expiration_time",
                "window_end",
                "expires_at",
                "close_time",
            )
            if record.get(k)
        ]
    )
    return dict(
        kind="milestones",
        source="kalshi",
        section=series.section,
        title=series.title,
        subject="Month" if series == _SERIES["KXCPI"] else "Date",
        columns=[selected[0][2][x]["name"] for x in levels],
        by_subject=True,
        market_ids=[identifier(m) for m in parents],
        field_highs=[
            max(curve[x]["current_probability"] for _, _, curve in selected) for x in levels
        ],
        rows=[
            dict(
                name=label,
                outcome_ids=[identifier(curve[x]) for x in levels],
                probabilities=[curve[x]["current_probability"] for x in levels],
            )
            for label, _, curve in selected
        ],
        oldest_quote=oldest.isoformat(),
        expires_at=expires.isoformat(),
    )


def build_economic_dates(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    now = instant(as_of)
    if not now:
        raise ValueError("as_of must include a time zone")
    groups = defaultdict(list)
    for scope, m in _eligible(rows, now, ECONOMIC_PATTERN):
        if (
            scope.category != "economics"
            or m.get("market_type") != "quantity"
            or m.get("event_id") is not None
            or not re.fullmatch("[1-9][0-9]*", str(m.get("id")))
        ):
            continue
        symbol, suffix = m["external_id"].split("-", 1)
        series = _SERIES[symbol]
        label = _date(m, series, suffix)
        if label and (curve := _curve(m, series, now)):
            groups[symbol, scope].append((label, m, curve))
    cards = {}
    for (symbol, _), dates in sorted(groups.items()):
        if symbol not in cards and (card := _table(_SERIES[symbol], dates)):
            cards[symbol] = card
    return list(cards.values())
