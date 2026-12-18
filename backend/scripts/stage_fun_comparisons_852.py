"""Stage tomorrow's uncertain market pairs for the owner web inbox.

Run python -m scripts.stage_fun_comparisons_852 with the private pairs file on
stdin. Default is a fully offline shape check. Only --apply opens a database
session. No titles, votes, model weights or account identifiers on the wire.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import json
import sys
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.services.durable_snapshots import publish_cas_snapshot, read_snapshot
from app.services.fun_choices import _SOURCE_SETS
from app.utils.daily_label_set import utc_now
from app.utils.durable_state import DurableEnvelope
from app.utils.fun_choices import practice_key
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE

PACIFIC = ZoneInfo("America/Los_Angeles")
VERSION = "fun-choice-rank/v1"


def validate(data: dict, now: datetime) -> set[str]:
    if now.utcoffset() is None:
        raise ValueError("Missing time zone")
    tomorrow = (now.astimezone(PACIFIC).date() + timedelta(days=1)).isoformat()
    if (
        not isinstance(data, dict)
        or set(data) != {"day", "pairs"}
        or data["day"] != tomorrow
        or not isinstance(data["pairs"], list)
        or not 1 <= len(data["pairs"]) <= 2500
    ):
        raise ValueError("Expected tomorrow's pair order")
    keys = set()
    for pair in data["pairs"]:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(practice_key(k) for k in pair)
            or pair[0] == pair[1]
            or keys.intersection(pair)
        ):
            raise ValueError("Need distinct eligible keys")
        keys.update(pair)
    return keys


async def stage(db: AsyncSession, data: dict) -> str:
    now = utc_now()
    local = now.astimezone(PACIFIC)
    keys = validate(data, now)
    # Even on the longest Pacific day the next board cannot outlive its 36h read limit.
    if not 15 <= local.hour < 23:
        raise ValueError("Stage between 3 PM and 11 PM Pacific")
    owners = (
        (
            await db.execute(
                select(User.id)
                .where(User.access_level == "owner", User.deletion_retry_at.is_(None))
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    if len(owners) != 1:
        raise ValueError("Need a single active owner")
    uid = owners[0]
    scope = (
        select(RankingGrade.item_key)
        .where(
            RankingGrade.surface == SURFACE_LABEL_TRIAGE,
            RankingGrade.slate_id.in_(_SOURCE_SETS),
            RankingGrade.grader == f"user:{uid}",
            RankingGrade.expert.is_(True),
            RankingGrade.item_key.in_(sorted(keys)),
            RankingGrade.graded_at < now,
        )
        .distinct()
    )
    if set((await db.execute(scope)).scalars()) != keys:
        raise ValueError("Keys outside the practice inventory")
    identity = f"fun-choice-rank:{uid}"
    old = await read_snapshot(
        db, identity, expected_version=VERSION, max_age_s=10 * 365 * 86400, now=now
    )
    payload = {"day": data["day"], "pairs": data["pairs"]}
    expected = None
    if not old.missing:
        if not old.ok or old.envelope is None or old.envelope.identity != identity:
            raise ValueError("Cannot verify previous order")
        previous = old.envelope.payload
        if not isinstance(previous, dict) or not isinstance(previous.get("day"), str):
            raise ValueError("Invalid previous order")
        if previous["day"] == data["day"]:
            if previous.get("pairs") != data["pairs"]:
                raise ValueError("Order already frozen")
            return "unchanged"
        if previous["day"] > local.date().isoformat():
            raise ValueError("Unexpected future order")
        if previous["day"] == local.date().isoformat():
            current = {"day": previous["day"], "pairs": previous.get("pairs")}
            validate(current, local - timedelta(days=1))
            payload["previous"] = current
        expected = old.envelope.generation
    stamp = utc_now()
    if not 0 <= (stamp - now).total_seconds() <= 60:
        raise ValueError("Preparation expired")
    entry = DurableEnvelope.build(
        identity=identity,
        schema_version=VERSION,
        payload=payload,
        generated_at=stamp,
        source="inbox-order",
    )
    status = await publish_cas_snapshot(db, entry, expected_generation=expected)
    if status.get("status") != "ok":
        raise ValueError("Order was not committed")
    return "staged"


async def apply(data):
    from app.tasks.base import get_task_session

    async with get_task_session() as session:
        return await stage(session, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError()
        data = json.loads(raw)
        validate(data, utc_now())
        status = asyncio.run(apply(data)) if args.apply else "checked locally"
    except Exception:
        raise SystemExit(
            "Order check failed. Inspect the private inputs and previous publication."
        ) from None
    print(status, len(data["pairs"]))


if __name__ == "__main__":
    main()
