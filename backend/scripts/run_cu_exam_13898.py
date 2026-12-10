#!/usr/bin/env python3
"""Make an unscored receipt from the frozen CU exam and offline predictions.

Run with --fixture for made-up predictions on all 300 cases, or --predictions
with a local JSON file in score_cu_eval.py's prediction format. The receipt
records each prediction's digest. Any later grading uses the original
prediction file with score_cu_eval.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.utils.cu_eval_scorecard import (  # noqa: E402
    FIELD_SPEC_BY_KEY,
    _extract_profile,
)
from app.utils.grouping_exam import REPLAY_COUNT, members_reproduce  # noqa: E402
from scripts.draw_cu_eval_sets import (  # noqa: E402
    MANIFEST_PATH,
    SEALED_PATH,
    read_frozen_set_files,
    sha256_bytes,
    verify_committed_sets,
)
from scripts.score_cu_eval import _load_rows  # noqa: E402

Row = dict[str, Any]


def _digest(value: Any) -> str:
    serialized = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return sha256_bytes(serialized.encode("utf-8"))


def _prediction_digests(
    market_ids: tuple[str, ...], predictions: Iterable[Row]
) -> tuple[str, ...]:
    expected = set(market_ids)
    digests: dict[str, str] = {}
    for row in predictions:
        market_id = row.get("market_id")
        if market_id is None:
            market_id = row.get("id")
        case = str(market_id)
        if case not in expected:
            raise ValueError(
                "A prediction is missing an ID or is outside the sealed set"
            )
        if case in digests:
            raise ValueError(f"Duplicate prediction for market {case}")
        if not FIELD_SPEC_BY_KEY.keys() & _extract_profile(row).keys():
            raise ValueError(f"No CU fields in the prediction for market {case}")
        digests[case] = _digest(row)
    if digests.keys() != expected:
        missing = len(expected - digests.keys())
        raise ValueError(f"Missing predictions for sealed markets ({missing})")
    return tuple(digests[case] for case in market_ids)


def build_exam_receipt(
    files: dict[str, bytes],
    predictions_for: Callable[[tuple[str, ...]], Iterable[Row]],
    *,
    prediction_source: str,
) -> Row:
    """Verify the freeze and compare complete predictions over three replays."""
    errors = verify_committed_sets(files)
    if errors:
        raise ValueError("\n".join(errors))
    manifest = json.loads(files[MANIFEST_PATH.name])
    sealed = json.loads(files[SEALED_PATH.name])
    market_ids = tuple(str(m["market_id"]) for m in sealed["markets"])
    input_hashes = {name: sha256_bytes(raw) for name, raw in sorted(files.items())}

    runs = [
        _prediction_digests(market_ids, predictions_for(market_ids))
        for _ in range(REPLAY_COUNT)
    ]
    if not members_reproduce(runs):
        raise ValueError("Predictions differ across the frozen exam replays")

    return {
        "schema_version": 1,
        "status": "unscored",
        "dataset": "sealed",
        "seed": manifest["seed"],
        "quarterly_refresh_rule": manifest["quarterly_refresh_rule"],
        "prediction_source": prediction_source,
        "input_sha256": input_hashes,
        "predictions_sha256": _digest(runs[0]),
        "market_count": len(market_ids),
        "replays": REPLAY_COUNT,
        "cases": dict(zip(market_ids, runs[0], strict=True)),
    }


def fixture_predictions(market_ids: tuple[str, ...]) -> Iterable[Row]:
    """Use only the case ID to make stand-in predictions for the receipt."""
    for market_id in market_ids:
        yield {
            "market_id": int(market_id),
            "profile": {"topic": "sports", "stakes": int(market_id) % 3 + 1},
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", action="store_true")
    mode.add_argument("--predictions", type=Path)
    args = parser.parse_args(argv)

    try:
        files = read_frozen_set_files()
        if args.fixture:
            receipt = build_exam_receipt(
                files, fixture_predictions, prediction_source="synthetic_fixture"
            )
        else:

            @cache
            def file_predictions(_ids: tuple[str, ...]) -> list[Row]:
                rows, _ = _load_rows(args.predictions)
                return rows

            receipt = build_exam_receipt(
                files, file_predictions, prediction_source="local_file"
            )
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
