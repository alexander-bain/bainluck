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
from app.utils.cu_fact_labeling import (  # noqa: E402
    EVENT_DATE_CANNOT_TELL,
    EVENT_DATE_UNKNOWN,
    _DATE_RE,
    _is_helper_protocol,
    build_answer_key_bundle,
    normalize_geography_answer,
    normalize_subjects_answer,
)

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


def _normalized_rater(row: dict[str, Any]) -> str:
    return " ".join(str(row.get("rater") or "").split()).strip().lower()


def _is_complete_fact_row(row: dict[str, Any], *, split: str) -> bool:
    """True when a label row carries valid, complete required fact answers."""
    if not isinstance(row, dict) or row.get("dataset_split") != split:
        return False
    if not _normalized_rater(row):
        return False
    try:
        int(row["market_id"])
    except (KeyError, TypeError, ValueError):
        return False

    try:
        normalize_subjects_answer(row.get("subjects_answer"))
    except ValueError:
        return False

    try:
        geo = normalize_geography_answer(row.get("geography_answer"))
    except ValueError:
        return False
    if not geo:
        return False

    no_single_day = bool(row.get("no_single_day", False))
    event_date_raw = row.get("event_date_answer")
    event_date_token = str(event_date_raw).strip() if event_date_raw is not None else ""
    event_date_low = event_date_token.lower()
    if no_single_day:
        if event_date_low in {EVENT_DATE_CANNOT_TELL, EVENT_DATE_UNKNOWN}:
            return False
        return True
    if event_date_low in {EVENT_DATE_CANNOT_TELL, EVENT_DATE_UNKNOWN}:
        return True
    return bool(event_date_token and _DATE_RE.match(event_date_token))


def _paired_market_ids(
    label_rows: list[dict[str, Any]],
    *,
    split: str,
) -> set[int]:
    """Return market IDs backed by >= 2 distinct complete independent raters."""
    split_rows = [r for r in label_rows if isinstance(r, dict) and r.get("dataset_split") == split]
    helper_mode = _is_helper_protocol(split_rows, split=split)
    by_market: dict[int, list[dict[str, Any]]] = {}
    for row in split_rows:
        try:
            mid = int(row["market_id"])
        except (KeyError, TypeError, ValueError):
            continue
        by_market.setdefault(mid, []).append(row)

    paired: set[int] = set()
    for mid, mrows in by_market.items():
        if helper_mode:
            raters = {
                _normalized_rater(r)
                for r in mrows
                if str(r.get("role") or "").strip().lower() == "helper"
            }
        else:
            raters = {
                _normalized_rater(r)
                for r in mrows
                if str(r.get("role") or "").strip().lower() in {"primary", "second"}
            }
        raters.discard("")
        if len(raters) >= 2:
            paired.add(mid)
    return paired


def _sanitize_agreement_for_public_scorecard(agreement: dict[str, Any]) -> dict[str, Any]:
    """Keep only public aggregate counts and rates; strip rater names, disputed values, and titles."""
    raw_taste = agreement.get("taste_comparison") or {}
    raw_rev = agreement.get("revision_summary") or {}
    extra_markets = agreement.get("extra_helper_markets") or []
    return {
        "split": agreement.get("split"),
        "protocol_mode": agreement.get("protocol_mode"),
        "paired_markets": int(agreement.get("paired_markets") or 0),
        "needs_tiebreak": int(agreement.get("needs_tiebreak") or 0),
        "resolved_tiebreaks": int(agreement.get("resolved_tiebreaks") or 0),
        "below_80_fields": list(agreement.get("below_80_fields") or []),
        "fields": list(agreement.get("fields") or []),
        "taste_comparison": {
            "mode": raw_taste.get("mode"),
            "owner_taste_cards": int(raw_taste.get("owner_taste_cards") or 0),
            "fields": list(raw_taste.get("fields") or []),
        },
        "revision_summary": {
            "cards_revised": int(raw_rev.get("cards_revised") or 0),
            "answers_changed": int(raw_rev.get("answers_changed") or 0),
            "flagged_unsure_count": int(raw_rev.get("flagged_unsure_count") or 0),
            "by_field": dict(raw_rev.get("by_field") or {}),
        },
        "extra_helper_market_count": len(extra_markets),
        "event_date_disagreements_total": int(agreement.get("event_date_disagreements_total") or 0),
        "event_date_unknown_disagreements": int(
            agreement.get("event_date_unknown_disagreements") or 0
        ),
    }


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

    Single-grader markets, lone tiebreak rows, tiebreak + single helper rows, and
    incomplete helper rows never produce resolved answers. Disagreements between
    two complete graders are withheld unless resolved by a tiebreak.
    """
    markets_by_id = {int(m["market_id"]): m for m in markets}
    complete_rows = [
        r
        for r in label_rows
        if isinstance(r, dict)
        and r.get("dataset_split") == split
        and _is_complete_fact_row(r, split=split)
    ]
    paired_ids = _paired_market_ids(complete_rows, split=split)
    # Never let a lone tiebreak or tiebreak + single helper count as an independent pair.
    paired_label_rows = [
        r
        for r in complete_rows
        if int(r["market_id"]) in paired_ids
        or str(r.get("role") or "").strip().lower() != "tiebreak"
    ]

    bundle = build_answer_key_bundle(markets_by_id, paired_label_rows, split=split)
    answer_rows = [r for r in bundle["rows"] if int(r["market_id"]) in paired_ids]
    withheld = list(bundle["withheld_fields"])
    public_agreement = _sanitize_agreement_for_public_scorecard(bundle["agreement"])

    if not answer_rows or all(not r.get("answers") for r in answer_rows):
        placeholder = build_unlabeled_scorecard(
            as_of=as_of,
            writer_rev=writer_rev,
            model=model,
            dataset=split,
        )
        placeholder["agreement"] = public_agreement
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
    scorecard["agreement"] = public_agreement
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
