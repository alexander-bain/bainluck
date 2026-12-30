"""Dry-run four collection previews for the owner's /grade/label inbox (#12288).

From backend run `python scripts/stage_flagship_event_hubs.py --synthetic` or
use `--snapshot <file>` with a normalized offline snapshot. Add `--output <file>`
for an exclusive, private draft import file. No uploads, grades or publication.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils.flagship_event_review import Snapshot, flagship_review_batch


def synthetic_snapshot() -> Snapshot:
    """Fictional single-provider fields and matchups at a fixed replay time."""
    now = datetime(2032, 1, 8, 20, tzinfo=UTC)
    scenarios = (
        (
            "Super Bowl",
            "sports",
            ("Harbor", "Vale", "Summit", "Prairie"),
            (
                "Champion",
                "Most first downs",
                "Biggest comeback",
                "Winning margin",
                "Opening drive",
            ),
        ),
        (
            "Oscars",
            "awards",
            ("Silver Lake", "The Lantern", "Winding Road", "Orchard"),
            (
                "Best picture",
                "Best score",
                "Best editing",
                "Total awards",
                "More nominations",
            ),
        ),
        (
            "NFL Playoffs",
            "sports",
            ("Hills", "Bluffs", "Ridge", "Forest"),
            (
                "Conference champion",
                "Most rushing yards",
                "Fewest turnovers",
                "Total sacks",
                "Wild card winner",
            ),
        ),
        (
            "PGA opener",
            "sports",
            ("Ellis", "Finch", "Marsh", "Reed"),
            (
                "Tournament winner",
                "First round leader",
                "Longest drive",
                "Winning margin in strokes",
                "Lower score",
            ),
        ),
    )
    markets = []
    for index, (title, category, field, names) in enumerate(scenarios, 1):
        a, b, c, d = field
        outcomes = (
            ((a, 0.38), (b, 0.31), (c, 0.19), (d, 0.12)),
            ((b, 0.37), (c, 0.34), (a, 0.29)),
            ((d, 0.46), (a, 0.33), (b, 0.21)),
            (("Under 5", 0.41), ("5-9", 0.36), ("10+", 0.23)),
            ((c, 0.58), (d, 0.42)),
        )
        for position, (name, options) in enumerate(zip(names, outcomes, strict=True)):
            mid = 1000 * index + position
            markets.append(
                {
                    "id": mid,
                    "name": name,
                    "source": "fixture",
                    "category": category,
                    "status": "open",
                    "resolution_date": (now + timedelta(days=30)).isoformat(),
                    "mutually_exclusive": True,
                    "series_id": f"fixture-{index}",
                    "series_title": title,
                    "season": str(now.year),
                    "outcomes": [
                        {
                            "id": mid * 10 + idx,
                            "name": label,
                            "current_probability": price,
                            "last_updated": (now - timedelta(minutes=2)).isoformat(),
                        }
                        for idx, (label, price) in enumerate(options)
                    ],
                }
            )
    return Snapshot(
        captured_at=now.isoformat(),
        origin="synthetic",
        complete=True,
        markets=markets,
        covered_ids=[],
        excluded=[],
        killed_slugs=[],
        killed_member_sets={},
    )


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_key")
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--synthetic", action="store_true")
    source.add_argument("--snapshot", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        snapshot = (
            synthetic_snapshot()
            if args.synthetic
            else Snapshot.model_validate(
                json.loads(args.snapshot.read_bytes(), object_pairs_hook=_unique)
            )
        )
        batch = flagship_review_batch(snapshot)
    except (
        ValueError,
        TypeError,
        ArithmeticError,
        AttributeError,
        KeyError,
        RecursionError,
        OSError,
    ):
        parser.exit(2, '{"error":"invalid_snapshot"}\n')
    if args.output:
        try:
            payload = batch.model_dump_json(exclude_none=True).encode()
            with open(
                args.output, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
            ) as out:
                out.write(payload)
        except OSError:
            parser.exit(2, '{"error":"output_unavailable"}\n')
    print(
        json.dumps(
            {
                "editions": 4,
                "drafts": len(batch.drafts),
                "markets": sum(len(d.card.preview_rows) for d in batch.drafts),
                "published": 0,
            }
        )
    )


if __name__ == "__main__":
    # The worker may log rejected rows with a traceback. Keep source data
    # private in this standalone process, including on malformed input.
    logging.disable(logging.CRITICAL)
    main()
