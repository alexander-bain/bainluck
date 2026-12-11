#!/usr/bin/env python3
"""Audit the standalone ladder check on the research archive with the sealed IDs excluded."""

from __future__ import annotations

import argparse
import gzip
import json
import random
import re
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts.cu_cut_ladder_check import has_same_measure_cut_ladder  # noqa: E402

FIXTURE_RECEIPT = BACKEND / "scripts" / "cu_sealed_exam_13898_fixture_receipt.json"
MANIFEST = BACKEND / "data" / "evals" / "cu_datasets_manifest.json"
SEALED_NAME = "cu_sealed_300_v1.json"
SAMPLE_SEED = 20261211
SAMPLE_SIZE = 30
_MARKET_ID_PREFIX = re.compile(rb'^\s*\{\s*"market_id"\s*:\s*([1-9][0-9]*)\s*[,}]')


def sealed_exclusion_ids(fixture_raw: bytes, manifest_raw: bytes) -> set[int]:
    """Use the ID-to-fixture-hash receipt. No sealed market record is needed."""
    fixture = json.loads(fixture_raw)
    manifest = json.loads(manifest_raw)
    frozen = manifest["files"][SEALED_NAME]
    input_hashes = fixture["input_sha256"]
    if (
        fixture["dataset"] != "sealed"
        or fixture["seed"] != manifest["seed"]
        or frozen["count"] != 300
        or fixture["market_count"] != 300
        or input_hashes[MANIFEST.name] != sha256(manifest_raw).hexdigest()
        or input_hashes[SEALED_NAME] != frozen["sha256"]
    ):
        raise ValueError("The fixture receipt does not identify this sealed cohort")
    ids = fixture["cases"]
    if len(ids) != 300 or not all(
        re.fullmatch(r"[1-9][0-9]*", key) and re.fullmatch(r"[a-f0-9]{64}", digest)
        for key, digest in ids.items()
    ):
        raise ValueError("The fixture receipt must contain 300 numeric IDs and digests")
    return {int(key) for key in ids}


def archive_record_id(raw: bytes) -> int:
    match = _MARKET_ID_PREFIX.match(raw)
    if match is None:
        raise ValueError("Expected the archived numeric market_id as the first field")
    return int(match[1])


def scan_archive(archive: Path, excluded: set[int]) -> dict:
    category_counts = defaultdict(Counter)
    evaluated: dict[int, dict] = {}
    seen = set()
    removed = 0
    with gzip.open(archive, "rb") as stream:
        for raw in stream:
            market_id = archive_record_id(raw)
            if market_id in seen:
                raise ValueError(f"Duplicate market ID in the archive: {market_id}")
            seen.add(market_id)
            if market_id in excluded:
                removed += 1
                continue

            market = json.loads(raw)
            if market["market_id"] != market_id:
                raise ValueError("The JSON record disagrees with its leading ID")
            category = market["category"] or "uncategorized"
            counts = category_counts[category]
            counts["scanned"] += 1
            complete = bool(market["options_complete"])
            if has_same_measure_cut_ladder(
                market["options"], market_title=market["name"]
            ):
                counts["flagged"] += 1
                counts["complete_flags" if complete else "partial_flags"] += 1
                evaluated[market_id] = {
                    "market_id": market_id,
                    "category": category,
                    "options_complete": complete,
                    "option_count": market["outcome_count"],
                    "retained_options": len(market["options"]),
                }

    chosen_ids = random.Random(SAMPLE_SEED).sample(
        sorted(evaluated), min(len(evaluated), SAMPLE_SIZE)
    )
    return {
        "archive_rows": len(seen),
        "sealed_rows_excluded": removed,
        "rows_scanned": len(seen) - removed,
        "flags": len(evaluated),
        "category_counts": {
            category: {
                key: counts[key]
                for key in ("scanned", "flagged", "complete_flags", "partial_flags")
            }
            for category, counts in sorted(category_counts.items())
        },
        "sample_seed": SAMPLE_SEED,
        "sample": [evaluated[market_id] for market_id in chosen_ids],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    args = parser.parse_args()
    with args.archive.open("rb") as stream:
        archive_hash = sha256()
        while chunk := stream.read(1024 * 1024):
            archive_hash.update(chunk)
    if archive_hash.hexdigest() != args.expected_sha256:
        raise ValueError(
            "The supplied research archive hash differs from the expected hash"
        )

    fixture_raw = FIXTURE_RECEIPT.read_bytes()
    manifest_raw = MANIFEST.read_bytes()
    excluded = sealed_exclusion_ids(fixture_raw, manifest_raw)
    report = scan_archive(args.archive, excluded)
    report.update(
        archive_sha256=archive_hash.hexdigest(),
        fixture_receipt_sha256=sha256(fixture_raw).hexdigest(),
        manifest_sha256=sha256(manifest_raw).hexdigest(),
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
