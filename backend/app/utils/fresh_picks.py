"""All-or-nothing daily ID handoff for the private New picks inbox."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket
from app.utils import daily_label_set
from app.utils import fun_label_batch as fun
from app.utils.unified_labeling import get_mixed_batch_items

DIRECTORY = fun.MANIFEST.parent / "fresh_picks_852"
Entry = tuple[str, str, int, str]


class Incomplete(ValueError):
    """The full reviewed list cannot be offered as written."""


def closes(day: str) -> datetime:
    """First instant outside this Pacific day, including clock changes."""
    tomorrow = date.fromisoformat(day) + timedelta(days=1)
    return datetime.combine(
        tomorrow, datetime.min.time(), tzinfo=ZoneInfo("America/Los_Angeles")
    ).astimezone(timezone.utc)


def filename(day: str, entries: Iterable[Entry]) -> str:
    """One hash covers the day, both IDs and exact displayed words. No votes."""
    encoded = json.dumps([day, sorted(entries)], separators=(",", ":")).encode()
    return f"{day}-{hashlib.sha256(encoded).hexdigest()}.json"


def identities(rows: Any) -> dict[int, tuple[str, str]]:
    if not isinstance(rows, list) or not 100 <= len(rows) <= 500:
        raise Incomplete
    matches = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise Incomplete
        venue, key, mid = row
        if (
            venue not in ("kalshi", "polymarket", "odds_api")
            or not isinstance(key, str)
            or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", key)
            or type(mid) is not int
            or not 0 < mid <= 2147483647
            or len(fun.fun_item_key((venue, key))) > 120
        ):
            raise Incomplete
        matches[mid] = (venue, key)
    markets = set(matches.values())
    if len(matches) != len(rows) or len(markets) != len(rows):
        raise Incomplete
    if (
        sum(not fun.fun_reserved(fun.FUN_SINGLES, fun.fun_item_key(m)) for m in markets)
        < 100
    ):
        raise Incomplete
    return matches


async def verified_entries(db: AsyncSession, day: str, directory) -> list[Entry] | None:
    try:
        files = list(directory.glob(f"{day}-*.json"))
        if not files:
            return None
        if len(files) != 1:
            raise Incomplete
        path = files[0]
        index = identities(json.loads(path.read_bytes()))
    except Incomplete:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise Incomplete from exc
    result = await db.execute(
        select(
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.id,
            FuturesMarket.name,
        ).where(
            FuturesMarket.id.in_(sorted(index)),
            FuturesMarket.status == "open",
            FuturesMarket.resolution_date >= closes(day),
        )
    )
    entries = []
    for venue, key, mid, title in result.all():
        if (
            index.get(mid) != (venue, key)
            or not isinstance(title, str)
            or daily_label_set.is_placeholder_card_text(title)
            or "%" in title
        ):
            raise Incomplete
        entries.append((venue, key, mid, title.strip()))
    if len(entries) != len(index) or filename(day, entries) != path.name:
        raise Incomplete
    return entries


def build_spec(day: str, entries: list[Entry]) -> dict:
    items = fun.single_items(
        {(v, k): title for v, k, _, title in entries},
        [(v, k) for v, k, _, _ in entries],
    )
    spec = fun._spec(fun.FUN_BASELINE, items)
    spec["batch_id"] = fun.FRESH_PREFIX + day
    spec["title"] = spec["short_label"] = f"New picks · {day}"
    # Confirm the final mixer would offer the entire frozen population.
    offered = get_mixed_batch_items(spec["batch_id"], spec_override=spec)
    if len(offered) != len(entries):
        raise Incomplete
    return spec


async def load(db: AsyncSession) -> dict | None:
    """Never serve a partial set or move a saved answer to a new position."""
    day = daily_label_set.today_daily_date_str()
    entries = await verified_entries(db, day, DIRECTORY)
    return build_spec(day, entries) if entries else None
