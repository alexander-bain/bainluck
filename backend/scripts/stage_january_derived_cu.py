"""Rehearse the January 2027 practice set and report counts only (#16813).

Run from backend with python scripts/stage_january_derived_cu.py. An optional
--output writes a new, answer-free private file after all offline checks pass.
There is no remote input, inbox upload, bank update or publication path.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils import derived_cu_review as review
from scripts import stage_derived_cu_candidates as staging
from scripts.derived_cu_fixtures import synthetic_markets
from scripts.derived_cu_parity import verify_reopen
from scripts.january_cu_fixtures import (
    DUEL_QUOTES,
    DUELS,
    GROUP_QUOTES,
    GROUPS,
    Contest,
)
from scripts.january_cu_quality import STAMP, quality_report


def _market(mid: int, contest: Contest, quotes: tuple, entities: dict) -> dict:
    entrants = [entities[sid] for sid in contest.entrants]
    if len({e["domain"] for e in entrants}) != 1 or sum(quotes) != 100:
        raise ValueError("invalid_field")
    return {
        "id": mid,
        "name": contest.title,
        "domain": entrants[0]["domain"],
        "status": "open",
        "mutually_exclusive": True,
        "outcomes": [
            {
                "id": mid * 10 + i,
                "name": e["name"],
                "seed_id": e["seed_id"],
                "probability": price / 100,
            }
            for i, (e, price) in enumerate(zip(entrants, quotes, strict=True))
        ],
    }


def _group(
    slot: int, contest: Contest, quotes: tuple, entities: dict, catalog: dict
) -> dict:
    field = _market(9_270_000 + slot, contest, quotes, entities)
    choices = staging.stage([field], catalog, practice=True)["cards"]
    if not choices:
        raise ValueError("missing_group")
    # Preserve the proposer's fact order when several partitions qualify.
    group = choices[0]
    if contest.milestone:
        formula = group["formula"]
        key, value = formula["fact_key"], formula["target_value"]
        target = staging._place(value) if key == "country" else value
        group["prompt"] = (
            f"{staging.GROUP_LABELS[key].format(target)} {contest.milestone}"
        )
    # Name the full field, alphabetically, without indicating who qualifies.
    a, b, c = sorted(row["name"] for row in field["outcomes"])
    group["sub"] = f"The field is {a}, {b} and {c}."
    group["worlds"] = (contest.world,)
    return group


def _duel(
    slot: int,
    pair: tuple[Contest, Contest],
    quotes: tuple,
    entities: dict,
    catalog: dict,
) -> dict:
    if pair[0].world == pair[1].world:
        raise ValueError("same_world")
    markets = [
        _market(9_271_000 + 2 * slot + i, race, (p, 30, 70 - p), entities)
        for i, (race, p) in enumerate(zip(pair, quotes, strict=True))
    ]
    # Both the underlying catalog domains and the event worlds must differ.
    # Never substitute a different entrant if the proposed bridge fails.
    featured = [race.entrants[0] for race in pair]
    for card in staging.stage(markets, catalog, practice=True)["cards"]:
        if card["card_kind"] != review.DUEL:
            continue
        sides = [card["side_a"], card["side_b"]]
        if [side["seed_id"] for side in sides] != featured:
            continue
        for side, race in zip(sides, pair, strict=True):
            if race.milestone:
                side["prompt"] = f"{entities[side['seed_id']]['name']} {race.milestone}"
        card["worlds"] = tuple(race.world for race in pair)
        return card
    raise ValueError("missing_duel")


def _january(catalog: dict) -> tuple[dict, list[dict]]:
    entities = {e["seed_id"]: e for e in catalog.values()}
    chosen = []
    for i, (contest, prices, pair, quotes) in enumerate(
        zip(GROUPS, GROUP_QUOTES, DUELS, DUEL_QUOTES, strict=True)
    ):
        chosen.append(_group(i, contest, prices, entities, catalog))
        chosen.append(_duel(i, pair, quotes, entities, catalog))
    batch = review.review_batch(chosen, max_derived_per_run=30, synthetic=True)
    for row in batch["drafts"]:
        row["card"]["date_line"] = STAMP
    batch["batch_id"] = (
        review.BATCH_PREFIX + "jan27-" + review._digest(batch["drafts"])[:24]
    )
    return batch, chosen


def _first_rehearsal(catalog: dict) -> tuple[dict, list[dict]]:
    markets = synthetic_markets(catalog)
    pool = staging.stage(markets, catalog, include_rodeo=True, practice=True)[
        "cards"
    ]
    batch = review.review_batch(pool, max_derived_per_run=30, synthetic=True)
    # Pin #16858's exact ordered practice set. A changed catalog must not
    # silently replace the comparison group with different cards.
    if batch["batch_id"] != review.BATCH_PREFIX + "f8173b8bb42368bc63a65f71":
        raise ValueError("baseline_drift")
    # Only compare with cards actually selected in the first rehearsal.
    by_id = {review._draft(c, synthetic=True)["draft_id"]: c for c in pool}
    return batch, [by_id[row["draft_id"]] for row in batch["drafts"]]


async def rehearse() -> tuple[dict, dict, dict]:
    catalog = staging.load_catalog()
    current, chosen = _january(catalog)
    previous, baseline = _first_rehearsal(catalog)
    report = quality_report(current, chosen, previous, baseline)
    if not report["faults"]:
        report["inbox"] = await verify_reopen(current, previous)
    return current, previous, report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        batch, _, report = asyncio.run(rehearse())
    except (KeyError, ValueError, TypeError, ArithmeticError):
        parser.exit(2, '{"error":"invalid_fixture_or_reopen"}\n')
    print(json.dumps(report, sort_keys=True))
    if report["faults"]:
        raise SystemExit(1)
    if args.output:
        try:
            payload = json.dumps(batch, ensure_ascii=False, allow_nan=False).encode()
            with open(
                args.output, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
            ) as out:
                out.write(payload)
        except OSError:
            parser.exit(2, '{"error":"private_output_unavailable"}\n')


if __name__ == "__main__":
    main()
