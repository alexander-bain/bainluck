"""Live first-screen examples for Oddly Fun (/guess/start & Play Door, #15061, 695: A)."""

from __future__ import annotations

import inspect
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.utils.guess_daily as guess_daily
from app.models.models import GuessDailyEdition
from app.utils.guess_daily import (
    _read_outcome_percent,
    _schedule_market_ids,
)

FIRST_SCREEN_EXAMPLES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "first_screen_examples.json"
)
MIN_EXAMPLE_PERCENT = 3
MAX_EXAMPLE_PERCENT = 97
REQUIRED_EXAMPLE_COUNT = 3


def load_first_screen_examples_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Load the static group-ordered first-screen example candidates JSON."""
    target = FIRST_SCREEN_EXAMPLES_PATH if path is None else path
    with target.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ValueError("Invalid first_screen_examples.json structure.")
    return data


def _collect_pack_market_ids(pack_json: Any) -> set[int]:
    ids: set[int] = set()
    if not isinstance(pack_json, Mapping):
        return ids
    for card in pack_json.get("cards") or ():
        if not isinstance(card, Mapping):
            continue
        raw_mid = card.get("market_id")
        if isinstance(raw_mid, int) and not isinstance(raw_mid, bool):
            ids.add(raw_mid)
        for target in card.get("follow_targets") or ():
            if isinstance(target, Mapping):
                mid = target.get("market_id")
                if isinstance(mid, int) and not isinstance(mid, bool):
                    ids.add(mid)
        src = card.get("source")
        if isinstance(src, Mapping):
            mid = src.get("market_id")
            if isinstance(mid, int) and not isinstance(mid, bool):
                ids.add(mid)
        for opt in card.get("options") or ():
            if isinstance(opt, Mapping):
                mid = opt.get("market_id")
                if isinstance(mid, int) and not isinstance(mid, bool):
                    ids.add(mid)
    return ids


def _collect_snapshot_market_ids(snapshot_json: Any) -> set[int]:
    ids: set[int] = set()
    if not isinstance(snapshot_json, Sequence) or isinstance(snapshot_json, (str, bytes)):
        return ids
    for row in snapshot_json:
        if not isinstance(row, Mapping):
            continue
        mid = row.get("market_id")
        if isinstance(mid, int) and not isinstance(mid, bool):
            ids.add(mid)
    return ids


def collect_excluded_market_ids(
    day_pt: date,
    *,
    schedule: Optional[Mapping[str, Any]] = None,
    edition: Optional[GuessDailyEdition] = None,
) -> set[int]:
    """Return market IDs in today's frozen edition or any scheduled day >= day_pt."""
    excluded: set[int] = set()
    sched = schedule if schedule is not None else guess_daily.load_daily_schedule()
    days = sched.get("days") if isinstance(sched, Mapping) else None
    if isinstance(days, Mapping):
        for raw_day, raw_entry in days.items():
            if not isinstance(raw_day, str) or not isinstance(raw_entry, Mapping):
                continue
            try:
                entry_day = date.fromisoformat(raw_day)
            except ValueError:
                continue
            if entry_day >= day_pt:
                excluded.update(_schedule_market_ids(raw_entry))

    if edition is not None:
        excluded.update(_collect_snapshot_market_ids(getattr(edition, "source_snapshot", None)))
        excluded.update(_collect_pack_market_ids(getattr(edition, "pack_json", None)))
    return excluded


async def _load_today_edition(db: Optional[AsyncSession], day_pt: date) -> Optional[GuessDailyEdition]:
    if db is None:
        return None
    res = db.execute(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day_pt))
    if inspect.isawaitable(res):
        res = await res
    return res.scalars().first()


async def resolve_first_screen_examples(
    db: Optional[AsyncSession],
    *,
    today_pt: Optional[date] = None,
    now: Optional[datetime] = None,
    config: Optional[Mapping[str, Any]] = None,
    schedule: Optional[Mapping[str, Any]] = None,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Resolve up to three live `{percent, clause}` examples, or return `[]`.

    Picks the first usable candidate from each of the three groups in
    ``first_screen_examples.json``. Never returns 1 or 2 items, never fabricates
    a price, never makes an LLM call, and skips markets that are not open, have
    whole percent outside ``[3, 97]``, or appear in today's frozen edition or
    any hand-written day from today on.
    """
    target_day = today_pt or guess_daily.today_pt()
    ref_utc = now or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)

    cfg = config if config is not None else load_first_screen_examples_config()
    groups = cfg.get("groups") if isinstance(cfg, Mapping) else None
    if not isinstance(groups, Sequence) or len(groups) != REQUIRED_EXAMPLE_COUNT:
        return []

    edition = await _load_today_edition(db, target_day)
    excluded_ids = collect_excluded_market_ids(
        target_day,
        schedule=schedule,
        edition=edition,
    )

    picked: list[dict[str, Any]] = []
    chosen_market_ids: set[int] = set()

    for group in groups:
        if not isinstance(group, Mapping):
            return []
        entries = group.get("entries")
        if not isinstance(entries, Sequence):
            return []

        picked_for_group: Optional[dict[str, Any]] = None
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            raw_mid = entry.get("market_id")
            outcome_name = entry.get("outcome")
            clause = entry.get("clause")
            if (
                isinstance(raw_mid, bool)
                or not isinstance(raw_mid, int)
                or not isinstance(outcome_name, str)
                or not outcome_name.strip()
                or not isinstance(clause, str)
                or not clause.strip()
            ):
                continue
            if raw_mid in excluded_ids or raw_mid in chosen_market_ids:
                continue

            if market_details is not None:
                details = market_details
            else:
                if db is None:
                    continue
                details = await guess_daily.load_site_market_details(db, [raw_mid])

            resolved = _read_outcome_percent(details, raw_mid, outcome_name, ref_utc)
            if resolved is None:
                continue
            pct = int(resolved[0])
            if not (MIN_EXAMPLE_PERCENT <= pct <= MAX_EXAMPLE_PERCENT):
                continue
            if pct <= 0 or pct >= 100:
                continue

            chosen_market_ids.add(raw_mid)
            picked_for_group = {
                "percent": pct,
                "clause": clause.strip(),
            }
            break

        if picked_for_group is None:
            return []
        picked.append(picked_for_group)

    return picked if len(picked) == REQUIRED_EXAMPLE_COUNT else []
