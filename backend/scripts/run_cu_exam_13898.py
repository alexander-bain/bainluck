#!/usr/bin/env python3
"""Make an unscored receipt from the frozen CU exam and offline predictions.

Run with --fixture for made-up predictions, or --predictions with a local JSON
file in score_cu_eval.py's prediction format. Both use the pinned local market
snapshots. Select the development split with --dataset development. The
receipt records prediction digests for later grading.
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
    DEV_PATH,
    MANIFEST_PATH,
    SEALED_PATH,
    read_frozen_set_files,
    sha256_bytes,
    verify_committed_sets,
)
from scripts.score_cu_eval import _load_rows  # noqa: E402

Row = dict[str, Any]
SnapshotPredictor = Callable[[tuple[Row, ...]], Iterable[Row]]

# The manifest pins both input files. The pilot hash is the sorted market ID
# roster from the retained 50-profile pilot, checked independently of its
# draw_bucket labels.
PINNED_MANIFEST_SHA256 = (
    "9c260742f75b2340e7453fa68c332824593903b42d5bb35c966b452d71c02128"
)
PINNED_PILOT_IDS_SHA256 = (
    "4e91c2989fabd15afa657f7e9557484908d1fea54b11a5b292fa6fa6093627a6"
)
SPLIT_FILES = {"sealed": SEALED_PATH.name, "development": DEV_PATH.name}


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
    market_ids: tuple[str, ...], predictions: Iterable[Row], *, dataset: str = "sealed"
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
                f"A prediction is missing an ID or is outside the {dataset} set"
            )
        if case in digests:
            raise ValueError(f"Duplicate prediction for market {case}")
        if not FIELD_SPEC_BY_KEY.keys() & _extract_profile(row).keys():
            raise ValueError(f"No CU fields in the prediction for market {case}")
        digests[case] = _digest(row)
    if digests.keys() != expected:
        missing = len(expected - digests.keys())
        raise ValueError(f"Missing predictions for {dataset} markets ({missing})")
    return tuple(digests[case] for case in market_ids)


def _market_ids(markets: tuple[Row, ...]) -> tuple[str, ...]:
    return tuple(str(row["market_id"]) for row in markets)


def _load_markets(frozen: bytes) -> tuple[Row, ...]:
    return tuple(json.loads(frozen)["markets"])


def build_market_snapshot_receipt(
    files: dict[str, bytes],
    predictions_for: SnapshotPredictor,
    *,
    prediction_source: str,
    dataset: str = "sealed",
) -> Row:
    """Give an offline predictor only the chosen, pinned market snapshots."""
    if dataset not in SPLIT_FILES:
        raise ValueError(f"Unknown CU exam split: {dataset}")
    manifest_raw = files[MANIFEST_PATH.name]
    if sha256_bytes(manifest_raw) != PINNED_MANIFEST_SHA256:
        raise ValueError("Hash mismatch for the pinned CU dataset manifest")
    development_only = dataset == "development" and SEALED_PATH.name not in files
    errors = verify_committed_sets(files, development_only=development_only)
    if errors:
        raise ValueError("\n".join(errors))
    pilot_ids = sorted(
        row["market_id"]
        for row in _load_markets(files[DEV_PATH.name])
        if row["draw_bucket"] == "pilot_50"
    )
    if _digest(pilot_ids) != PINNED_PILOT_IDS_SHA256:
        raise ValueError("Hash mismatch for the pinned pilot market IDs")

    manifest = json.loads(manifest_raw)
    frozen_snapshot = files[SPLIT_FILES[dataset]]
    market_ids = _market_ids(_load_markets(frozen_snapshot))
    input_hashes = {name: sha256_bytes(raw) for name, raw in sorted(files.items())}

    # Decode each replay from the same verified bytes. A predictor can reshape
    # its input without changing what the next replay sees.
    runs = [
        _prediction_digests(
            market_ids,
            predictions_for(_load_markets(frozen_snapshot)),
            dataset=dataset,
        )
        for _ in range(REPLAY_COUNT)
    ]
    if not members_reproduce(runs):
        raise ValueError("Predictions differ across the frozen exam replays")

    return {
        "schema_version": 1,
        "status": "unscored",
        "dataset": dataset,
        "seed": manifest["seed"],
        "quarterly_refresh_rule": manifest["quarterly_refresh_rule"],
        "prediction_source": prediction_source,
        "input_sha256": input_hashes,
        "predictions_sha256": _digest(runs[0]),
        "market_count": len(market_ids),
        "replays": REPLAY_COUNT,
        "cases": dict(zip(market_ids, runs[0], strict=True)),
    }


def build_exam_receipt(
    files: dict[str, bytes],
    predictions_for: Callable[[tuple[str, ...]], Iterable[Row]],
    *,
    prediction_source: str,
) -> Row:
    """Keep the ID-based sealed predictor interface."""
    return build_market_snapshot_receipt(
        files,
        lambda markets: predictions_for(_market_ids(markets)),
        prediction_source=prediction_source,
    )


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
    parser.add_argument("--dataset", choices=SPLIT_FILES, default="sealed")
    parser.add_argument("--data-dir", type=Path, default=MANIFEST_PATH.parent)
    args = parser.parse_args(argv)

    try:
        files = read_frozen_set_files(
            args.data_dir, development_only=args.dataset == "development"
        )
        if args.fixture:
            receipt = build_market_snapshot_receipt(
                files,
                lambda markets: fixture_predictions(_market_ids(markets)),
                prediction_source="synthetic_fixture",
                dataset=args.dataset,
            )
        else:

            @cache
            def file_predictions() -> list[Row]:
                rows, _ = _load_rows(args.predictions)
                return rows

            receipt = build_market_snapshot_receipt(
                files,
                lambda _markets: file_predictions(),
                prediction_source="local_file",
                dataset=args.dataset,
            )
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
