"""Offline only. Run with PYTHONPATH=backend and a snapshot ZIP, then optional reviewed JSONL."""

import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from app.utils.discover_cu_ladders import build_cu_ladders
from app.utils.discover_ladders import build_ladder_cards


def compare(rows, reviews, now):
    # Both supported series are non-exclusive quantity parents. Among the
    # existing cards only shared ladders can use these contracts. Reserve
    # their entire uncapped result, even cards beyond the shelf limit.
    baseline = build_ladder_cards(rows, as_of=now)
    reserved = {item["market_id"] for card in baseline for item in card["rows"]}
    new = build_cu_ladders(rows, reviews, as_of=now, reserved_market_ids=reserved)
    if new != build_cu_ladders(
        reversed(rows), reversed(reviews), as_of=now, reserved_market_ids=reserved
    ):
        raise ValueError("order-dependent comparisons")
    links = [item["market_id"] for card in new for item in card["rows"]]
    if len(set(links)) != len(links) or reserved.intersection(links):
        raise ValueError("repeated comparison link")
    return {
        "as_of": now.isoformat(),
        "markets": len(rows),
        "review_records_supplied": len(reviews),
        "reserved_ladder_markets": len(reserved),
        "additional_cards": len(new),
        "additional_links": len(links),
        "by_measure": Counter(c["measure"] for c in new),
    }


if __name__ == "__main__":
    with ZipFile(sys.argv[1]) as archive:
        as_of = datetime.fromisoformat(
            json.loads(archive.read("manifest.json"))["exported_at_utc"]
        )
        catalog = [json.loads(line) for line in archive.open("markets.jsonl")]
    records = []
    if len(sys.argv) > 2:
        with Path(sys.argv[2]).open(encoding="utf-8") as stream:
            records = [json.loads(line) for line in stream]
    print(json.dumps(compare(catalog, records, as_of), sort_keys=True))
