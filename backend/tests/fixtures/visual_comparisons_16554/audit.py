"""Run with PYTHONPATH=backend. Only aggregate results leave this process."""

import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_podium import build_podium_cards


def audit(path: Path) -> dict:
    with ZipFile(path) as archive:
        now = datetime.fromisoformat(
            json.loads(archive.read("manifest.json"))["exported_at_utc"]
        )
        rows = [json.loads(line) for line in archive.open("markets.jsonl")]
    podium = build_podium_cards(rows, as_of=now)
    ladders = build_ladder_cards(rows, as_of=now)
    if podium != build_podium_cards(
        reversed(rows), as_of=now
    ) or ladders != build_ladder_cards(reversed(rows), as_of=now):
        raise ValueError("order-dependent result")
    matrices = podium["cards"]
    return {
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "as_of": now.isoformat(),
        "markets": len(rows),
        "matrices": len(matrices),
        "matrix_fields": sum(len(c["market_ids"]) for c in matrices),
        "contenders": sum(len(c["rows"]) for c in matrices),
        "standard_fallbacks": len(podium["ranked_fallbacks"]),
        "matrix_types": Counter(
            (
                "AI"
                if "ai " in c["list"]
                else "company size" if "largest company" in c["list"] else "other"
            )
            for c in matrices
        ),
        "ladder_cards": Counter(c["measure"] for c in ladders),
        "subjects": Counter(c["measure"] for c in ladders for _ in c["rows"]),
        "exclusive_box_office_parents": sum(
            r.get("market_type") == "quantity"
            and r.get("mutually_exclusive") is True
            and "box office" in r["name"].casefold()
            for r in rows
        ),
    }


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), sort_keys=True, indent=2))
