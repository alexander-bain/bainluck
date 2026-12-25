"""Offline only. PYTHONPATH=backend python milestone_replay.py CATALOG.zip [--fields | --balances | --dates]"""

import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from app.utils.discover_award_counts import build_award_counts
from app.utils.discover_budget_balances import build_budget_balances
from app.utils.discover_college_wins import build_college_wins
from app.utils.discover_economic_dates import build_economic_dates
from app.utils.discover_football_wins import build_football_wins
from app.utils.discover_joint_fields import build_field_comparisons
from app.utils.discover_kalshi_ranks import _book, build_kalshi_ranks
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_milestones import build_milestones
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


def replay(path: Path, *, fields=False, balances=False, dates=False):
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
        build_kalshi_ranks,
    ):
        baseline.extend(builder(rows, as_of=now))
    by_id = {str(m["id"]): m for m in rows}
    build = build_milestones
    if fields or balances or dates:
        baseline.extend(build_milestones(rows, as_of=now))
        build = build_field_comparisons
    if balances or dates:
        baseline.extend(build_field_comparisons(rows, as_of=now))
        build = build_budget_balances
    if dates:
        baseline.extend(build_budget_balances(rows, as_of=now))
        build = build_economic_dates
    additions = build(rows, as_of=now)
    if additions != build(reversed(rows), as_of=now):
        raise ValueError("Unstable selection")
    families = Counter()
    cells = set()
    stamps = []
    for card in additions:
        if balances and not dates:
            for row in card["rows"]:
                mid = row["market_id"]
                market = by_id[mid]
                families[market["external_id"].split("-")[0]] += 1
                if (
                    market["name"].split(" government")[0].removesuffix("’s")
                    != row["name"]
                    or len(market["outcomes"]) != 7
                    or not card["axis"][0]
                    <= row["low"]
                    <= row["median"]
                    <= row["high"]
                    <= 0
                ):
                    raise ValueError("Mismatched country or range")
                for leg in market["outcomes"]:
                    oid = str(leg["id"])
                    point = leg["name"].removeprefix("Above ").removesuffix("% of GDP")
                    if (
                        oid in cells
                        or str(leg["market_id"]) != mid
                        or leg["external_id"] != f"{market['external_id']}-T{point}"
                        or not _book(leg, now)
                    ):
                        raise ValueError("Mismatched threshold or destination")
                    cells.add(oid)
                    stamps.append(datetime.fromisoformat(leg["last_updated"]))
            continue
        for mid in card["market_ids"]:
            families[by_id[mid]["external_id"].split("-")[0]] += 1
            if dates:
                # Undisplayed tails can expire before any displayed quote.
                for leg in by_id[mid]["outcomes"]:
                    if str(leg["market_id"]) != mid or not _book(leg, now):
                        raise ValueError("Incomplete dated book")
                    stamps.append(datetime.fromisoformat(leg["last_updated"]))
        for j, row in enumerate(card["rows"]):
            for i, label in enumerate(card["columns"]):
                mid = card["market_ids"][j if card["by_subject"] else i]
                market = by_id[mid]
                oid = row["outcome_ids"][i]
                (leg,) = (o for o in market["outcomes"] if str(o["id"]) == oid)
                if dates:
                    expected = label
                elif card["by_subject"]:
                    expected = (
                        label + " home playoff games"
                        if card["subject"] == "Team"
                        else "At least " + label[:-1]
                    )
                else:
                    expected = row["name"]
                if (
                    oid in cells
                    or leg["name"] != expected
                    or str(leg["market_id"]) != mid
                    or not leg["external_id"].startswith(market["external_id"] + "-")
                    or leg["current_probability"] != row["probabilities"][i]
                    or not _book(leg, now)
                ):
                    raise ValueError("Mismatched quote or destination")
                cells.add(oid)
                if not dates:
                    stamps.append(datetime.fromisoformat(leg["last_updated"]))
    return dict(
        **({"book_quotes": len(stamps)} if dates else {}),
        snapshot=SHA256,
        as_of=now.isoformat(),
        markets=len(rows),
        outcomes=sum(len(m["outcomes"]) for m in rows),
        baseline=counts(baseline),
        additions=counts(additions),
        direct_cells=len(cells),
        oldest=min(stamps).isoformat() if stamps else None,
        new_markets_by_series=families,
        combined=counts(baseline + additions),
    )


if __name__ == "__main__":
    print(
        json.dumps(
            replay(
                Path(sys.argv[1]),
                fields="--fields" in sys.argv[2:],
                balances="--balances" in sys.argv[2:],
                dates="--dates" in sys.argv[2:],
            ),
            sort_keys=True,
            indent=2,
        )
    )
