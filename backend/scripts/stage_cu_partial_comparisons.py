"""Staged comparison cards, written as a private /grade/label draft batch. Offline only.

A comparison the readers' pass refuses can be staged without the contenders whose own
quote or title failed (`build_cu_comparisons(..., stage_partial=True)`, #16673). No
reader sees a staged card. This turns a file of them into the two files a reviewer
needs:

  <batch_id>.json         the import body /grade/label's private drafts take
                          (`private_card_drafts.Batch`), one card per comparison
  <batch_id>.review.json  beside it, never imported: for every card, why the readers'
                          pass refused it and each contender that was left out, with
                          its reason, markets and options

No database, no network, no route and no import: this reads one file and writes two.
Putting the batch in front of a grader is a separate step that is not taken here.

    cd backend
    python -m scripts.stage_cu_partial_comparisons STAGED.json --out OUT_DIR

STAGED.json is what the offline replay writes with `--stage-partial --staged-out`, or a
bare list of staged cards. It prints counts only.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.utils.graded_card import rendered_percent

CARDS_VERSION = "cu-staged-cards/v1"
REVIEW_VERSION = "cu-staged-review/v1"
BATCH_PREFIX = "label-drafts-cu-staged-"
#: `private_card_drafts.Card.preview_rows` takes twelve lines.
MAX_ROWS = 12
#: The three faults staging leaves a contender out for.
REASONS = ("stale_quote", "missing_probability", "inexact_name")
#: How a card says each one. Staging's "missing_probability" is any quote the venue did
#: not send: with a probability and no bid, the contender has a price and its quote is
#: incomplete, and the card says that and not "no price".
LEFT_OUT = {
    "stale_quote": "with a quote older than twelve hours",
    "missing_probability": "with no price",
    "incomplete_quote": "with an incomplete quote",
    "inexact_name": "whose title does not print its exact name",
}
CATEGORY = "Comparison · staged for review"
DATE_LINE = "Staged · readers do not see this card"


class Skipped(ValueError):
    """This card is not exported. The message is the reason that is counted."""


def _digest(value: Any) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _said(left_out: dict) -> str:
    """Which of ``LEFT_OUT``'s wordings fits one contender that was left out."""
    if left_out["reason"] == "missing_probability":
        # Unless staging says the probability itself was not sent, the weaker claim.
        if "current_probability" not in left_out["unsent_quotes"]:
            return "incomplete_quote"
    return left_out["reason"]


def _instant(value: Any) -> datetime | None:
    """A card's time, whether the builder's own or one read back from a file."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _require(held: Any, reason: str) -> None:
    if not held:
        raise Skipped(reason)


def _cell(probability: Any) -> str:
    """One open market's chance as a card prints it. Never 0% or 100%: it is open."""
    _require(
        isinstance(probability, (int, float))
        and not isinstance(probability, bool)
        and 0 <= probability <= 1,
        "malformed",
    )
    percent = rendered_percent(probability)
    if percent == 0 and probability > 0:
        return "<1%"
    if percent == 100 and probability < 1:
        return ">99%"
    return f"{percent}%"


def _checked(card: Any, as_of: datetime) -> tuple[dict, list[dict], list[dict]]:
    """The card, its rows and who was left out, or the reason it is not exported.

    Every promise staging makes is asked again here, of the file. A card that names a
    leader, compares no more than it leaves out, or was never staged at all is not a
    staged card whatever its file says, and a readers' card must never pass for one.
    """
    _require(isinstance(card, dict), "malformed")
    review = card.get("review")
    _require(isinstance(review, dict) and review.get("state") == "staged", "not_staged")
    rows, columns, left_out = card.get("rows"), card.get("columns"), review.get("withheld")
    _require(
        isinstance(rows, list)
        and isinstance(columns, list)
        and isinstance(left_out, list)
        and all(isinstance(r, dict) for r in rows)
        and all(isinstance(w, dict) for w in left_out)
        and all(isinstance(c, str) and c.strip() for c in columns)
        and isinstance(card.get("title"), str)
        and card["title"].strip()
        and isinstance(review.get("blocked_by"), str)
        and isinstance(card.get("market_ids"), list)
        and card["market_ids"]
        and isinstance(review.get("compared_entity_ids"), list)
        and isinstance(review.get("compared_market_ids"), list)
        and all(
            isinstance(w.get(held), list)
            for w in left_out
            for held in ("unsent_quotes", "market_ids", "outcome_ids")
        ),
        "malformed",
    )
    _require(columns and all(isinstance(r.get("probabilities"), list) for r in rows), "malformed")
    _require(all(len(r["probabilities"]) == len(columns) for r in rows), "malformed")
    _require(all(isinstance(r.get("name"), str) and r["name"].strip() for r in rows), "malformed")
    _require(left_out, "nobody_left_out")
    _require(all(w.get("reason") in REASONS for w in left_out), "unknown_reason")
    # A card draws its highest rows and counts every contender it compared, and says
    # which they are: the whole comparison, of which the rows are the part with room.
    compared = review.get("compared")
    contenders = {str(eid) for eid in review["compared_entity_ids"]}
    _require(
        type(compared) is int
        and compared == len(review["compared_entity_ids"]) == len(contenders)
        and compared >= len(rows),
        "count_mismatch",
    )
    _require(
        {str(r.get("entity_id")) for r in rows} <= contenders
        and {str(m) for m in card["market_ids"]} <= {str(m) for m in review["compared_market_ids"]},
        "shown_and_not_compared",
    )
    _require(compared >= 3 and len(rows) >= 3, "too_few_compared")
    _require(compared > len(left_out), "mostly_withheld")
    highs = card.get("field_highs")
    _require(isinstance(highs, list) and all(h is None for h in highs), "names_a_leader")
    _require(not contenders & {str(w.get("entity_id")) for w in left_out}, "left_out_and_shown")
    expires = _instant(card.get("expires_at"))
    _require(expires is not None and _instant(card.get("oldest_quote")) is not None, "malformed")
    # The twelve hours are the card's own: past them, what it compares is stale too.
    _require(as_of < expires, "expired")
    return card, rows, left_out


def _draft(card: dict, rows: list[dict], left_out: list[dict]) -> tuple[dict, dict]:
    columns = [c.strip() for c in card["columns"]]
    lines = []
    for row in rows[:MAX_ROWS]:
        label = f"{row['name'].strip()}: " + " · ".join(_cell(p) for p in row["probabilities"])
        _require(len(label) <= 240, "row_too_long")
        lines.append({"label": label})
    for row in rows[MAX_ROWS:]:
        for probability in row["probabilities"]:
            _cell(probability)
    _require(len({line["label"] for line in lines}) == len(lines), "repeated_row")
    compared = card["review"]["compared"]
    sub = " · ".join(columns)
    _require(len(card["title"].strip()) <= 500 and len(sub) <= 700, "text_too_long")
    counts = Counter(_said(w) for w in left_out)
    said = ", ".join(
        f"{counts[reason]} {words}" for reason, words in LEFT_OUT.items() if counts[reason]
    )
    note = f"{compared} of {compared + len(left_out)} contenders are compared. "
    if len(lines) < compared:
        note += f"The card shows {len(lines)} of them. "
    note += f"Left out: {said}. No leader is named: one that was left out may lead."
    _require(len(note) <= 600, "text_too_long")
    # The card's name is the group it was staged from: every contender and every market
    # of it, the ones left out too. Not the rows the card has room for, not the quotes,
    # and not who is left out today or why. A contender passes another into the six rows
    # drawn; two contenders trade reasons when one quote is refreshed and another ages
    # past twelve hours; a contender is left out in place of another that nobody draws.
    # Each time the card can read the same, word for word, and each time it is the same
    # group: a review of it is asked for once. Who was compared, who was left out and
    # why are kept per contender in the record beside the batch.
    markets = sorted({str(m) for m in card["review"]["compared_market_ids"]})
    contenders = sorted({str(eid) for eid in card["review"]["compared_entity_ids"]})
    theirs = {str(m) for w in left_out for m in w["market_ids"]}
    group_markets = sorted({*markets, *theirs})
    group = sorted({*contenders, *(str(w.get("entity_id")) for w in left_out)})
    draft_id = "cu-staged:" + _digest(
        [card.get("kind"), card["title"].strip(), columns, group_markets, group]
    )
    draft = {
        "draft_id": draft_id,
        "card": {
            "source": "discover",
            "category": CATEGORY,
            "date_line": DATE_LINE,
            "prompt_text": card["title"].strip(),
            "sub_text": sub,
            "preview_rows": lines,
            "footer_note": note,
        },
    }
    entry = {
        "title": card["title"].strip(),
        "kind": card.get("kind"),
        "cu": card.get("cu"),
        "source": card.get("source"),
        "columns": columns,
        "market_ids": markets,
        "compared_entity_ids": contenders,
        "shown_market_ids": sorted(str(m) for m in card["market_ids"]),
        "blocked_by": card["review"]["blocked_by"],
        "compared": compared,
        "rows_shown": len(lines),
        "left_out": len(left_out),
        "left_out_by_reason": {reason: counts[reason] for reason in LEFT_OUT if counts[reason]},
        "withheld": [
            {
                "entity_id": w.get("entity_id"),
                "name": w.get("name"),
                "reason": w["reason"],
                "unsent_quotes": [str(q) for q in w["unsent_quotes"]],
                "market_ids": [str(m) for m in w["market_ids"]],
                "outcome_ids": [str(o) for o in w["outcome_ids"]],
            }
            for w in left_out
        ],
        "oldest_quote": _instant(card["oldest_quote"]).isoformat(),
        "expires_at": _instant(card["expires_at"]).isoformat(),
    }
    return draft, entry


def cards_document(cards: list[dict], as_of: datetime) -> dict:
    """The file the offline replay writes for this script to read."""
    return {"version": CARDS_VERSION, "as_of": as_of.isoformat(), "cards": cards}


def export(cards: Any, *, as_of: datetime, limit: int = 50) -> dict:
    """``{"batch": ..., "review": ..., "skipped": {...}}`` for a list of staged cards.

    ``batch`` is ``None`` when no card can be exported. A card that fails a check is
    counted under its reason and left out; it never takes another card down with it.
    No market is exported under two cards.
    """
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("invalid_limit")
    if not isinstance(cards, list):
        raise ValueError("invalid_cards")
    drafts, entries, skipped, used = [], {}, Counter(), set()
    for card in cards:
        if len(drafts) == limit:
            skipped["over_the_limit"] += 1
            continue
        try:
            draft, entry = _draft(*_checked(card, as_of))
            _require(not used & set(entry["market_ids"]), "repeated_market")
            _require(draft["draft_id"] not in entries, "repeated_card")
            # Asked card by card, so one the inbox would refuse is left out alone.
            _require(_the_inbox_takes([draft]), "refused_by_the_inbox")
        except Skipped as reason:
            skipped[str(reason)] += 1
            continue
        used.update(entry["market_ids"])
        drafts.append(draft)
        entries[draft["draft_id"]] = entry
    if not drafts:
        return {"batch": None, "review": None, "skipped": dict(skipped)}
    batch_id = BATCH_PREFIX + _digest(drafts)[:24]
    return {
        "batch": {"batch_id": batch_id, "drafts": drafts},
        "review": {
            "version": REVIEW_VERSION,
            "batch_id": batch_id,
            "as_of": as_of.isoformat(),
            "exported": len(drafts),
            "skipped": dict(skipped),
            "drafts": entries,
        },
        "skipped": dict(skipped),
    }


def checked_by_the_inbox(batch: dict) -> int:
    """Put the batch through the inbox's own parser, copy guards and order check.

    The parser only: nothing is saved, and no session or connection is opened.
    """
    from scripts.local_review_inbox import validate_batch

    items = asyncio.run(validate_batch(batch))
    if [item["item_key"] for item in items] != [d["draft_id"] for d in batch["drafts"]]:
        raise ValueError("invalid_preview_batch")
    return len(items)


def _the_inbox_takes(drafts: list[dict]) -> bool:
    try:
        return checked_by_the_inbox({"batch_id": BATCH_PREFIX + "check", "drafts": drafts}) > 0
    except ValueError:
        return False


def _read(path: Path) -> tuple[list, datetime | None]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data, None
    if not isinstance(data, dict) or data.get("version") != CARDS_VERSION:
        raise ValueError("invalid_cards")
    return data.get("cards"), _instant(data.get("as_of"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("cards", type=Path, help="staged cards, as the offline replay writes them")
    parser.add_argument("--out", type=Path, required=True, help="a directory for the two files")
    parser.add_argument(
        "--as-of",
        help="read the cards as of this instant (ISO 8601). Default: the file's own, else now",
    )
    parser.add_argument("--limit", type=int, default=50, help="cards in the batch, at most")
    args = parser.parse_args(argv)

    cards, written = _read(args.cards)
    as_of = _instant(args.as_of) if args.as_of else written or datetime.now(timezone.utc)
    if as_of is None:
        parser.error("--as-of is not a time")
    result = export(cards, as_of=as_of, limit=args.limit)
    summary = {"read": len(cards), "exported": 0, "skipped": result["skipped"]}
    if result["batch"] is not None:
        summary["exported"] = checked_by_the_inbox(result["batch"])
        batch_id = result["batch"]["batch_id"]
        args.out.mkdir(parents=True, exist_ok=True)
        for name, body in ((f"{batch_id}.json", "batch"), (f"{batch_id}.review.json", "review")):
            # "x": a file that is already there is never written over.
            with open(args.out / name, "x", encoding="utf-8") as out:
                json.dump(result[body], out, ensure_ascii=False, indent=2, sort_keys=True)
                out.write("\n")
        summary["batch_id"] = batch_id
        summary["left_out"] = sum(e["left_out"] for e in result["review"]["drafts"].values())
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
