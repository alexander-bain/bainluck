"""Read a private snapshot. Write a blinded inbox proposal and separate attribution.

From backend run python -m scripts.exceptional_inbox_852 SNAPSHOT PRIVATE_DIRECTORY
Use --inventory to inspect supply without assigning any new inbox slots.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any

from app.utils.exceptional_finders import Candidate, SOURCES, competing, allocate
from app.utils.fun_label_batch import fun_reserved, FUN_SINGLES


def history(records: list[dict]) -> dict[str, tuple[int, int]]:
    counts = Counter()
    greats = Counter()
    seen = set()
    for row in records:
        key = row["key"]
        source = row["source"]
        if (
            not key
            or not key.startswith("fun:")
            or key in seen
            or fun_reserved(FUN_SINGLES, key)
            or source not in SOURCES
            or row["answer"] not in {"great", "keep", "dull", "fix", "drop"}
        ):
            raise ValueError("Invalid practice attribution")
        seen.add(key)
        counts[source] += 1
        greats[source] += int(row["answer"] == "great")
    return {n: (greats[n], counts[n]) for n in SOURCES}


def inventory(doc: dict[str, Any], *, assign: bool):
    """Actual observation times are required before inbox selection."""
    now = datetime.fromisoformat(doc["as_of"])
    if now.utcoffset() is None:
        raise ValueError("Missing time zone")
    candidates = []
    sources = {}
    missing = 0
    for raw in doc["markets"]:
        record = raw.copy()
        key = record["key"]
        parts = key.split(":", 2)
        if (
            len(parts) != 3
            or parts[0] != "fun"
            or not all(parts)
            or key in sources
            or len(key) > 120
        ):
            raise ValueError("Invalid identity")
        i = record.pop("market_id")
        if type(i) is not int or i <= 0:
            raise ValueError("Invalid internal id")
        sources[key] = [parts[1], parts[2], i]
        if not record["observed"]:
            missing += 1
            continue
        for field in ("observed", "deadline"):
            record[field] = datetime.fromisoformat(record[field])
        if any(
            type(record.get(k, False)) is not bool
            for k in ("proposition", "familiar", "person")
        ):
            raise ValueError("Unverified classification")
        candidates.append(Candidate(**record))
    if len(set(x[2] for x in sources.values())) != len(sources):
        raise ValueError("Conflicting internal IDs")
    previous = set(doc["previous"]) | {r["key"] for r in doc["history"]}
    rates = history(doc["history"])
    queues, formats = competing(
        candidates, now, doc["daily"], doc["code"], previous=previous
    )
    ranks = doc.get("selected_order", [])
    if len(ranks) != len(set(ranks)) or not set(ranks).issubset(sources):
        raise ValueError("Invalid ordering")
    if ranks:
        priority = {k: j for j, k in enumerate(ranks)}
        for name, queue in queues.items():
            if name != "random":
                queue.sort(key=lambda k: priority.get(k, len(priority)))
    report = dict(
        as_of=doc["as_of"],
        candidates=len(sources),
        unknown_observation=missing,
        proposals={k: len(v) for k, v in queues.items()},
        formats=dict(Counter(x.kind for x in formats)),
    )
    # Separate the market-only file from the evidence and the learned order.
    audit = dict(
        inventory=report,
        queues=queues,
        formats=[asdict(x) for x in formats],
        history=rates,
    )
    if not assign:
        return audit, []
    draw = allocate(queues, rates, doc["slots"], now.date().isoformat())
    audit["attribution"] = dict(draw)
    return audit, [sources[key] for key, _ in draw]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--inventory", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    root = Path(__file__).resolve().parents[2]
    if any(p.resolve().is_relative_to(root) for p in (args.source, args.output)):
        raise ValueError("Use private files outside this checkout")
    audit, ids = inventory(
        json.loads(args.source.read_bytes()), assign=not args.inventory
    )
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for filename, data in (("private.json", audit), ("ids.json", ids)):
        if data:
            with (args.output / filename).open("x") as stream:
                json.dump(data, stream, sort_keys=True, allow_nan=False)
    print(json.dumps(audit["inventory"], sort_keys=True))


if __name__ == "__main__":
    main()
