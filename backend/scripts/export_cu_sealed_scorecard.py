#!/usr/bin/env python3
"""Offline scorer export from two-person #13900 fact labels into cu-scorecard.json shape.

Reuses ``build_answer_key_bundle`` (strict two-grader blind resolution) and
``score_cu_eval_run`` so the emitted JSON plugs directly into
``frontend/lib/evals/data/cu-scorecard.json`` once two graders finish.

Usage:
  python3 scripts/export_cu_sealed_scorecard.py \
    --labels path/to/exported_cu_fact_labels.json \
    --predictions path/to/writer_predictions.json \
    --date 2026-12-28 \
    --out path/to/cu-scorecard.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.utils.cu_eval_scorecard import (  # noqa: E402
    build_unlabeled_scorecard,
    format_scorecard_table,
    score_cu_eval_run,
    write_scorecard_json,
)
from app.utils.cu_fact_labeling import build_answer_key_bundle  # noqa: E402

DEFAULT_SEALED_MARKETS_PATH = _BACKEND_DIR / "data" / "evals" / "cu_sealed_300_v1.json"


def _load_list_payload(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload, {}
    for key in ("rows", "labels", "markets", "profiles", "items", "predictions"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return rows, payload
    raise ValueError(f"Expected list or dict containing rows/labels/markets/predictions in {path}")


def build_sealed_scorecard_export(
    markets: list[dict[str, Any]],
    label_rows: list[dict[str, Any]],
    prediction_rows: list[dict[str, Any]],
    *,
    as_of: str,
    split: str = "sealed",
    writer_rev: int | str | None = None,
    model: str | None = None,
    cost: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Resolve two-grader labels offline and emit a ``cu-scorecard.json``-compatible dict.

    Single-grader markets never produce resolved answers. Disagreements between
    the two graders are withheld rather than guessed.
    """
    markets_by_id = {int(m["market_id"]): m for m in markets}
    bundle = build_answer_key_bundle(markets_by_id, label_rows, split=split)
    answer_rows = bundle["rows"]
    withheld = list(bundle["withheld_fields"])

    if not answer_rows or all(not r.get("answers") for r in answer_rows):
        placeholder = build_unlabeled_scorecard(
            as_of=as_of,
            writer_rev=writer_rev,
            model=model,
            dataset=split,
        )
        placeholder["agreement"] = bundle["agreement"]
        placeholder["withheld_fields"] = withheld
        placeholder["withheld_taste_fields"] = list(bundle["withheld_taste_fields"])
        return placeholder

    scorecard = score_cu_eval_run(
        answer_rows,
        prediction_rows,
        as_of=as_of,
        writer_rev=writer_rev,
        model=model,
        dataset=split,
        cost=cost,
        run_id=run_id,
        withheld_fields=withheld,
    )
    scorecard["agreement"] = bundle["agreement"]
    scorecard["withheld_fields"] = withheld
    scorecard["withheld_taste_fields"] = list(bundle["withheld_taste_fields"])
    return scorecard


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a cu-scorecard.json file from two-grader #13900 fact labels."
    )
    parser.add_argument("--labels", type=Path, required=True, help="JSON file of CuFactLabel rows")
    parser.add_argument("--predictions", type=Path, required=True, help="JSON file of writer predictions")
    parser.add_argument(
        "--markets",
        type=Path,
        default=DEFAULT_SEALED_MARKETS_PATH,
        help="Frozen market JSON (defaults to cu_sealed_300_v1.json)",
    )
    parser.add_argument("--date", required=True, help="Pacific calendar date YYYY-MM-DD")
    parser.add_argument("--split", default="sealed", choices=("sealed", "dev"))
    parser.add_argument("--writer-rev", default=None, help="Optional writer revision")
    parser.add_argument("--model", default=None, help="Optional model name")
    parser.add_argument("--cost-usd", type=float, default=None, help="Optional total run USD cost")
    parser.add_argument(
        "--allow-missing-predictions",
        action="store_true",
        help="Allow writing even when some resolved markets lack predictions",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional output cu-scorecard.json path")
    args = parser.parse_args(argv)

    markets, _ = _load_list_payload(args.markets)
    label_rows, _ = _load_list_payload(args.labels)
    pred_rows, pred_meta = _load_list_payload(args.predictions)

    cost = dict(pred_meta.get("cost") or {})
    if args.cost_usd is not None:
        cost["total_usd"] = args.cost_usd

    scorecard = build_sealed_scorecard_export(
        markets,
        label_rows,
        pred_rows,
        as_of=args.date,
        split=args.split,
        writer_rev=args.writer_rev if args.writer_rev is not None else pred_meta.get("writer_rev"),
        model=args.model or pred_meta.get("model"),
        cost=cost or None,
        run_id=pred_meta.get("run_id"),
    )

    print(format_scorecard_table(scorecard))
    missing = int(scorecard.get("missing_predictions", 0) or 0)
    if scorecard.get("status") == "measured" and missing > 0 and not args.allow_missing_predictions:
        print(
            f"ERROR: Refusing export: {missing} resolved market(s) lack predictions.",
            file=sys.stderr,
        )
        return 2

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        write_scorecard_json(scorecard, str(args.out))
        print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
