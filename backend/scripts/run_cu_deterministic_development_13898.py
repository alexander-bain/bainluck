#!/usr/bin/env python3
"""Replay the CU writer's model-free rules on the pinned development snapshot."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.tasks.enrich_markets import _compute_liveness  # noqa: E402
from app.utils.cu_junk_flags import cu_junk_flags  # noqa: E402
from scripts.draw_cu_eval_sets import (  # noqa: E402
    MANIFEST_PATH,
    canonical_json_bytes,
    read_frozen_set_files,
    sha256_bytes,
)
from scripts.run_cu_exam_13898 import Row, build_market_snapshot_receipt  # noqa: E402
from scripts.run_cu_repeatability_13899 import (  # noqa: E402
    _item_event_facts,
    _ordered_outcomes,
)


def deterministic_predictions(markets: tuple[Row, ...]) -> Iterable[Row]:
    """Return only fields that the writer's rules supply from market evidence."""
    for market in markets:
        outcomes = _ordered_outcomes(market)
        names = [outcome.get("name") for outcome in outcomes]
        probabilities = [
            float(outcome["prob"])
            for outcome in outcomes
            if outcome.get("prob") is not None
        ]
        yield {
            "market_id": market["market_id"],
            "profile": {
                "junk_flags": cu_junk_flags(names, None),
                "liveness": _compute_liveness(probabilities, market.get("status")),
                **_item_event_facts(market),
            },
        }


def run_development(data_dir: Path) -> tuple[bytes, Row]:
    files = read_frozen_set_files(data_dir, development_only=True)
    predictions: tuple[Row, ...] = ()

    def predict(markets: tuple[Row, ...]) -> tuple[Row, ...]:
        nonlocal predictions
        predictions = tuple(deterministic_predictions(markets))
        return predictions

    receipt = build_market_snapshot_receipt(
        files, predict, prediction_source="model_free_cu_writer", dataset="development"
    )
    serialized = canonical_json_bytes(predictions)
    receipt["prediction_file_sha256"] = sha256_bytes(serialized)
    return serialized, receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=MANIFEST_PATH.parent)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        predictions, receipt = run_development(args.data_dir)
        args.output.write_bytes(predictions)
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
