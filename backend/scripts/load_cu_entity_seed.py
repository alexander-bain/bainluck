#!/usr/bin/env python3
"""Plan a CU entity load from a screened JSONL seed and a JSON registry snapshot.

The snapshot is an array of objects with id, kind, sport, name and aliases.
Use --hashes-only to fingerprint both inputs and pin those values for a dry run.
Hashes cover sorted JSON rows, with aliases and surfaces sorted within each row.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import gzip
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.entity_registry import (  # noqa: E402
    ENTITY_KINDS,
    KIND_PERSON,
    KIND_TEAM,
    normalize_alias,
)
from app.utils.sport_keys import (  # noqa: E402
    get_sport_prefix_for_category,
    sport_family_key,
)

Row = dict[str, Any]
AliasIndex = dict[tuple[str, str], set[int]]


@dataclass(frozen=True)
class Decision:
    result: str
    reason: str
    candidate_ids: tuple[int, ...] = ()
    linked: int = 0


def store_entity_identity(
    entity_id: int, wikidata_id: str, city_tie: Row | None
) -> None:
    """The single storage seam for the later Wikidata ID and city tie decision."""
    raise NotImplementedError("Entity identity storage awaits the schema decision")


def _sha256_rows(rows: list[Row]) -> str:
    lines = []
    for row in rows:
        stable = dict(row)
        for key in ("aliases", "surfaces"):
            if key in stable:
                stable[key] = sorted(stable[key])
        lines.append(
            json.dumps(
                stable,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
    payload = "".join(f"{line}\n" for line in sorted(lines))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def input_hashes(seed: list[Row], snapshot: list[Row]) -> dict[str, str]:
    return {
        "screened_seed": _sha256_rows(seed),
        "registry_snapshot": _sha256_rows(snapshot),
    }


def _index_snapshot(snapshot: list[Row]) -> tuple[dict[int, Row], AliasIndex]:
    by_id = {}
    aliases: AliasIndex = defaultdict(set)
    for row in snapshot:
        entity_id = row["id"]
        if type(entity_id) is not int or entity_id <= 0 or entity_id in by_id:
            raise ValueError("Registry snapshot ids must be unique positive integers")
        by_id[entity_id] = row
        for alias in [row["name"], *row["aliases"]]:
            norm = normalize_alias(alias)
            if norm:
                aliases[(row["kind"], norm)].add(entity_id)
    return by_id, aliases


def _group_seed(seed: list[Row]) -> dict[str, list[Row]]:
    groups: dict[str, list[Row]] = defaultdict(list)
    seen = set()
    for row in seed:
        market_id, item_id = row["market_id"], row["wikidata_id"]
        pair = market_id, item_id
        if type(market_id) is not int or market_id <= 0 or not item_id:
            raise ValueError("Each screened link needs a market id and Wikidata id")
        if pair in seen or row["status"] not in {"sure", "unsure"}:
            raise ValueError(
                "Screened links need unique pairs with a sure or unsure state"
            )
        seen.add(pair)
        groups[item_id].append(row)
    return groups


def _decision(
    rows: list[Row], registry: dict[int, Row], aliases: AliasIndex
) -> Decision:
    sure = [row for row in rows if row["status"] == "sure"]
    if not sure:
        return Decision("ambiguous", "no_sure_link")
    kinds = {row["kind"] for row in sure}
    if len(kinds) != 1:
        return Decision("ambiguous", "conflicting_seed_kinds")
    (kind,) = kinds
    if kind not in ENTITY_KINDS:
        return Decision("ambiguous", "kind_requires_review")

    norms = {
        normalize_alias(name)
        for row in sure
        for name in [row["label"], *row["surfaces"]]
    } - {""}
    if not norms:
        return Decision("ambiguous", "no_usable_alias")
    matches: set[int] = set()
    for norm in norms:
        matches.update(aliases.get((kind, norm), ()))

    if kind in {KIND_TEAM, KIND_PERSON}:
        hints = {get_sport_prefix_for_category(row["category"]) for row in sure} - {
            None
        }
        if len(hints) > 1:
            return Decision("ambiguous", "conflicting_sports", tuple(sorted(matches)))
        sport = next(iter(hints), None)
        by_sport = {
            entity_id: sport_family_key(registry[entity_id]["sport"])
            for entity_id in matches
        }
        if sport is None and (kind == KIND_TEAM or any(by_sport.values())):
            return Decision("ambiguous", "missing_seed_sport", tuple(sorted(matches)))
        in_sport = {
            entity_id for entity_id, family in by_sport.items() if family == sport
        }
        if sport and not in_sport and None in by_sport.values():
            return Decision(
                "ambiguous", "missing_registry_sport", tuple(sorted(matches))
            )
        matches = in_sport

    if len(matches) > 1:
        return Decision(
            "ambiguous", "multiple_registry_matches", tuple(sorted(matches))
        )
    if matches:
        return Decision("matched", "unique_registry_match", tuple(matches), len(sure))
    return Decision("new", "no_registry_match", linked=len(sure))


def plan_load(
    seed: list[Row], snapshot: list[Row], expected_hashes: dict[str, str]
) -> Row:
    hashes = input_hashes(seed, snapshot)
    for key, digest in hashes.items():
        if digest != expected_hashes.get(key):
            raise ValueError(f"{key} SHA-256 differs from the expected hash")

    registry, aliases = _index_snapshot(snapshot)
    groups = _group_seed(seed)
    decisions = {
        item_id: _decision(groups[item_id], registry, aliases)
        for item_id in sorted(groups)
    }
    claims: dict[int, list[str]] = defaultdict(list)
    for item_id, decision in decisions.items():
        if decision.result == "matched":
            claims[decision.candidate_ids[0]].append(item_id)
    for entity_id, item_ids in claims.items():
        if len(item_ids) > 1:
            for item_id in item_ids:
                decisions[item_id] = Decision(
                    "ambiguous", "registry_id_claimed_by_multiple_items", (entity_id,)
                )

    counts = Counter(decision.result for decision in decisions.values())
    return {
        "schema_version": 1,
        "mode": "dry_run",
        "input_sha256": hashes,
        "counts": {
            "matched": counts["matched"],
            "new": counts["new"],
            "ambiguous": counts["ambiguous"],
            "linked": sum(decision.linked for decision in decisions.values()),
        },
        "ambiguous": [
            {
                "wikidata_id": item_id,
                "reason": decision.reason,
                "candidate_ids": list(decision.candidate_ids),
            }
            for item_id, decision in decisions.items()
            if decision.result == "ambiguous"
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--seed-sha256")
    parser.add_argument("--snapshot-sha256")
    parser.add_argument("--hashes-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.hashes_only and not (args.seed_sha256 and args.snapshot_sha256):
        parser.error("a dry run requires both expected SHA-256 values")

    open_seed = gzip.open if args.seed.suffix == ".gz" else open
    with open_seed(args.seed, "rt", encoding="utf-8") as f:
        seed = [json.loads(line) for line in f if line.strip()]
    snapshot = json.loads(args.snapshot.read_bytes())
    if not isinstance(snapshot, list):
        parser.error("the registry snapshot must be a JSON array")
    try:
        result = (
            input_hashes(seed, snapshot)
            if args.hashes_only
            else plan_load(
                seed,
                snapshot,
                {
                    "screened_seed": args.seed_sha256,
                    "registry_snapshot": args.snapshot_sha256,
                },
            )
        )
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
