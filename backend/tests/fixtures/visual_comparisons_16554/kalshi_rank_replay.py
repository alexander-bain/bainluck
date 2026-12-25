"""Offline only. PYTHONPATH=backend python kalshi_rank_replay.py CATALOG.zip"""

import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from app.utils.discover_award_counts import build_award_counts
from app.utils.discover_college_wins import build_college_wins
from app.utils.discover_football_wins import build_football_wins
from app.utils.discover_kalshi_ranks import (
    _book,
    _cohorts,
    _table,
    build_kalshi_ranks,
)
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_opening_weekends import build_opening_weekends
from app.utils.discover_podium import build_podium_cards
from app.utils.discover_season_totals import build_season_totals

SHA256 = "e443f514348b6db3107f845e02272ea8b8d7b24992ddf5e988db8247e9fcb67a"


def counts(cards):
    links = [
        (c["source"], mid)
        for c in cards
        for mid in (c.get("market_ids") or [r["market_id"] for r in c["rows"]])
    ]
    if len(set(links)) != len(links):
        raise ValueError("Repeated market")
    return dict(cards=len(cards), markets=len(links))


def replay(path: Path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
        raise ValueError(f"Expected an open catalog with SHA-256 {SHA256}")
    with ZipFile(path) as archive:
        now = datetime.fromisoformat(
            json.loads(archive.read("manifest.json"))["exported_at_utc"]
        )
        rows = [json.loads(s) for s in archive.open("markets.jsonl")]

    baseline = build_podium_cards(rows, as_of=now)["cards"]
    for builder in (
        build_ladder_cards,
        build_opening_weekends,
        build_award_counts,
        build_season_totals,
        build_football_wins,
        build_college_wins,
    ):
        baseline.extend(builder(rows, as_of=now))
    by_family = {}
    passed = []
    by_id = {str(m["id"]): m for m in rows}
    for spec, group in _cohorts(rows, now):
        prefix = group[min(group)]["external_id"].split("-")[0]
        stats = by_family.setdefault(prefix, Counter())
        stats["candidates"] += 1
        for parent in group.values():
            stats["outcomes"] += len(parent["outcomes"])
            stats["usable_books"] += sum(_book(o, now) for o in parent["outcomes"])
        if card := _table(spec, group, now):
            stats["pass"] += 1
            passed.append(card)

    selected = build_kalshi_ranks(rows, as_of=now)
    if selected != build_kalshi_ranks(reversed(rows), as_of=now):
        raise ValueError("Order-dependent selection")
    cells = set()
    for card in selected:
        for i, mid in enumerate(card["market_ids"]):
            m = by_id[mid]
            outcomes = {str(o["id"]): o for o in m["outcomes"]}
            for row in card["rows"]:
                oid = row["outcome_ids"][i]
                o = outcomes[oid]
                if (
                    oid in cells
                    or str(o["market_id"]) != mid
                    or o["name"] != row["name"]
                    or o["current_probability"] != row["probabilities"][i]
                    or not _book(o, now)
                ):
                    raise ValueError("Ambiguous or mismatched quote")
                cells.add(oid)

    return dict(
        snapshot=SHA256,
        as_of=now.isoformat(),
        markets=len(rows),
        outcomes=sum(len(m["outcomes"]) for m in rows),
        families=by_family,
        baseline=counts(baseline),
        before_date_dedup=counts(passed),
        additions=counts(selected),
        direct_cells=len(cells),
        combined=counts(baseline + selected),
    )


if __name__ == "__main__":
    print(json.dumps(replay(Path(sys.argv[1])), sort_keys=True, indent=2))
