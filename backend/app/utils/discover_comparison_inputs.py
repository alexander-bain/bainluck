"""Shared boundary for comparison cards built from an open-catalog snapshot."""

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from math import isfinite
from typing import Any, NamedTuple

Record = Mapping[str, Any]


def text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def key(value: object) -> str:
    return text(value).casefold()


def instant(value: object) -> datetime | None:
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    return None


#: The times at which :func:`live` closes a market or an answer.
DEADLINES = ("expiration_time", "resolution_date", "expires_at", "close_time")


def live(row: Record, now: datetime, *, parent: Record | None = None) -> bool:
    """Outcomes inherit parent status and clock only when those fields are absent."""
    if (
        parent is not None
        and row.get("resolution_date") is not None
        and instant(row["resolution_date"]) != instant(parent["resolution_date"])
    ):
        return False
    # Losing outcomes carry False. Either recorded result closes a leg.
    if row.get("is_winner") is not None or row.get("resolution_source") is not None:
        return False
    if row.get("status", "open") != "open" or any(
        row.get(k)
        for k in (
            "settled",
            "is_settled",
            "resolved",
            "is_resolved",
            "settled_at",
            "resolved_at",
            "expired",
            "is_expired",
            "is_closed",
            "cancelled",
            "is_cancelled",
            "closed_at",
            "retracted",
            "withdrawn",
            "withdrawn_at",
        )
    ):
        return False
    if row.get("last_updated") is not None:
        stamp = instant(row["last_updated"])
        if stamp is None or stamp > now:
            return False
    for name in DEADLINES:
        if row.get(name) is not None:
            deadline = instant(row[name])
            if deadline is None or deadline <= now:
                return False
    return True


def identifier(row: Record) -> str:
    value = row.get("id")
    if type(value) is int and value > 0:
        return str(value)
    return text(value)


def probability(row: Record) -> float | None:
    bid, ask = row.get("current_yes_bid"), row.get("current_yes_ask")
    if any(
        value is not None and (type(value) not in (float, int) or not 0 <= value <= 1)
        for value in (bid, ask)
    ):
        return None
    if bid is not None and ask is not None and bid > ask:
        return None
    p = row.get("current_probability")
    if type(p) in (float, int) and 0 <= p <= 1 and isfinite(p):
        return float(p)
    return None


class Scope(NamedTuple):
    source: str
    category: str
    region: str
    window: str
    entity_type: str
    list_id: str
    window_start: str
    window_end: str
    chart: str
    territory: str


def markets(
    rows: Iterable[Record], as_of: datetime
) -> Iterator[tuple[Record, datetime, Scope]]:
    """Use exact venue and catalog scope. Never pick a revision by input order."""
    now = instant(as_of)
    if now is None:
        raise ValueError("as_of must include a time zone")
    items = [r for r in rows if isinstance(r, Mapping) and identifier(r)]
    counts = Counter((key(r.get("source")), identifier(r)) for r in items)
    for row in items:
        scope = Scope(
            *(
                (
                    key(row.get(k))
                    if k not in ("list_id", "window_start", "window_end")
                    else text(row.get(k))
                )
                for k in Scope._fields
            )
        )
        if (
            not scope.source
            or not scope.category
            or counts[scope.source, identifier(row)] != 1
        ):
            continue
        if any(k in row and not text(row[k]) for k in Scope._fields):
            continue
        if ("window_start" in row) != ("window_end" in row):
            continue
        if "window_end" in row:
            start, finish = instant(row["window_start"]), instant(row["window_end"])
            if not start or not finish or finish <= start or finish <= now:
                continue
        if (
            row.get("status") != "open"
            or not instant(row.get("resolution_date"))
            or not live(row, now)
        ):
            continue
        legs = row.get("outcomes")
        if not isinstance(legs, (list, tuple)) or not legs:
            continue
        if not all(isinstance(o, Mapping) and identifier(o) for o in legs):
            continue
        if len({identifier(o) for o in legs}) != len(legs):
            continue
        if any(
            field in leg and leg[field] != row.get(field)
            for leg in legs
            for field in Scope._fields
        ):
            continue
        yield row, now, scope
