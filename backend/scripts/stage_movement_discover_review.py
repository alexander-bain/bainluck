"""Discover's movement cards at past instants, as a private /grade/label draft batch. Offline.

"Biggest movers" (#9878: today, this week, this month) is held until its owner has graded real
cards, and "Long shots waking up" (#16965) is graded beside it. This runs the four real
producers on recorded prices, as they stood at each instant, and writes what a review needs:

  <batch_id>.json         the body that the private drafts' import takes
                          (``private_card_drafts.Batch``), one draft per card
  <batch_id>.review.json  beside it, never imported: for every card its instant, its markets and
                          both numbers of every row, and why any card is missing

A draft has the words and numbers that the card has. No card is left out for how it reads: one
is missing only when its producer refused it, when it has the same answers as a card already in
the batch, when the batch is full (the newest instants come first), or when the inbox's own
parser refuses it, and each of those is counted.

Both are new files that only their owner can read, in a folder outside every git checkout. It
opens no network connection, imports nothing into the inbox and changes no licence. Importing
the batch (``POST /api/admin/ranking/label/drafts/import``) is the owner's own step. The import
takes each card once and refuses a whole batch for one that it has already, so a later batch
needs ``--at`` with instants that no earlier one had.

    cd backend
    python -m scripts.stage_movement_discover_review HISTORY.json --out FOLDER \\
        --at 2026-10-07T19:00Z --at 2026-10-14T19:00Z
    python -m scripts.stage_movement_discover_review --synthetic --out FOLDER

HISTORY.json is a ``movement-history/v1`` file (see ``scripts/movement_history.py``). Without
``--at`` it takes the end of the recording and as many weeks before it as it needs to fill the
batch. It prints counts, with the instants that it looked at, and where the two files are, and no
card.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.utils import biggest_movers
from app.utils.guess_daily import PT_TZ
from app.utils.long_shot_movers import build_long_shot_movers_producer
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupRefusal,
    compose_roundup_feed_item,
)
from scripts.local_review_inbox import validate_batch
from scripts.movement_history import (
    BadHistory,
    History,
    InsideARepository,
    as_of,
    database,
    page_clock,
    parse,
    practice,
    private_place,
    read,
    write_private,
)

REVIEW_VERSION = "movement-cards-review/v1"
BATCH_PREFIX = "label-drafts-movement-"
#: ``private_card_drafts.Batch`` takes no more.
MAX_DRAFTS = 500
MONTH = timedelta(days=30)
WEEK = timedelta(days=7)


@dataclass
class Staged:
    drafts: list[dict[str, Any]] = field(default_factory=list)
    #: What stands behind each draft, by its id.
    behind: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Every card that is not in the batch, and why.
    missing: list[dict[str, str]] = field(default_factory=list)
    #: How many instants were looked at. A full batch needs no older one.
    instants: int = 0


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _said(refusal: RoundupRefusal) -> str:
    """A producer's reasons, each a word or a word with its counts: ``too_few_movers:2:3``."""
    reasons = (
        reason if isinstance(reason, tuple) else (reason,) for reason in refusal.reasons
    )
    return ", ".join(":".join(map(str, reason)) for reason in reasons) or "refused"


def _rows(roundup: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows that the site draws: the visual card's, or the plain card's when there is none."""
    return (roundup.get("machinery_card") or roundup)["rows"]


def _line(row: dict[str, Any], *, says_the_move: bool) -> dict[str, Any]:
    label = row["label"] if says_the_move else f"{row['label']} · {row['delta_label']}"
    return {"label": label, "percent": row["rendered_percent"]}


def draft(item: dict[str, Any], *, at: datetime, origin: str) -> dict[str, Any]:
    """One card of Discover's feed, word for word, as a draft for the grading page."""
    data = item["data"]
    roundup = data["roundup"]
    shown = roundup.get("machinery_card") or {**roundup, "title": data["title"]}
    # A movers row has its move on a line of its own. A long shot has it in its label.
    says_the_move = "machinery_card" not in roundup
    # A long shots card counts its rows above its footer.
    footer = (
        f"{roundup['count_line']}. {roundup['footer']}"
        if says_the_move
        else roundup["footer"]
    )
    card = {
        "source": "discover",
        "category": (
            "Practice · simulated markets" if origin == "synthetic" else shown["kicker"]
        ),
        "date_line": at.astimezone(PT_TZ).strftime(
            "As it looked %b %-d, %Y · %-I:%M %p PT"
        ),
        "prompt_text": shown["title"],
        "sub_text": shown["subtitle"],
        "preview_rows": [
            _line(row, says_the_move=says_the_move) for row in _rows(roundup)
        ],
        "footer_note": footer,
    }
    name = f"movement:{data['collection_ref']['slug']}:{at:%Y-%m-%d}:{_digest([at.isoformat(), card])[:16]}"
    return {
        "draft_id": f"practice:{name}" if origin == "synthetic" else name,
        "card": card,
    }


def batch_of(drafts: list[dict[str, Any]]) -> dict[str, Any]:
    return {"batch_id": BATCH_PREFIX + _digest(drafts)[:24], "drafts": drafts}


def _behind(
    item: dict[str, Any], members: RoundupMembers, history: History, at: datetime
) -> dict[str, Any]:
    markets = {market.id: market for market in history.markets}
    rows = []
    for row in _rows(item["data"]["roundup"]):
        market = markets[row["market_id"]]
        then = row["start_percent"] if "start_percent" in row else row["prior_percent"]
        rows.append(
            {
                "market_id": market.id,
                "source": market.source,
                "external_id": market.external_id,
                "market": market.name,
                "answer": row.get("outcome_name") or row["outcome"],
                "label": row["label"],
                "start_percent": then,
                "percent": row["rendered_percent"],
                "probability": row["probability"],
            }
        )
    return {
        "slug": item["data"]["collection_ref"]["slug"],
        "as_of": at.isoformat(),
        "rows": rows,
        # A long shot that two venues list has the mean of both, and its row names one of them.
        "markets": [
            {
                "market_id": market.id,
                "source": market.source,
                "external_id": market.external_id,
                "market": market.name,
            }
            for market in (
                markets[n]
                for n in members.revision_ids or [row["market_id"] for row in rows]
            )
        ],
    }


async def _taken(drafts: list[dict[str, Any]]) -> bool:
    """The importer's own parser, copy guards and order. Nothing is saved."""
    try:
        items = await validate_batch(batch_of(drafts))
    except ValueError:
        return False
    return [item["item_key"] for item in items] == [d["draft_id"] for d in drafts]


async def stage(
    history: History, instants: Iterable[datetime], *, limit: int = 20
) -> Staged:
    producers = (
        biggest_movers.BIGGEST_MOVERS_TODAY_PRODUCER,
        biggest_movers.BIGGEST_MOVERS_THIS_WEEK_PRODUCER,
        biggest_movers.BIGGEST_MOVERS_THIS_MONTH_PRODUCER,
        build_long_shot_movers_producer(),
    )
    out, seen = Staged(), set()
    for at in sorted(set(instants), reverse=True):
        if len(out.drafts) >= limit:
            break
        out.instants += 1
        async with database(as_of(history, at), history, at) as db:
            with page_clock(at):
                made = [
                    (producer, await producer.produce(db, now=at))
                    for producer in producers
                ]
        for producer, members in made:
            missing = {"slug": producer.slug, "as_of": at.isoformat()}
            if isinstance(members, RoundupRefusal):
                out.missing.append({**missing, "reason": _said(members)})
                continue
            item = compose_roundup_feed_item(producer, members)
            behind = _behind(item, members, history, at)
            answers = (
                producer.slug,
                *sorted((r["market_id"], r["answer"]) for r in behind["rows"]),
            )
            one = draft(item, at=at, origin=history.origin)
            if answers in seen:
                out.missing.append(
                    {**missing, "reason": "same_answers_as_an_earlier_card"}
                )
            elif len(out.drafts) >= limit:
                out.missing.append({**missing, "reason": "over_the_limit"})
            elif not await _taken([one]):
                out.missing.append({**missing, "reason": "refused_by_the_inbox"})
            else:
                seen.add(answers)
                out.drafts.append(one)
                out.behind[one["draft_id"]] = behind
    return out


def weekly(history: History) -> list[datetime]:
    """The end of the recording and each week before it, while a month of prices lies before."""
    at, instants = history.exported_at.astimezone(timezone.utc), []
    while (at - MONTH).timestamp() >= history.first_reading():
        instants.append(at)
        at -= WEEK
    return instants[::-1]


def _instant(text: str, history: History) -> datetime:
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("not_a_time") from None
    if at.tzinfo is None:
        raise ValueError("a_time_needs_its_zone")
    if at > history.exported_at:
        raise ValueError("after_the_recording")
    return at.astimezone(timezone.utc)


def _write(
    staged: Staged, history: History, digest: str, folder: Path
) -> tuple[str, str]:
    batch = batch_of(staged.drafts)
    review = {
        "version": REVIEW_VERSION,
        "batch_id": batch["batch_id"],
        "origin": history.origin,
        "recorded_until": history.exported_at.isoformat(),
        "history_sha256": digest,
        "cards": staged.behind,
        "missing": staged.missing,
    }
    written: list[Path] = []
    try:
        for name, body in (
            (f"{batch['batch_id']}.review.json", review),
            (f"{batch['batch_id']}.json", batch),
        ):
            text = json.dumps(body, ensure_ascii=False, indent=1) + "\n"
            written.append(write_private(folder / name, text.encode()))
    except BaseException:
        for path in written:  # one without the other would only stop the next run
            path.unlink()
        raise
    return str(written[1]), str(written[0])


def _run(args: argparse.Namespace) -> dict[str, Any]:
    if not 1 <= args.limit <= MAX_DRAFTS:
        raise ValueError("invalid_limit")
    # A slip is told now, and not after the work.
    private_place(args.out / "label-drafts")
    text = json.dumps(practice()) if args.synthetic else read(args.history)
    history, digest = parse(text), hashlib.sha256(text.encode()).hexdigest()
    instants = (
        [_instant(text, history) for text in args.at] if args.at else weekly(history)
    )
    staged = asyncio.run(stage(history, instants, limit=args.limit))
    batch = review = None
    if staged.drafts:
        if not asyncio.run(_taken(staged.drafts)):
            raise ValueError("refused_by_the_inbox")
        batch, review = _write(staged, history, digest, args.out)
    return {
        "batch": batch,
        "review": review,
        "origin": history.origin,
        "instants": staged.instants,
        "cards": len(staged.drafts),
        "by_kind": dict(Counter(card["slug"] for card in staged.behind.values())),
        "missing": dict(Counter(f"{m['slug']}: {m['reason']}" for m in staged.missing)),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("history", nargs="?", help="a movement-history/v1 file")
    source.add_argument(
        "--synthetic", action="store_true", help="stage the built-in practice recording"
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="a private folder outside every git checkout",
    )
    parser.add_argument(
        "--at",
        action="append",
        help="an instant with its time zone (ISO 8601), that no imported batch has had yet. "
        "Can be repeated",
    )
    parser.add_argument(
        "--limit", type=int, default=20, help="cards in the batch, at most"
    )
    args = parser.parse_args(argv)
    try:
        told = _run(args)
    except BadHistory:
        told = {"error": "invalid_history"}
    except InsideARepository:
        told = {"error": "inside_a_repository"}
    except FileExistsError:
        told = {"error": "file_exists"}
    except FileNotFoundError:
        told = {"error": "no_such_folder"}
    except OSError:
        told = {"error": "cannot_be_written"}
    except OverflowError:
        told = {"error": "not_a_time"}
    except ValueError as error:
        told = {"error": str(error)}
    print(json.dumps(told, indent=2))
    return 2 if "error" in told else 0 if told["cards"] else 1


if __name__ == "__main__":
    sys.exit(main())
