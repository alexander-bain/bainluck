#!/usr/bin/env python3
"""Replay archived CU profiles and reviewed entity links on the development split."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.utils.cu_eval_scorecard import (  # noqa: E402
    CU_SCORECARD_FIELDS,
    classify_field_prediction,
    score_cu_eval_run,
)
from scripts.draw_cu_eval_sets import (  # noqa: E402
    DEV_PATH,
    MANIFEST_PATH,
    sha256_bytes,
)
from scripts.run_cu_exam_13898 import _digest, _prediction_digests  # noqa: E402

Row = dict[str, Any]


def _only_development() -> tuple[dict[int, Row], str]:
    raw = DEV_PATH.read_bytes()
    digest = sha256_bytes(raw)
    manifest = json.loads(MANIFEST_PATH.read_bytes())
    entry = manifest["files"][DEV_PATH.name]
    if digest != entry["sha256"]:
        raise ValueError("Development snapshot hash mismatch")
    frozen = json.loads(raw)
    cases = frozen["markets"]
    by_id = {row["market_id"]: row for row in cases}
    if (
        frozen["dataset"] != "development"
        or frozen["seed"] != manifest["seed"]
        or len(cases) != len(by_id)
        or len(by_id) != entry["count"]
        or len(by_id) != 200
    ):
        raise ValueError("Expected the 200 frozen development markets")
    return by_id, digest


def _profiles_and_facts(
    raw: bytes, cases: dict[int, Row]
) -> tuple[list[Row], dict[int, Row], int]:
    archive = json.loads(raw)
    rows = archive["profiles"]
    pilot_ids = {mid for mid, row in cases.items() if row["draw_bucket"] == "pilot_50"}
    if len(rows) != len(pilot_ids) or {r["market_id"] for r in rows} != pilot_ids:
        raise ValueError("The profile archive must cover exactly the development pilot")
    predictions = []
    expected = {}
    for row in rows:
        mid = row["market_id"]
        profile = row["new_profile"]
        predictions.append({"market_id": mid, "profile": profile})
        facts = {key: val for key, val in row["event_facts"].items() if val is not None}
        if (
            row["sample_position"] in archive["confirmed_no_price_positions"]
            and cases[mid]["status"] == "open"
        ):
            facts["liveness"] = "unknown"
        if facts:
            expected[mid] = facts
    return predictions, expected, archive["writer_rev"]


def _development_rows(path: Path, eligible: set[int]) -> list[Row]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [
            row for line in stream if (row := json.loads(line))["market_id"] in eligible
        ]


def _link_checks(path: Path, eligible: set[int]) -> dict[tuple[int, str], str]:
    checks = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            mid = int(row["market_id"])
            if mid in eligible:
                key = mid, row["wikidata_id"]
                if key in checks and checks[key] != row["link_grade"]:
                    raise ValueError(f"Conflicting archived link judgments for {mid}")
                checks[key] = row["link_grade"]
    return checks


def score_archive(profiles: Path, markets: Path, links: Path, reviews: Path) -> Row:
    cases, dev_hash = _only_development()
    eligible = set(cases)
    raw = profiles.read_bytes()
    predictions, expected, writer_rev = _profiles_and_facts(raw, cases)
    by_id = {row["market_id"]: row["profile"] for row in predictions}
    prediction_ids = tuple(str(mid) for mid in sorted(by_id))
    replay = _prediction_digests(prediction_ids, predictions)

    scorecard = score_cu_eval_run(
        [{"market_id": mid, "answers": fields} for mid, fields in expected.items()],
        predictions,
        as_of="2026-12-10",
        writer_rev=writer_rev,
        dataset="dev",
    )
    misses = []
    fields = {}
    for spec, row in zip(CU_SCORECARD_FIELDS, scorecard["fields"], strict=True):
        fields[spec.key] = row["total"]
        for reason in ("wrong", "blank", "said_not_known"):
            ids = [
                mid
                for mid, facts in expected.items()
                if spec.key in facts
                and classify_field_prediction(
                    facts[spec.key], by_id[mid].get(spec.key), spec
                )
                == reason
            ]
            assert len(ids) == fields[spec.key][reason]
            if ids:
                misses.append((f"{spec.key} {reason}", ids))

    market_ids = {row["market_id"] for row in _development_rows(markets, eligible)}
    archived = _development_rows(links, eligible)
    archived_pairs = {
        (row["market_id"], row["wikidata_id"]): row["status"] for row in archived
    }
    archived_ids = {mid for mid, _ in archived_pairs}
    sure_ids = {mid for (mid, _), status in archived_pairs.items() if status == "sure"}
    checks = _link_checks(reviews, eligible)
    if not checks.keys() <= archived_pairs.keys():
        raise ValueError("A reviewed link is missing from the screened archive")

    misses += [
        ("Saved writer profile unavailable", eligible - by_id.keys()),
        ("Market absent from research archive", eligible - market_ids),
        ("Only unsure links in the screened archive", archived_ids - sure_ids),
        ("Archived market has no candidate link", market_ids - archived_ids),
        (
            "Checker found a wrong archived candidate",
            {mid for (mid, _), v in checks.items() if v == "wrong"},
        ),
    ]
    return {
        "market_count": len(cases),
        "stored_profiles": len(predictions),
        "profile_replay_sha256": _digest(replay),
        "input_sha256": {
            "development": dev_hash,
            "profile_archive": sha256_bytes(raw),
            "market_archive": sha256_bytes(markets.read_bytes()),
            "screened_links": sha256_bytes(links.read_bytes()),
            "link_reviews": sha256_bytes(reviews.read_bytes()),
        },
        "fields": fields,
        "links": {
            "markets_with_a_sure_link": len(sure_ids),
            "candidate_pairs": len(archived_pairs),
            "reviewed_candidate_verdicts": dict(Counter(checks.values())),
            "reviewed_sure_verdicts": dict(
                Counter(
                    v for pair, v in checks.items() if archived_pairs[pair] == "sure"
                )
            ),
            "reviewed_cases_with_a_writer_profile": len(
                {mid for mid, _ in checks} & by_id.keys()
            ),
        },
        "misses": [
            {"cause": cause, "count": len(ids), "examples": sorted(ids)[:3]}
            for cause, ids in sorted(
                misses, key=lambda group: (-len(group[1]), group[0])
            )
            if ids
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profiles", "markets", "links", "reviews"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            score_archive(args.profiles, args.markets, args.links, args.reviews),
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
