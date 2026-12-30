"""Write comparison captions for collections, offline (#13551).

Run from backend with PYTHONPATH=. python3 scripts/write_comparison_captions.py
--source-file saved.json, or --live for a read-only, bounded read of the stored
collections (add --slug to pick some). --out writes the report to a file.

Nothing is switched on by a run. The report holds one ``caption`` block for each
collection that has a reason we can prove, and the reason why not for every other one.
A caption goes live when its block is put under ``rule.caption`` in the collection's own
file in ``backend/data`` and that change is merged (575: A). From then on the server checks
it every time it builds the page and hides it as soon as it is no longer true.

Not yet, though: a page that is open streams new chances by itself, and it does not make
this check on them. ``test_none_is_stored_before_an_open_page_can_check_it`` fails as
long as that is so, and the change that teaches the page the check takes it out.

--discover-fields uses saved collections with a 'field' snapshot (the open
market's id, market_type, market_metadata, outcome_count and complete outcomes).
Each outcome needs id, name, probability and observed_at, matching the roundup
rows. This mode uses fixed copy, with no drafts or live reads.

--machinery uses saved collections with a slug and the complete feed_item from
a single independent-outcome spotlight. Both the original market order and
the order shown on the card must still match at read time.

--drafts takes a file of {slug: "two sentences"} from a person. A draft is used only when
the fact sheet proves every word of it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.utils.comparison_caption_writer import Facts, Record, write_caption


def _record(team: Any, now: datetime) -> Record | None:
    """The team's record, when the repository's own rule says it may be printed."""
    from app.utils.standings_shape import record_text

    as_of = team.standings_updated_at
    text = record_text(team.current_record, team.standings_data, as_of, now)
    if not text or as_of is None:
        return None
    games = [int(part) for part in text.split("-")]
    if sum(games) == 0:
        return None
    return Record(games[0], sum(games), as_of, str(team.sport_id))


async def load_facts(
    db: Any, rows: Sequence[Mapping[str, Any]], *, now: datetime
) -> Facts:
    """What the database holds about these rows. Only ids join, never names."""
    from sqlalchemy import func, select

    from app.models.models import FuturesMarket, FuturesOutcome, Team
    from app.utils.futures_unsupported_price import market_is_proved_exclusive_field

    ids = [row.get("outcome_id") for row in rows]
    if not ids or not all(ids):
        return Facts()
    found = (
        await db.execute(
            select(
                FuturesOutcome.id.label("outcome_id"),
                FuturesOutcome.market_id,
                FuturesMarket.market_type,
                FuturesMarket.market_metadata,
                Team.sport_id,
                Team.current_record,
                Team.standings_data,
                Team.standings_updated_at,
            )
            .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
            .outerjoin(Team, Team.id == FuturesOutcome.team_id)
            .where(FuturesOutcome.id.in_([int(member) for member in ids]))
        )
    ).all()
    if len(found) != len(set(ids)):
        return Facts()
    records = {str(row.outcome_id): _record(row, now) for row in found}
    first = found[0]
    total = None
    if len({row.market_id for row in found}) == 1 and market_is_proved_exclusive_field(
        first.market_type, first.market_metadata
    ):
        chances = select(func.sum(FuturesOutcome.current_probability)).where(
            FuturesOutcome.market_id == first.market_id
        )
        total = (await db.execute(chances)).scalar()
    return Facts(
        one_winner_total=None if total is None else float(total) * 100,
        records={member: held for member, held in records.items() if held},
    )


async def write_live(
    db: Any, slugs: Collection[str], drafts: Mapping[str, str], *, now: datetime
) -> dict[str, dict[str, Any]]:
    """Every registered collection, or the named ones. One that fails costs no other."""
    from app.utils import roundup_containers as rc

    rc.ensure_optional_roundup_candidates()
    written: dict[str, dict[str, Any]] = {}
    for slug, producer in rc.ROUNDUP_PRODUCERS.items():
        if slugs and slug not in slugs:
            continue
        if producer.enabled is not None and not producer.enabled():
            continue
        try:
            made = await producer.produce(db)
            if isinstance(made, rc.RoundupRefusal):
                written[slug] = {"caption": None, "why_not": "the collection is empty"}
                continue
            # The same rows that the page checks a stored caption against.
            rows = list(made.rows)
            written[slug] = write_caption(
                made.title or producer.name,
                rows,
                await load_facts(db, rows, now=now),
                now=now,
                draft=drafts.get(slug),
            )
        except Exception as error:  # noqa: BLE001 - reported below, never swallowed
            written[slug] = {"caption": None, "error": type(error).__name__}
            await db.rollback()  # or the next collection inherits the failure
    return written


def write_saved(
    saved: Mapping[str, Any], drafts: Mapping[str, str], *, now: datetime
) -> dict[str, dict[str, Any]]:
    """The same for collections saved in a file, with the facts beside them."""
    written = {}
    for item in saved["collections"]:
        records = {
            member: Record(
                held["won"],
                held["played"],
                datetime.fromisoformat(held["as_of"]),
                held["league"],
            )
            for member, held in (item.get("records") or {}).items()
        }
        written[item["slug"]] = write_caption(
            item["title"],
            item["rows"],
            Facts(item.get("one_winner_total"), records),
            now=now,
            draft=drafts.get(item["slug"]) or item.get("draft"),
        )
    return written


async def _live(slugs: Collection[str], drafts: Mapping[str, str], now: datetime):
    from app.services.awards_occasion_source import read_only_session

    async with read_only_session() as db:
        return await write_live(db, slugs, drafts, now=now)


def write_machinery_caption(item: dict, *, now: datetime) -> dict:
    """For write_comparison_captions --machinery only. No request-time writing."""
    from app.utils.collection_explanation_cache import explanation_repeats_card_numbers
    from app.utils.machinery_explanation import VERIFIED_COPY, feed_binding

    try:
        proof = feed_binding(item["feed_item"], now)
        if proof and proof["slug"] == item["slug"]:
            text = VERIFIED_COPY[proof["shape"]]
            if not explanation_repeats_card_numbers(text):
                return {
                    "caption": {
                        "kind": "comparison",
                        "machinery": proof,
                        "commentary": text,
                    },
                    "why_not": None,
                }
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        # Withhold malformed snapshots below so one bad item cannot stop the batch.
        pass
    return {
        "caption": None,
        "why_not": "missing, stale or incompatible machinery readings",
    }


def publish_written_cache(
    written: Mapping[str, Mapping[str, Any]],
    *,
    redis_client: Any = None,
) -> int:
    """Write every verified non-null comparison caption into the bounded Redis cache."""
    from app.utils.collection_explanation_cache import (
        store_collection_explanation_sync,
    )

    cached = 0
    for slug, item in written.items():
        caption = item.get("caption")
        if isinstance(caption, Mapping) and store_collection_explanation_sync(
            slug, caption, redis_client=redis_client
        ):
            cached += 1
    return cached


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--source-file", type=Path)
    inputs.add_argument("--live", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--discover-fields", action="store_true")
    mode.add_argument(
        "--machinery", action="store_true",
        help="Saved slug and complete feed_item for each spotlight.",
    )

    parser.add_argument("--slug", action="append", default=[])
    parser.add_argument("--drafts", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--publish-cache",
        action="store_true",
        help="Write verified captions to the bounded Redis explanation cache.",
    )
    args = parser.parse_args(argv)
    if args.machinery and (args.live or args.drafts):
        parser.error("--machinery requires --source-file without drafts")
    if args.discover_fields and (args.live or args.drafts):
        parser.error("--discover-fields requires --source-file without drafts")

    now = datetime.now(UTC)
    drafts = json.loads(args.drafts.read_text(encoding="utf-8")) if args.drafts else {}
    if args.live:
        written = asyncio.run(_live(args.slug, drafts, now))
    else:
        saved = json.loads(args.source_file.read_text(encoding="utf-8"))
        # A saved file is judged at the time it was saved.
        now = datetime.fromisoformat(saved["saved_at"])
        if args.machinery:
            written = {
                item["slug"]: write_machinery_caption(item, now=now)
                for item in saved["collections"]
            }
        elif args.discover_fields:
            from scripts.discover_field_caption import write_field_caption

            written = {
                item["slug"]: write_field_caption(item, now=now)
                for item in saved["collections"]
            }
        else:
            written = write_saved(saved, drafts, now=now)
    cached = publish_written_cache(written) if args.publish_cache else 0
    report = {
        "written_at": now.isoformat(),
        "model_cost_usd": 0,
        "with_caption": sum(bool(item.get("caption")) for item in written.values()),
        "failed": sorted(slug for slug, item in written.items() if "error" in item),
        "collections": written,
    }
    if args.publish_cache:
        report["cached"] = cached
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text if not args.out else f"{report['with_caption']} of {len(written)}")


if __name__ == "__main__":
    main()
