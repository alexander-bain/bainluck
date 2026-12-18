"""Private prospective test of lineup preference and explicit weak-member picks.

Use the comparison export and the offline dealer. Never update single-market
scores, deal a live card, read reserved examples or promote a model.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from math import comb
import os
from pathlib import Path
import re

from app.utils import fun_choices as choices
from app.utils.fun_presentations import family
import nightly as n
from nightly import require
import owner_rank as r

POLICY = dict(version=3, minimum=20, omission_minimum=10, shrinkage=8)
EVIDENCE = {"kind", "left_keys", "right_keys", "item_key", "repeat_of"}


def digest(value: object) -> str:
    return r.fingerprint(n.canonical(value))


def _offer(day: str, position: int, pair: choices.Choice, captured: datetime) -> dict:
    receipt = dict(day=day, position=position, captured=captured.isoformat())
    if pair.kind == "presentation":
        receipt["prompts"] = [pair.left.prompt, pair.right.prompt]
        receipt["title_sha256"] = [
            [r.fingerprint(m.title) for m in side.markets]
            for side in (pair.left, pair.right)
        ]
    return dict(
        pair.evidence(), item_key=pair.item(day, position)["item_key"], receipt=receipt
    )


def offers(
    day: str, deck: list[choices.Choice], *, captured: datetime | None = None
) -> list[dict]:
    """Capture the whole offline deck and its title receipts before grading."""
    at = captured or datetime.now(timezone.utc)
    return [_offer(day, i, pair, at) for i, pair in enumerate(deck, 1)]


def _evidence(rows: list[dict]) -> list[dict]:
    require(all(EVIDENCE <= row.keys() for row in rows), "Incomplete offer")
    return [{k: row[k] for k in EVIDENCE} for row in rows]


def _verify_offers(rows: list[dict], catalog: dict, cutoff: datetime) -> list[dict]:
    """Replay the real item key. Updating a title and its digest still cannot
    match the originally served key, which also binds the day and position.
    """
    positions = Counter()
    originals = {}
    for row in rows:
        require(set(row) == EVIDENCE | {"receipt"}, "Need original ungraded offers")
        receipt = row["receipt"]
        require(
            isinstance(receipt, dict)
            and {"day", "position", "captured"} <= receipt.keys(),
            "Missing dealer receipt",
        )
        day = receipt["day"]
        require(isinstance(day, str) and day)
        positions[day] += 1
        position = positions[day]
        require(
            type(receipt["position"]) is int
            and receipt["position"] == position <= choices.COUNT,
            "Changed dealer order",
        )
        require(isinstance(receipt["captured"], str))
        at = datetime.fromisoformat(receipt["captured"])
        require(at.utcoffset() is not None and at <= cutoff, "Late dealer receipt")
        if row["kind"] != "presentation":
            require(set(receipt) == {"day", "position", "captured"})
            continue
        prompts = receipt.get("prompts")
        require(
            isinstance(prompts, list)
            and len(prompts) == 2
            and all(isinstance(p, str) for p in prompts)
        )
        require(
            all(k in catalog for k in row["left_keys"] + row["right_keys"]),
            "Missing presentation market",
        )
        pair = choices.Choice(
            "presentation",
            choices.Side(prompts[0], tuple(catalog[k] for k in row["left_keys"])),
            choices.Side(prompts[1], tuple(catalog[k] for k in row["right_keys"])),
            row["repeat_of"],
        )
        require(
            _offer(day, position, pair, at) == row,
            "Presentation titles or dealer receipt changed",
        )
        if pair.repeat_of is not None:
            first = originals.get((day, pair.repeat_of))
            require(first and pair == first.swap(pair.repeat_of), "Changed reversal")
        else:
            originals[day, row["item_key"]] = pair
    return _evidence(rows)


def _validate(rows: list[dict], *, answered: bool) -> tuple[dict, dict]:
    """Validate each swap against an earlier original, even though it cannot train."""
    originals, notes = {}, {}
    compared = matched = 0
    seen = set()
    for row in rows:
        columns = set(row)
        if answered:
            require(columns - {"time", "answer", "comparison_omit"} == EVIDENCE)
            require("time" in row and "answer" in row)
        else:
            require(columns == EVIDENCE, "Only ungraded offers are allowed")
        key = row["item_key"]
        require(re.fullmatch(r"choice-[a-f0-9]{64}", key) and key not in seen)
        seen.add(key)
        # Use the ranker's side, anchor, omission and split validation even on
        # repeats. An unlabeled offer uses a neutral placeholder only for shape.
        check = dict(row, repeat_of=None, answer=row.get("answer", "neither"))
        _, formats = r.preferences([check])
        require(
            all(choices.practice_key(k) for k in row["left_keys"] + row["right_keys"])
        )
        if row["repeat_of"] is not None:
            first = originals.get(row["repeat_of"])
            require(
                first
                and first["kind"] == row["kind"]
                and first["left_keys"] == row["right_keys"]
                and first["right_keys"] == row["left_keys"],
                "Invalid reversal",
            )
            if answered:
                require(n.instant(first["time"]) <= n.instant(row["time"]))
                compared += 1
                matched += first["answer"] == choices.SWAP[row["answer"]]
            continue
        originals[key] = row
        if formats:
            notes[key] = formats[0]
    return notes, dict(compared=compared, matched=matched)


def _rows(export: dict) -> list[dict]:
    rows = export["rows"]
    require(type(export["count"]) is int and export["count"] == len(rows))
    times = [n.instant(row["time"]) for row in rows]
    require(times == sorted(times), "Changed answer order")
    return rows


def _features(note: dict, catalog: dict) -> tuple[tuple, dict, list]:
    members = note["members"]
    size = len(members)
    items = [catalog[k] for k in members]
    tags = {family(item) for item in items}
    if size == 2:
        relation = tuple(sorted(m.topic for m in items))
    else:
        relation = next(iter(tags)) if len(tags) == 1 else ""
    # The broad format, size and action each shrink towards their parent.
    levels = (("all",), ("pair" if size == 2 else "lineup",), (size,), (size, relation))
    lengths = {m.key: len(r.normalized(m.title).split()) for m in items}
    total = sum(lengths.values())
    roles = {
        k: (size, k == note["anchor"], size * length > total)
        for k, length in lengths.items()
    }
    return levels, roles, members


def _identities(row: dict) -> set[str]:
    market = r.Market(
        row["key"], row["title"], row["subject"], {}, family=row.get("family", "")
    )
    subject = r._subject_key(market.subject)
    require(
        subject and isinstance(market.family, str), "Missing subject or invalid event"
    )
    return market.identities() | {
        "subject:" + subject,
        "visible:" + r._visible_text(market.title),
    }


def prepare(doc: dict, now: datetime, *, enrolled: datetime | None = None) -> dict:
    require(
        now.utcoffset() is not None
        and set(doc) == {"comparisons", "history_offers", "offers", "markets"},
        "Missing dealer history or unknown input",
    )
    previous = _rows(doc["comparisons"])
    require(all(n.instant(row["time"]) < now for row in previous))
    # The export includes days before the trial existed. Bind that prefix
    # too, but never turn a missing receipt into a training observation.
    prior, captured = [], previous
    if enrolled is not None:
        require(enrolled.utcoffset() is not None and enrolled <= now)
        _validate(previous, answered=True)
        prior = [row for row in previous if n.instant(row["time"]) < enrolled]
        captured = previous[len(prior) :]
    history, checks = _validate(captured, answered=True)
    require(len(captured) == len(doc["history_offers"]), "Incomplete dealer history")
    test, _ = _validate(_evidence(doc["offers"]), answered=False)
    require(
        doc["offers"]
        and not (
            {row["item_key"] for row in previous}
            & {row["item_key"] for row in doc["offers"]}
        )
    )
    catalog, identities = {}, {}
    for row in doc["markets"]:
        require(set(row) - {"family"} == {"key", "title", "subject", "topic"})
        k = row["key"]
        require(k not in catalog and choices.practice_key(k))
        identities[k] = _identities(row)
        catalog[k] = choices.Market(
            k, row["title"], row["topic"].strip().casefold(), ""
        )
    require(
        {k for note in [*history.values(), *test.values()] for k in note["members"]}
        == catalog.keys()
    )
    # The earlier deck must have been captured before the first answer of
    # each day. Require actual receipts even for reversed presentations.
    earlier = _verify_offers(doc["history_offers"], catalog, now)
    require(earlier == _evidence(captured), "Dealer history does not match answers")
    first_vote = {}
    for offer, vote in zip(doc["history_offers"], captured, strict=True):
        receipt = offer["receipt"]
        at = first_vote.setdefault(receipt["day"], n.instant(vote["time"]))
        require(n.instant(receipt["captured"]) < at, "Missing pre-answer receipt")
    future = _verify_offers(doc["offers"], catalog, now)
    if enrolled is not None:
        require(
            all(
                n.instant(row["receipt"]["captured"]) >= enrolled
                for row in doc["history_offers"] + doc["offers"]
            ),
            "Receipt predates study",
        )
    # An offer that used the same presentation member before enrollment
    # still disqualifies that exact ID. No earlier title is assumed.
    used = {
        "key:" + key
        for row in prior
        if row["kind"] == "presentation"
        for key in row["left_keys"] + row["right_keys"]
    }
    counts, wins, attempts, omitted = Counter(), Counter(), Counter(), Counter()
    for note in history.values():
        levels, roles, members = _features(note, catalog)
        for k in members:
            used.update(identities[k])
        counts.update(levels)
        if note["preference"] == "group":
            wins.update(levels)
        if note["omitted"] is not None:
            attempts.update(roles.values())
            omitted[roles[note["omitted"]]] += 1
    predictions = {}
    for key in sorted(test, key=r.fingerprint):
        levels, roles, members = _features(test[key], catalog)
        tokens = set().union(*(identities[k] for k in members))
        if used & tokens or len(tokens) != sum(len(identities[k]) for k in members):
            continue
        used.update(tokens)
        p = 0.5
        strength = POLICY["shrinkage"]
        for level in levels:
            p = (wins[level] + strength * p) / (counts[level] + strength)
        pick = None
        if len(members) >= 3 and omitted.total() >= POLICY["omission_minimum"]:
            risk = {
                k: (omitted[role] + strength / len(members))
                / (attempts[role] + strength)
                for k, role in roles.items()
            }
            highest = [k for k, value in risk.items() if value == max(risk.values())]
            if len(highest) == 1:
                pick = highest[0]
        predictions[key] = dict(group=p, omit=pick)
    return dict(
        policy=POLICY.copy(),
        frozen_at=now.isoformat(),
        input_hash=digest(doc),
        enrolled=enrolled.isoformat() if enrolled else None,
        history_hash=digest(previous),
        evidence_hash=digest(future),
        training=dict(
            presentations=len(history),
            omissions=omitted.total(),
            repeats=checks,
            earlier_answers_excluded=len(prior),
        ),
        excluded=len(test) - len(predictions),
        predictions=predictions,
    )


def _omissions(rows: list[tuple[int, bool]], training: int) -> dict:
    """Exact random-member tail, conditional on explicit omissions and group sizes."""
    observed = sum(hit for _, hit in rows)
    result = dict(
        scored=len(rows),
        hits=observed,
        random_expected=sum(1 / size for size, _ in rows),
    )
    if min(training, len(rows)) < POLICY["omission_minimum"]:
        return dict(result, status="not enough votes")
    ways = [1]
    for size, _ in rows:
        # Each previous outcome can miss in size - 1 ways or hit in one.
        ways = [(size - 1) * a + b for a, b in zip([*ways, 0], [0, *ways], strict=True)]
    return dict(result, status="measured", random_tail=sum(ways[observed:]) / sum(ways))


def score(frozen: dict, export: dict, pin: str, now: datetime) -> dict:
    require(digest(frozen) == pin and frozen["policy"] == POLICY, "Wrong freeze")
    cutoff = n.instant(frozen["frozen_at"])
    previous, later = [], []
    for row in _rows(export):
        at = n.instant(row["time"])
        require(at != cutoff and at <= now)
        (previous if at < cutoff else later).append(row)
    require(digest(previous) == frozen["history_hash"], "Changed history")
    notes, checks = _validate(later, answered=True)
    # Each official item key commits to the replayed presentation titles.
    require(
        digest(_evidence(later)) == frozen["evidence_hash"],
        "Need the exact frozen order, sides, members and served titles",
    )
    predicted = frozen["predictions"]
    ranking = sorted(
        predicted, key=lambda k: (-predicted[k]["group"], r.fingerprint(k))
    )
    shuffle = sorted(predicted, key=r.fingerprint)
    take = len(ranking) // 2

    def totals(keys: list[str]) -> dict:
        votes = Counter(notes[k]["preference"] for k in keys)
        return dict(
            count=len(keys),
            group=votes["group"],
            single=votes["single"],
            both=votes["both"],
            neither=votes["neither"],
        )

    all_votes = totals(ranking)
    trial = dict(status="not enough votes", all=all_votes)
    if min(len(ranking), frozen["training"]["presentations"]) >= POLICY["minimum"]:
        if len({v["group"] for v in predicted.values()}) == 1:
            trial.update(status="no separation")
        else:
            best = totals(ranking[:take])
            hits, rest = all_votes["group"], len(ranking) - all_votes["group"]
            tail = sum(
                comb(hits, i) * comb(rest, take - i)
                for i in range(best["group"], take + 1)
            )
            trial.update(
                status="measured",
                ranked=best,
                shuffled=totals(shuffle[:take]),
                random_expected=take * hits / len(ranking),
                random_tail=tail / comb(len(ranking), take),
            )
    omissions = []
    explicit = 0
    for k, prediction in predicted.items():
        if notes[k]["omitted"] is not None:
            explicit += 1
            if prediction["omit"] is not None:
                omissions.append(
                    (
                        len(notes[k]["members"]),
                        notes[k]["omitted"] == prediction["omit"],
                    )
                )
    return dict(
        training=frozen["training"],
        excluded=frozen["excluded"],
        repeats=checks,
        preference=trial,
        omissions=dict(
            explicit=explicit, **_omissions(omissions, frozen["training"]["omissions"])
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["begin", "prepare", "score"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("--pin")
    args = parser.parse_args()
    os.umask(0o077)
    base = Path(__file__).resolve().parents[2]
    directory = args.directory.resolve()
    require(not directory.is_relative_to(base), "Keep trial files private")
    registration = directory / "start.json"
    now = datetime.now(timezone.utc)
    if args.operation == "begin":
        require(args.input is None and args.pin is None)
        directory.mkdir(mode=0o700, parents=True)
        print(n.lock(registration, dict(start=now.isoformat(), policy=POLICY)))
        return
    require(args.input and not args.input.resolve().is_relative_to(base))
    require(not directory.stat().st_mode & 0o077, "Expected a private directory")
    plan, output = directory / "plan.json", directory / "totals.json"
    if args.operation == "prepare":
        start = n.read(registration)
        require(
            args.pin == digest(start)
            and start["policy"] == POLICY
            and not plan.exists(),
            "Wrong start",
        )
        prepared = prepare(n.read(args.input), now, enrolled=n.instant(start["start"]))
        print(n.lock(plan, prepared))
    else:
        require(not output.exists())
        frozen = n.read(plan)
        require(
            args.pin == digest(frozen) and frozen["policy"] == POLICY, "Wrong freeze"
        )
        report = score(frozen, n.read(args.input), args.pin, datetime.now(timezone.utc))
        n.lock(output, report)
        print(n.canonical(report), end="")


if __name__ == "__main__":
    main()
