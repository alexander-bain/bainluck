"""Private command line. Build, freeze, test, then promote locally if justified.

Run from this directory. Input/output files stay outside the checkout. Only the
identifier list in pairs.json is suitable for the comparison queue.
"""

from __future__ import annotations
from datetime import date, datetime, timezone
import argparse
import json
from math import comb
from pathlib import Path
import os

import owner_rank as r

PROMOTION_TEST = "exclusive-greats-exact-1-in-20-v1"


def require(value, msg="Invalid packet"):
    if not value:
        raise ValueError(msg)


def canonical(data):
    return (
        json.dumps(
            data,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    )


def lock(path: Path, data):
    payload = canonical(data)
    if path.exists():
        require(
            path.read_text() == payload, "Private result already exists and differs"
        )
    else:
        with path.open("x") as f:
            f.write(payload)
        path.chmod(0o400)
    return r.fingerprint(payload)


def read(path):
    return json.loads(path.read_text())


def serialize(model):
    return dict(
        variant=model.variant,
        fields=model.fields,
        weights=model.weights,
        seen=sorted(map(r.fingerprint, model.seen)),
    )


def restore(data, catalog):
    require(data["variant"] in r.VARIANTS and data["weights"] and data["seen"])
    known = set(data["seen"])
    # Recover only those exclusion tokens that could match today's records.
    seen = frozenset(
        x for m in catalog.values() for x in m.identities() if r.fingerprint(x) in known
    )
    return r.Model(data["variant"], tuple(data["fields"]), data["weights"], seen)


def markets(rows):
    out = {}
    for row in rows:
        m = r.Market(**row)
        require(m.key not in out)
        out[m.key] = m
    return out


def instant(s):
    t = datetime.fromisoformat(s)
    require(t.utcoffset() is not None, "Missing timezone")
    return t.astimezone(timezone.utc)


def plan(packet, previous, now: datetime, consumed=(), *, pair_keys=None):
    """Make two predictions on one unlabeled inventory before loading its answers."""
    require(now.tzinfo and date.fromisoformat(packet["day"]))
    day = packet["day"]
    history = markets(packet["training"])
    comparison = packet["comparisons"]
    require(comparison["count"] == len(comparison["rows"]))
    grades = {}
    for row in packet["answers"]:
        k = row["item_key"]
        require(k not in grades and k in history and instant(row["time"]) < now)
        grades[k] = row["answer"]
    # Every displayed market is prior exposure, even if the vote contributes
    # no training loss (ties, repeats and all members of a presentation).
    for row in comparison["rows"]:
        require(instant(row["time"]) < now)
        require(
            set(row["left_keys"] + row["right_keys"]) <= history.keys(),
            "Comparison outside training",
        )
    require(set(history) == set(grades), "Incomplete training population")
    fresh = markets(packet["candidates"])
    require(fresh and not (fresh.keys() & history.keys()))
    next_model = r.fit(history, grades, comparison["rows"], variant=packet["variant"])
    old = restore(previous, fresh) if previous else None
    other = set(consumed)
    test_tokens = set()
    for m in fresh.values():
        tokens = {r.fingerprint(x) for x in m.identities()}
        require(not (tokens & (other | test_tokens)), "Reused trial identity")
        test_tokens.update(tokens)
    candidate = next_model.order(fresh.values())
    incumbent = old.order(fresh.values()) if old else None
    require(
        not previous or previous["variant"] == next_model.variant,
        "Use a separate experiment for a different input",
    )
    # Ordering alone does not confer acceptance. A first model is a private reference.
    result = dict(
        day=day,
        frozen_at=now.isoformat(),
        features=r.fingerprint(canonical(packet)),
        minimum=r.MIN_EVALUATION,
        margin=r.MARGIN,
        minimum_subjects=r.MIN_SUBJECTS,
        promotion_test=PROMOTION_TEST,
        used=sorted(test_tokens),
        old=incumbent,
        new=candidate,
        subjects={k: x.subject for k, x in fresh.items()},
        candidate=serialize(next_model),
        incumbent=previous,
    )
    active = restore(previous, history) if previous else next_model
    # Match the dealer's history by unordered market pair. Both and neither
    # also use up a pair. A comparison with a lineup is a different choice.
    answered: dict[str, set[str]] = {}
    for row in comparison["rows"]:
        if row["kind"] == "market":
            a, b = row["left_keys"][0], row["right_keys"][0]
            answered.setdefault(a, set()).add(b)
            answered.setdefault(b, set()).add(a)
    # The nearest-neighbor pass can strand two non-adjacent markets.
    # Reconsider unused keys until the next pass has no compatible pair.
    # Reserve the eligible inventory before matching. Filtering finished pairs
    # would strand valid partners on days with grades from newer sources.
    remaining = {
        k: v for k, v in history.items() if pair_keys is None or k in pair_keys
    }
    pairs = []
    while len(pairs) < 2500 and len(remaining) >= 2:
        extra = r.uncertain(
            active, remaining.values(), 2500 - len(pairs), answered=answered
        )
        if not extra:
            break
        pairs.extend(extra)
        for left, right in extra:
            del remaining[left], remaining[right]
    strength = {
        k: r.dot(active.weights, market.vector(active.variant, active.fields))
        for k, market in history.items()
    }
    pairs.sort(key=lambda pair: (abs(strength[pair[0]] - strength[pair[1]]), pair))
    choices = dict(day=day, pairs=pairs)
    return result, choices


def _evidence(old: list[str], new: list[str], grades: dict[str, str]) -> dict[str, int]:
    """One-sided exact test on the two top twenties' non-overlapping items.

    Both lists were frozen before any votes. Under exchangeability, conditional
    on the total Greats in their difference, every placement is equally likely.
    Shared items cancel. Count placements at least as favorable to the challenger.
    """
    a, b = set(old[:20]), set(new[:20])
    n = len(b - a)
    hits = sum(grades[key] == "great" for key in b - a)
    total = hits + sum(grades[key] == "great" for key in a - b)
    favorable = sum(
        comb(n, k) * comb(n, total - k) for k in range(hits, min(n, total) + 1)
    )
    return dict(exclusive_per_side=n, favorable=favorable, possible=comb(2 * n, total))


def decide(frozen, rows, expected):
    """Grade only an intact slate with new answers. Never infer unobserved labels."""
    require(r.fingerprint(canonical(frozen)) == expected, "Wrong freeze")
    require(
        (frozen["minimum"], frozen["margin"], frozen["minimum_subjects"])
        == (r.MIN_EVALUATION, r.MARGIN, r.MIN_SUBJECTS)
    )
    require(frozen["old"] is not None, "Need an independent reference")
    grades = {}
    cutoff = instant(frozen["frozen_at"])
    for row in rows:
        k = row["item_key"]
        require(instant(row["time"]) > cutoff and k not in grades and r.practice(k))
        grades[k] = row["answer"]
    require(len(grades) >= r.MIN_EVALUATION, "Not enough judgments")
    before = r.totals(frozen["old"], grades, frozen["subjects"])
    after = r.totals(frozen["new"], grades, frozen["subjects"])
    advance = r.wins(before, after)
    result = dict(before=before, after=after, freeze=expected)
    # Old pinned nights must replay with their exact original decision and shape.
    if "promotion_test" in frozen:
        require(frozen["promotion_test"] == PROMOTION_TEST, "Unknown promotion test")
        evidence = _evidence(frozen["old"], frozen["new"], grades)
        result["evidence"] = evidence
        advance = advance and 20 * evidence["favorable"] <= evidence["possible"]
    result["promote"] = advance
    return result, frozen["candidate" if advance else "incumbent"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["prepare", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--freeze")
    args = parser.parse_args()
    os.umask(0o077)
    directory = args.folder.resolve()
    root = Path(__file__).resolve().parents[2]
    require(
        not any(p.resolve().is_relative_to(root) for p in (directory, args.input)),
        "Use a separate private directory",
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(directory.stat().st_mode & 0o077 == 0, "Private folder required")
    if args.operation == "prepare":
        doc = read(args.input)
        previous = read(args.previous) if args.previous else None
        bundle = directory / date.fromisoformat(doc["day"]).isoformat()
        consumed = set()
        for old in directory.glob("*/freeze.json"):
            if old.parent != bundle:
                consumed.update(read(old)["used"])
        require(not bundle.exists(), "Already prepared this day")
        out, pairs = plan(doc, previous, datetime.now(timezone.utc), consumed)
        bundle.mkdir(mode=0o700)
        print(lock(bundle / "freeze.json", out))
        lock(bundle / "pairs.json", pairs)
        if not previous:
            lock(bundle / "reference.json", out["candidate"])
    else:
        require(
            args.freeze and not (directory / "decision.json").exists(),
            "Expected one opening",
        )
        manifest = read(directory / "freeze.json")
        require(
            r.fingerprint(canonical(manifest)) == args.freeze,
            "Check the plan before opening",
        )
        results, winner = decide(manifest, read(args.input)["rows"], args.freeze)
        lock(directory / "selected.json", winner)
        lock(directory / "decision.json", results)
        print(canonical(results), end="")


if __name__ == "__main__":
    main()
