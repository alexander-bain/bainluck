"""#12133 / #12108: grade the combined probability beside each source, honestly.

Extends calibration_population_integrity (ruling 002). Reads files only: no
database, no network, no fitting, no activation.

`blend_scorer` already replays `compute_aggregate_probability_tiered` from each
frozen source bag and scores the blend against every source on the same games
(`blend_vs_sources`). Three things it leaves to its reader, and this closes:

1. **Reliability floor.** Its buckets print a hit rate for every band, so a
   one-game band reads like calibration. Here a band with fewer than
   ``MIN_RELIABILITY_BIN_N`` forecasts keeps its counts and loses its rates
   (``UNDERPOWERED``), and a comparison with fewer than ``MIN_MATCHED_GAMES``
   matched games gets no verdict.
2. **Upstream failures refuse.** An exporter FAIL (or any failed packet), a
   scorer result other than a clean baseline replay, or a reconstruction
   agreement that did not PASS returns a refusal with no comparisons and a
   failing exit.
3. **Lookahead refusal, checked again at scoring time.** The exporter selects
   only readings captured at or before each horizon; nothing re-checks that on
   the frozen file. Here every row is re-checked, and one reading stamped after
   its horizon, or outcome truth (`final_result`) inside a pre-start bag,
   refuses the whole report.

Price basis is explicit (``PRICE_BASIS``): this population is the home-win
reading in force at each horizon. It is NOT the per-outcome
``COALESCE(calibration_probability, opening_probability)`` population that
`/calibration` grades, and the two are never pooled.

python -m scripts.evals.blend_replay_reliability \\
    --export replay.json --export-sha256 <digest> \\
    --receipt blend_receipt.json --output reliability.json
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.evals.blend_replay_export import instant

MIN_RELIABILITY_BIN_N = 50
MIN_MATCHED_GAMES = 50

# Readings that are the answer, not a forecast. Present before the horizon,
# they are leakage, whatever their stamp says.
OUTCOME_TRUTH_SOURCES: frozenset[str] = frozenset({"final_result"})

# The only scorer results whose comparisons may be read (blend_scorer.main):
# the baseline replayed cleanly, with or without a held candidate. Everything
# else, FAIL and UNKNOWN included, refuses: fail closed, never "report anyway".
UPSTREAM_PASSING_RESULTS: frozenset[str] = frozenset(
    {"BASELINE_REPLAY_ONLY", "CANDIDATE_EVALUATED_LICENCE_HELD"}
)


def upstream_refusal(export: dict, receipt: dict) -> str | None:
    """Why the exporter or scorer forbids reading comparisons, or None.

    Review of #16338 at 71ffdd7a4d: with both stages FAIL (one game's outcome
    unknown; zero reconstruction agreements) this still returned verdicts.
    """
    if export.get("result") == "FAIL" or export.get("failures"):
        return "REFUSED_UPSTREAM_EXPORT_FAIL"
    if receipt.get("result") not in UPSTREAM_PASSING_RESULTS:
        return f"REFUSED_UPSTREAM_SCORER_{receipt.get('result') or 'MISSING'}"
    if (receipt.get("reconstruction_agreement") or {}).get("result") != "PASS":
        return "REFUSED_UPSTREAM_RECONSTRUCTION_AGREEMENT"
    return None


PRICE_BASIS: dict[str, str] = {
    "blend": (
        "compute_aggregate_probability_tiered replayed from the row's frozen "
        "source bag (blend_scorer.replay)"
    ),
    "sources": "each source's home-win reading in that same bag, at the horizon",
    "outcome": "binary home win, known before export",
    "not_this_population": (
        "COALESCE(calibration_probability, opening_probability) per outcome, "
        "the /calibration basis; never pooled with this report"
    ),
}


def _reading_stamp(entry: Any) -> str | None:
    if isinstance(entry, dict):
        stamp = entry.get("updated_at")
        return stamp if isinstance(stamp, str) and stamp else None
    return None


def lookahead_violations(row: dict) -> list[str]:
    """Reasons this row knows something it could not have known at ``at``.

    Empty means clean. A stamp that cannot be parsed is itself a violation:
    an unprovable clock is not a clean one.
    """
    reasons: list[str] = []
    try:
        at = instant(row["at"])
        start = instant(row["start"])
    except (KeyError, TypeError, ValueError):
        return ["unreadable_horizon"]
    if at > start:
        reasons.append("horizon_after_start")

    clock_field = "recorded_at" if row.get("kind") == "served" else "reconstructed_at"
    clock = row.get(clock_field)
    if clock is not None:
        try:
            if instant(clock) > at:
                reasons.append(f"{clock_field}_after_horizon")
        except (TypeError, ValueError):
            reasons.append(f"unreadable_{clock_field}")

    bag = row.get("sources")
    if isinstance(bag, dict):
        for name in sorted(bag):
            if name in OUTCOME_TRUTH_SOURCES:
                reasons.append(f"outcome_truth_in_bag:{name}")
                continue
            stamp = _reading_stamp(bag[name])
            if stamp is None:
                continue
            try:
                if instant(stamp) > at:
                    reasons.append(f"reading_after_horizon:{name}")
            except (TypeError, ValueError):
                reasons.append(f"unreadable_reading_clock:{name}")

    clocks = row.get("source_clocks")
    if isinstance(clocks, dict):
        for name in sorted(clocks):
            stamp = clocks[name]
            if not isinstance(stamp, str) or not stamp:
                continue
            try:
                if instant(stamp) > at:
                    reasons.append(f"source_clock_after_horizon:{name}")
            except (TypeError, ValueError):
                reasons.append(f"unreadable_source_clock:{name}")
    return reasons


def audit_lookahead(export: dict) -> dict:
    """Every row re-checked; counts only (no ids leave this function)."""
    by_reason: Counter = Counter()
    violating = 0
    rows = export.get("rows") or []
    for row in rows:
        reasons = lookahead_violations(row)
        if reasons:
            violating += 1
            by_reason.update(r.split(":", 1)[0] for r in reasons)
    return {
        "rows_checked": len(rows),
        "violating_rows": violating,
        "by_reason": dict(sorted(by_reason.items())),
        "result": (
            "CLEAN" if rows and not violating else ("EMPTY" if not rows else "LEAK")
        ),
    }


def floor_buckets(
    buckets: list[dict], min_n: int = MIN_RELIABILITY_BIN_N
) -> list[dict]:
    """Counts always; rates only where the band has ``min_n`` forecasts."""
    out = []
    for bucket in buckets:
        cell = dict(bucket)
        if int(cell.get("n", 0)) >= min_n:
            cell["status"] = "REPORTABLE"
        else:
            cell["status"] = "UNDERPOWERED"
            cell["actual"] = None
            cell["avg_prob"] = None
        out.append(cell)
    return out


def _floor_block(block: dict, min_bin_n: int) -> dict:
    out = dict(block)
    buckets = floor_buckets(block.get("buckets") or [], min_bin_n)
    out["buckets"] = buckets
    out["reportable_bins"] = sum(1 for b in buckets if b["status"] == "REPORTABLE")
    out["underpowered_bins"] = len(buckets) - out["reportable_bins"]
    return out


def comparison_verdict(entry: dict, min_games: int = MIN_MATCHED_GAMES) -> str:
    """Blend vs one source on matched games, by the paired log-loss interval.

    Lower log loss is better, and the delta is blend minus source, so an
    interval wholly below zero means the blend was better on these games.
    """
    if int(entry.get("n_games", 0)) < min_games:
        return "UNDERPOWERED"
    bounds = (entry.get("interval95") or {}).get("bounds") or {}
    interval = bounds.get("log_loss")
    if not interval or len(interval) != 2:
        return "CANNOT_TELL"
    low, high = interval
    if high < 0:
        return "BLEND_BETTER"
    if low > 0:
        return "SOURCE_BETTER"
    return "CANNOT_TELL"


def floor_blend_vs_sources(
    blend_vs_sources: dict,
    *,
    min_bin_n: int = MIN_RELIABILITY_BIN_N,
    min_games: int = MIN_MATCHED_GAMES,
) -> dict:
    """`blend_scorer.score_blend_vs_sources` output, floored. Input untouched."""
    src = copy.deepcopy(blend_vs_sources)
    per_source = []
    for entry in src.get("per_source_matched") or []:
        entry["blend"] = _floor_block(entry.get("blend") or {}, min_bin_n)
        entry["source_metrics"] = _floor_block(
            entry.get("source_metrics") or {}, min_bin_n
        )
        entry["verdict"] = comparison_verdict(entry, min_games)
        per_source.append(entry)
    common = []
    for entry in src.get("common_source_sets") or []:
        entry["blend"] = _floor_block(entry.get("blend") or {}, min_bin_n)
        entry["by_source"] = {
            name: _floor_block(block, min_bin_n)
            for name, block in (entry.get("by_source") or {}).items()
        }
        entry["verdict"] = (
            "UNDERPOWERED"
            if int(entry.get("n_games", 0)) < min_games
            else "DESCRIPTIVE"
        )
        common.append(entry)
    return {"per_source_matched": per_source, "common_source_sets": common}


def reliability_report(
    export: dict,
    receipt: dict,
    *,
    min_bin_n: int = MIN_RELIABILITY_BIN_N,
    min_games: int = MIN_MATCHED_GAMES,
) -> dict:
    """Lookahead audit of the export plus the floored blend-vs-source report."""
    if min_bin_n < 1 or min_games < 1:
        raise ValueError("floors must be positive")
    lookahead = audit_lookahead(export)
    base = {
        "price_basis": PRICE_BASIS,
        "min_bin_n": min_bin_n,
        "min_matched_games": min_games,
        "lookahead": lookahead,
        "scorer_result": receipt.get("result"),
        "activation": "NONE",
    }
    upstream = upstream_refusal(export, receipt)
    if upstream:
        return {**base, "result": upstream}
    if lookahead["result"] != "CLEAN":
        return {**base, "result": f"REFUSED_{lookahead['result']}"}
    if "blend_vs_sources" not in receipt:
        return {**base, "result": "REFUSED_NO_BLEND_VS_SOURCES"}
    floored = floor_blend_vs_sources(
        receipt["blend_vs_sources"], min_bin_n=min_bin_n, min_games=min_games
    )
    verdicts = Counter(e["verdict"] for e in floored["per_source_matched"])
    return {
        **base,
        "result": "REPORTED" if verdicts else "EMPTY",
        "verdict_counts": dict(sorted(verdicts.items())),
        "blend_vs_sources": floored,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--export-sha256", required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-bin-n", type=int, default=MIN_RELIABILITY_BIN_N)
    parser.add_argument("--min-games", type=int, default=MIN_MATCHED_GAMES)
    args = parser.parse_args()

    raw = args.export.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != args.export_sha256:
        parser.error("export SHA-256 does not match the frozen export")
    receipt_raw = args.receipt.read_bytes()
    receipt = json.loads(receipt_raw)
    if receipt.get("input_sha256") != actual:
        parser.error("receipt was not scored from this export")

    report = reliability_report(
        json.loads(raw), receipt, min_bin_n=args.min_bin_n, min_games=args.min_games
    )
    report = {
        "export_sha256": actual,
        "receipt_sha256": hashlib.sha256(receipt_raw).hexdigest(),
        "implementation_sha256": hashlib.sha256(
            Path(__file__).read_bytes()
        ).hexdigest(),
        **report,
    }
    # Immutable receipt, like blend_scorer: never overwrite an earlier attempt.
    with args.output.open("x") as output:
        output.write(json.dumps(report, allow_nan=False, sort_keys=True) + "\n")
    print(json.dumps({"output": str(args.output), "result": report["result"]}))
    return 0 if report["result"] in {"REPORTED", "EMPTY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
