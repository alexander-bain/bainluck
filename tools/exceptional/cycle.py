"""One offline owner-inbox cycle. Only ids.json and pairs.json are handoffs.

Run with the backend on PYTHONPATH. No calls to a model or a database.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import os
import re
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

import nightly as n
import owner_rank as r
from app.utils.exceptional_finders import SOURCES, allocate, digest
from app.utils import fun_choices
from app.utils.fun_choices import practice_key
from app.utils.fun_label_batch import FUN_SINGLES, FUN_ROUND_TWO, FUN_SECOND_LOOK
from scripts.exceptional_inbox_852 import inventory
from scripts.stage_fun_comparisons_852 import validate

PT = ZoneInfo("America/Los_Angeles")


def fingerprint(obj: Any) -> str:
    return r.fingerprint(n.canonical(obj))


def catalog(doc: dict, now: datetime, prior: dict) -> tuple[dict, dict]:
    """Join a proposal to an independent, timed snapshot of actually open records."""
    active = {}
    for record in doc["open_records"]:
        k = record["key"]
        n.require(k not in active, "Ambiguous catalog key")
        active[k] = record
    tomorrow = now.astimezone(PT).date() + timedelta(days=1)
    opens = datetime.combine(tomorrow, datetime.min.time(), tzinfo=PT)
    # Count calendar days in Pacific time. A clock change can put the
    # following midnight 23 or 25 hours after the start of grading.
    closes = (opens + timedelta(days=1)).astimezone(timezone.utc)
    packet = doc["snapshot"]
    observed = n.instant(packet["as_of"])
    n.require(observed <= now and opens - observed <= timedelta(days=2), "Stale input")
    previous = set(packet["previous"]) | set(prior)
    verified = {}
    used_ids = set()
    for row in packet["markets"]:
        k = row["key"]
        # A malformed or overlong key is never a reserved card.
        n.require(
            len(k) <= 120 and re.fullmatch(r"fun:[a-z0-9_-]{1,50}:[a-zA-Z0-9_.:-]+", k),
            "Invalid nomination",
        )
        current = active.get(k)
        if not current or k in previous or current["status"] != "open":
            continue
        if (
            type(current["market_id"]) is not int
            or current["market_id"] != row["market_id"]
            or not isinstance(current["title"], str)
            or not isinstance(row["title"], str)
            or current["title"].strip() != row["title"].strip()
        ):
            continue
        if (
            not row["observed"]
            or not current["observed"]
            or not row.get("deadline")
            or not current.get("resolution_date")
        ):
            continue
        source = n.instant(row["observed"])
        check = n.instant(current["observed"])
        if not (
            source <= observed
            and source <= check <= now
            and opens - source <= timedelta(days=2)
            and n.instant(row["deadline"]) >= closes
            and n.instant(current["resolution_date"]) >= closes
        ):
            continue
        n.require(
            k not in verified and row["market_id"] not in used_ids, "Ambiguous ID"
        )
        verified[k] = row
        used_ids.add(row["market_id"])
    audit, _ = inventory(
        {**packet, "markets": list(verified.values()), "selected_order": []},
        assign=False,
    )
    return verified, audit


def comparison_supply(doc: dict, training: dict, pairs: dict, allowed: set) -> dict:
    """Count what the real web dealer can build, not the number of nominations."""
    topics = doc.get("topics", {})
    choices = []
    for item in doc["answers"]:
        k = item["item_key"]
        if k in allowed:
            topic = (topics.get(k) or "").strip().casefold()
            if topic in {"other", "unknown", "misc", "miscellaneous"}:
                topic = ""
            choices.append(
                fun_choices.Market(k, training[k].title.strip(), topic, item["answer"])
            )
    seen, groups = set(), set()
    for prior in doc["comparisons"]["rows"]:
        keys = sorted(set(prior["left_keys"] + prior["right_keys"]))
        if len(keys) == 2:
            seen.add((prior["kind"], *keys))
        elif len(keys) > 2:
            groups.add(tuple(keys))
    deck = fun_choices.deck(
        pairs["day"], choices, seen, [tuple(p) for p in pairs["pairs"]], groups
    )
    swaps = sum(x.repeat_of is not None for x in deck)
    n.require(
        len(deck) == fun_choices.COUNT and swaps == fun_choices.REPEATS,
        "Not enough comparisons",
    )
    return dict(cards=len(deck), reversals=swaps)


def random_shortfall(counts: Counter[str]) -> int:
    """How many more practice slots are needed for a tenth to be exploratory?"""
    target = (sum(counts.values()) + 9) // 10
    return max(0, target - counts["random"] - counts["exploration"])


def include_leaders(
    draw: list[tuple[str, str]],
    leaders: set[str],
    day: str,
    *,
    random_queue: Sequence[str] = (),
) -> list[tuple[str, str]]:
    """Cover both rankings without asking for additional grades.

    Choose replacements by a separate hash from the final display order.
    Preserve all random and reserved picks, plus each finder's last slot.
    Select from all eligible slots, including leaders. If a selected slot
    was a leader it must come back, but without credit to its finder.
    """
    left = Counter(source for key, source in draw if practice_key(key))
    # The full draw has a random floor. Reserved picks can leave the smaller
    # practice portion short. Use only previously unselected practice markets
    # in the original random order, before choosing any slot to replace.
    assigned = dict(draw).keys()
    short = random_shortfall(left)
    extra = set()
    for key in random_queue:
        if len(extra) >= short:
            break
        if key not in assigned and key not in leaders and practice_key(key):
            extra.add(key)
    if len(extra) < short:
        extra.clear()
    missing = (leaders - assigned) | extra
    if not missing:
        return draw
    remove = set()
    for key, source in sorted(draw, key=lambda pair: digest(day, "replace", pair[0])):
        if source != "random" and left[source] > 1 and practice_key(key):
            left[source] -= 1
            remove.add(key)
            if key in leaders:
                missing.add(key)
            if len(remove) == len(missing):
                break
    if len(remove) != len(missing) and extra:
        # The extra practice slots are optional. Never sacrifice either
        # ranking or a finder's last practice example to make room.
        return include_leaders(draw, leaders, day)
    n.require(len(remove) == len(missing), "Cannot cover both top 20 lists")
    result = [(k, s) for k, s in draw if k not in remove]
    result.extend(
        (k, "exploration" if k in extra else "evaluation") for k in sorted(missing)
    )
    return sorted(result, key=lambda pair: digest(day, "blind", pair[0]))


def prepare(
    doc: dict, now: datetime, incumbent: dict, consumed: tuple | set = ()
) -> tuple[dict, list, dict]:
    """Freeze before collecting votes. Keep the random draw independent of scores."""
    n.require(
        now.utcoffset() is not None and incumbent and doc["owner"] and doc["batch_id"]
    )
    day = (now.astimezone(PT).date() + timedelta(days=1)).isoformat()
    training = n.markets(doc["training"])
    answers = doc["answers"]
    n.require(
        all(
            row["grader"] == doc["owner"] and row["set"] != doc["batch_id"]
            for row in answers
        ),
        "Mixed owner or training set",
    )
    records, audit = catalog(doc, now, training)
    queues = audit["queues"]
    pool = set().union(*queues.values())
    n.require(0 < len(pool) <= 5000, "Check the nightly pool")
    candidates = {}
    for key in sorted(pool):
        if not practice_key(key):
            continue
        raw = records[key]
        entry = doc["features"][key]
        n.require(
            entry["title_hash"] == r.fingerprint(raw["title"]),
            "Changed characteristics input",
        )
        candidates[key] = r.Market(
            key,
            raw["title"],
            raw["subject"],
            entry["traits"],
            tuple(entry.get("outcomes", [])),
            raw["chance"],
            raw.get("rules", ""),
            entry.get("event", ""),
        )
    # The existing model orders the queues. Keep the blind portion at its
    # original positions and leave every random slot untouched.
    current = n.restore(incumbent, candidates)
    history_tokens = {token for m in training.values() for token in m.identities()}
    history_tokens.update(current.seen)
    exclusions = set(consumed)
    rejected = set()
    for k, item in candidates.items():
        tokens = item.identities()
        if tokens & history_tokens or any(
            r.fingerprint(t) in exclusions for t in tokens
        ):
            rejected.add(k)
        else:
            exclusions.update(r.fingerprint(t) for t in tokens)
    for k in rejected:
        del candidates[k]
    incumbent_order = current.order(candidates.values())
    positions = {k: i for i, k in enumerate(incumbent_order)}
    for source, items in queues.items():
        remaining = [k for k in items if k not in rejected]
        if source != "random":
            ordered = iter(
                sorted((k for k in remaining if k in positions), key=positions.get)
            )
            remaining = [next(ordered) if k in positions else k for k in remaining]
        queues[source] = remaining
    draw = allocate(queues, audit["history"], doc["snapshot"]["slots"], day)
    packet = dict(
        day=day,
        training=doc["training"],
        answers=answers,
        comparisons=doc["comparisons"],
        variant=incumbent["variant"],
        candidates=[asdict(m) for m in candidates.values()],
    )
    # Pair staging reads only the three original sets, not newer experiments.
    allowed = {
        a["item_key"]
        for a in answers
        if a["set"] in (FUN_SINGLES, FUN_ROUND_TWO, FUN_SECOND_LOOK)
    }
    trial, pairs = n.plan(packet, incumbent, now, consumed, pair_keys=allowed)
    # Fit once on prior grades. Freeze both full orders before narrowing
    # the evaluation to exactly the practice items the owner will see.
    proposed = trial["new"]
    n.require(trial["old"] == incumbent_order)
    draw = include_leaders(
        draw,
        set(proposed[:20] + incumbent_order[:20]),
        day,
        random_queue=queues["random"],
    )
    active = {k: src for k, src in draw if k in candidates}
    n.require(
        len(active) >= r.MIN_EVALUATION, "Insufficient eligible practice coverage"
    )
    # Only confirmed IDs leave this step. The private attribution has no hidden rows.
    ids = [[*k.split(":", 2)[1:], records[k]["market_id"]] for k, _ in draw]
    for order in ("old", "new"):
        trial[order] = [k for k in trial[order] if k in active]
    trial["subjects"] = {k: candidates[k].subject for k in active}
    trial["used"] = sorted(
        {r.fingerprint(token) for k in active for token in candidates[k].identities()}
    )
    validate(pairs, now)
    frozen = dict(
        trial=trial,
        baseline=not consumed,
        owner=r.fingerprint(doc["owner"]),
        batch_id=doc["batch_id"],
        attribution=active,
        staged=fingerprint(pairs),
        comparison_supply=comparison_supply(doc, training, pairs, allowed),
        inventory=fingerprint(ids),
        all_sources=dict(Counter(s for _, s in draw)),
        practice_random_shortfall=random_shortfall(Counter(active.values())),
        old_catalog=incumbent_order,
        new_catalog=proposed,
        inputs=fingerprint(doc),
        training_next=[asdict(candidates[k]) for k in active],
    )
    return frozen, ids, pairs


def decision(frozen: dict, rows: list, expected: str) -> tuple[dict, dict]:
    trial = frozen["trial"]
    # The dated inbox trims outer whitespace before it saves each served card.
    # A stable market ID alone does not prove the grader saw this wording.
    markets = n.markets(frozen["training_next"])
    n.require(markets.keys() == frozen["attribution"].keys(), "Missing frozen title")
    for row in rows:
        item = markets.get(row["item_key"])
        n.require(
            item is not None
            and item.title.strip()
            and row.get("saved_title_sha256") == r.fingerprint(item.title.strip()),
            "Missing or changed saved title",
        )
    for order in ("old", "new"):
        n.require(
            trial[order][:20] == frozen[order + "_catalog"][:20],
            "Missing catalog top 20",
        )
    n.require(
        all(
            n.instant(row["time"]).astimezone(PT).date().isoformat() == trial["day"]
            for row in rows
        ),
        "Answer outside the intended Pacific day",
    )
    result, selected = n.decide(trial, rows, expected)
    # The first complete blind review establishes the reference before any
    # challenger can be credited. Keep the original model for the next test.
    if frozen["baseline"]:
        result["promote"] = False
        selected = frozen["trial"]["incumbent"]
    result["baseline"] = frozen["baseline"]
    return result, selected


def score(
    frozen: dict, export: dict, pin: str, now: datetime
) -> tuple[dict, dict, list]:
    """Require the exact precommitted practice population from one owner."""
    n.require(fingerprint(frozen) == pin, "Changed trial")
    rows = export["rows"]
    n.require(export["count"] == len(rows) and export["batch_id"] == frozen["batch_id"])
    for row in rows:
        n.require(
            row["set"] == frozen["batch_id"]
            and r.fingerprint(row["grader"]) == frozen["owner"]
            and row["item_key"] in frozen["attribution"]
            and n.instant(row["time"]) <= now,
            "Unexpected answer",
        )
    trial = frozen["trial"]
    result, selected = decision(frozen, rows, fingerprint(trial))
    totals = {s: dict(judgments=0, great=0, great_or_keep=0) for s in SOURCES}
    for source in ("evaluation", "exploration"):
        if source in frozen["all_sources"]:
            totals[source] = dict(judgments=0, great=0, great_or_keep=0)
    feedback = []
    for row in rows:
        key, answer = row["item_key"], row["answer"]
        source = frozen["attribution"][key]
        counts = totals[source]
        counts["judgments"] += 1
        counts["great"] += int(answer == "great")
        counts["great_or_keep"] += int(answer in ("great", "keep"))
        feedback.append(
            dict(
                key=key,
                source=source,
                answer=answer,
                time=row["time"],
                saved_title_sha256=row["saved_title_sha256"],
            )
        )
    return (
        dict(
            **result,
            sources=totals,
            cycle=pin,
            feedback=fingerprint(feedback),
            selected=fingerprint(selected),
        ),
        selected,
        feedback,
    )


def previous_cycles(root: Path, doc: dict, reference: Path | None) -> tuple[dict, set]:
    """Accumulate earlier votes once. An unfinished run confers no credit."""
    used = set()
    batches = {doc["batch_id"]}
    previous = sorted(root.glob("*/cycle.json"))
    if not previous:
        n.require(reference, "First cycle needs a development reference")
        return n.read(reference), used
    n.require(not reference, "Use the last selected model")
    model = None
    for path in previous:
        folder = path.parent
        old = n.read(path)
        n.require(
            old["owner"] == r.fingerprint(doc["owner"])
            and old["batch_id"] not in batches,
            "Wrong owner or reused set",
        )
        n.require(old["baseline"] == (model is None), "Missing first review")
        batches.add(old["batch_id"])
        n.require(folder.name == old["trial"]["day"], "Changed date")
        n.require(
            model is None or model == old["trial"]["incumbent"], "Broken model history"
        )
        n.require(
            fingerprint(n.read(folder / "pairs.json")) == old["staged"],
            "Changed pair order",
        )
        ids = n.read(folder / "ids.json")
        n.require(fingerprint(ids) == old["inventory"], "Changed handoff")
        # Keep the whole draw off future lists. Only practice cards enter training.
        doc["snapshot"]["previous"].extend("fun:" + v + ":" + k for v, k, _ in ids)
        used.update(old["trial"]["used"])
        result = n.read(folder / "totals.json")
        feedback = n.read(folder / "history.json")
        model = n.read(folder / "selected.json")
        n.require(
            result["cycle"] == fingerprint(old)
            and result["feedback"] == fingerprint(feedback)
            and result["selected"] == fingerprint(model),
            "Unverified earlier cycle",
        )
        expected = old["trial"]["candidate" if result["promote"] else "incumbent"]
        n.require(model == expected, "Wrong selected model")
        rows = [
            dict(
                item_key=x["key"],
                answer=x["answer"],
                time=x["time"],
                saved_title_sha256=x.get("saved_title_sha256"),
            )
            for x in feedback
        ]
        verified, _ = decision(old, rows, result["freeze"])
        n.require(
            all(result[k] == v for k, v in verified.items()), "Invalid earlier decision"
        )
        n.require(
            all(old["attribution"].get(x["key"]) == x["source"] for x in feedback),
            "Invalid earlier source",
        )
        doc["snapshot"]["history"].extend(
            x for x in feedback if x["source"] not in ("evaluation", "exploration")
        )
        doc["training"].extend(old["training_next"])
        doc["answers"].extend(
            dict(
                item_key=x["key"],
                grader=doc["owner"],
                answer=x["answer"],
                time=x["time"],
                set=old["batch_id"],
            )
            for x in feedback
        )
    return model, used


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["prepare", "score"])
    parser.add_argument("root", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--pin")
    args = parser.parse_args()
    os.umask(0o077)
    root = args.root.resolve()
    base = Path(__file__).resolve().parents[2]
    n.require(
        not any(
            p.resolve().is_relative_to(base)
            for p in (root, args.input, args.reference)
            if p
        )
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    n.require(root.stat().st_mode & 0o077 == 0, "Private folder required")
    now = datetime.now(timezone.utc)
    if args.operation == "prepare":
        doc = n.read(args.input)
        model, used = previous_cycles(root, doc, args.reference)
        out, ids, pairs = prepare(doc, now, model, used)
        directory = root / out["trial"]["day"]
        directory.mkdir(mode=0o700)
        n.lock(directory / "ids.json", ids)
        n.lock(directory / "pairs.json", pairs)
        print(n.lock(directory / "cycle.json", out))
    else:
        n.require(
            args.pin and not (root / "totals.json").exists(),
            "Already scored or missing freeze",
        )
        frozen = n.read(root / "cycle.json")
        n.require(fingerprint(frozen) == args.pin, "Check the plan before opening")
        n.require(
            fingerprint(n.read(root / "ids.json")) == frozen["inventory"]
            and fingerprint(n.read(root / "pairs.json")) == frozen["staged"],
            "Changed handoff",
        )
        report, model, feedback = score(frozen, n.read(args.input), args.pin, now)
        n.lock(root / "selected.json", model)
        n.lock(root / "history.json", feedback)
        n.lock(root / "totals.json", report)
        print(n.canonical(report), end="")


if __name__ == "__main__":
    main()
