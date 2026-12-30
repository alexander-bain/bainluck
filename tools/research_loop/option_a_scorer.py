"""Offline Wave 11 Option A scorer (standard library, Python 3.11+).

Run python tools/research_loop/option_a_scorer.py PACKAGE.zip ANSWERS.json
with the final, unchanged archive and a complete Classic export including its
sealed manifest. No network, extraction, submission, row output, or training.
The report describes current saved responses that may include edits. A revision
can retain both answer timestamps. The export cannot verify first responses
or blind eligibility. Earlier offers need independent evidence.

The primary comparison is the paired Great-rate difference on the selected
blocks. A control comparison uses only the blocks with a matched control.
Great-vs-Keep means Great / (Great + plain Keep) within an arm, and pairwise
ranking accuracy on just those two grades across the common pool. Other grades
stay in the primary denominator. Intervals assume independent blocks. They do
not account for selection into the deck or generalize to other graders.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

PACKAGE = "874929347d2330d9f3e4ac50a60d7b1ce6ab0b930e7b2ad7e36a1e0392a598df"
SEAL = "d40c8a982e46b0ccd6a1d31fef5cca312f4467f0160fba806ab4fcdda8c54bf3"
# Server-stamped freeze, outside the canonical manifest hash. See #14077.
FROZEN = "2026-12-23T16:53:05.984874+00:00"
# SHA-256 of the canonical sorted item keys after excluding the whole block
# containing the owner-waived rolling-volume observation. No market IDs.
POSITIVE_POOL = "634e9f78213fbfc8505f0ef3cd303a36d4e42adf531355a0af47c49b6ee2b9eb"
ARMS = ("challenger", "baseline", "matched_control")
GRADES = ("great", "keep", "fix", "dull", "drop")


class Refusal(ValueError):
    """Only fixed, non-identifying diagnostics may reach the terminal."""


def _check(ok: bool, reason: str) -> None:
    if not ok:
        raise Refusal(reason)


def _unique(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    _check(len(result) == len(pairs), "duplicate JSON field")
    return result


def _pin(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _time(value: str) -> datetime:
    _check(
        isinstance(value, str)
        and bool(
            re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])",
                value,
            )
        ),
        "an explicit timestamp and UTC offset are required",
    )
    return datetime.fromisoformat(value).astimezone(UTC)


def _verified_items(package: bytes, export: dict) -> dict:
    _check(hashlib.sha256(package).hexdigest() == PACKAGE, "unexpected package SHA-256")
    with ZipFile(BytesIO(package)) as z:
        expected = json.loads(
            z.read("private/seal_manifest.json"), object_pairs_hook=_unique
        )
        batch = json.loads(z.read("blind/batch.json"), object_pairs_hook=_unique)[
            "batch_id"
        ]
    _check(
        export["batch_id"] == batch and list(export["sealed_manifests"]) == [batch],
        "wrong batch or missing sealed manifest",
    )
    manifest = export["sealed_manifests"][batch]
    _check(
        manifest["manifest_sha256"] == expected.pop("manifest_sha256") == SEAL,
        "wrong seal",
    )
    _check(
        _pin({"batch_id": batch, **expected}) == SEAL
        and _pin(
            {
                k: manifest[k]
                for k in ("batch_id", "snapshot_id", "is_historical_backfill", "items")
            }
        )
        == SEAL,
        "manifest content mismatch",
    )
    _check(
        manifest["provenance_verified"] is True
        and manifest["is_historical_backfill"] is False,
        "unverified or historical manifest",
    )
    _check(
        _time(manifest["frozen_at"]) == _time(FROZEN),
        "freeze differs from seal receipt",
    )
    return expected["items"]


def _verified_answers(export: dict, items: dict) -> dict[str, str]:
    rows = export["rows"]
    _check(
        type(export["count"]) is int
        and export["count"] == len(rows) == len(items) == 50,
        "need exactly 50 completed Classic answers",
    )
    _check(
        export.get("arena_rows", []) == [] and export.get("arena_count", 0) == 0,
        "Arena overlap requires separate review",
    )
    grades = {}
    graders = set()
    for row in rows:
        key = row["item_key"]
        _check(
            row["set"] == export["batch_id"]
            and key == row["draft_id"]
            and key in items
            and key not in grades
            and items[key]["item_key"] == key,
            "missing, repeated or foreign item",
        )
        _check(row["provenance_verified"] is True, "unverified item")
        _check(row["answer"] in GRADES, "invalid whole-card grade")
        _check(
            bool(re.fullmatch(r"grader:[0-9a-f]{12}", row["grader_hash"])),
            "missing or invalid grader binding",
        )
        graders.add(row["grader_hash"])
        first = _time(row["first_answered_at"])
        _check(
            _time(FROZEN)
            < _time(row["first_shown_at"])
            <= first
            <= _time(row["answered_at"]),
            "freeze, first display or answer times are inconsistent",
        )
        grades[key] = row["answer"]
    _check(len(graders) == 1, "one grader per report")
    return grades


def _pools(items: dict) -> tuple[list[dict], list[dict]]:
    by_block = defaultdict(dict)
    for key, item in items.items():
        arm = item["arm"]
        block = by_block[item["frozen_scores"]["match_block"]]
        _check(arm in ARMS and arm not in block, "unexpected or duplicated arm")
        block[arm] = key
    blocks = list(by_block.values())
    _check(
        len(blocks) == 20
        and all(set(ARMS[:2]) <= b.keys() for b in blocks)
        and sum(ARMS[2] in b for b in blocks) == 10,
        "incomplete matched design",
    )
    for excluded in blocks:
        remaining = [b for b in blocks if b is not excluded]
        keys = sorted(key for b in remaining for key in b.values())
        if len(keys) == 47 and _pin(keys) == POSITIVE_POOL:
            return blocks, remaining
    raise Refusal("positive-volume sensitivity pool mismatch")


def _ratio(x: float, n: int) -> float | None:
    return x / n if n else None


def _lower(k: int, n: int, tail: float) -> float:
    """One-sided Clopper-Pearson lower bound by binomial tail inversion."""
    if not k:
        return 0.0
    lo, hi = 0.0, 1.0
    for _ in range(55):
        p = (lo + hi) / 2
        survival = sum(
            math.comb(n, j) * p**j * (1 - p) ** (n - j) for j in range(k, n + 1)
        )
        if survival < tail:
            lo = p
        else:
            hi = p
    return (lo + hi) / 2


def _interval(k: int, n: int, tail: float = 0.025) -> list[float] | None:
    if not n:
        return None
    return [_lower(k, n, tail), 1 - _lower(n - k, n, tail)]


def _paired(blocks: list[dict], grades: dict, left: str, right: str) -> dict:
    pairs = [
        (grades[b[left]], grades[b[right]]) for b in blocks if left in b and right in b
    ]
    n = len(pairs)
    wins = sum(a == "great" and b != "great" for a, b in pairs)
    losses = sum(a != "great" and b == "great" for a, b in pairs)
    d = wins + losses
    p = min(1.0, 2 * sum(math.comb(d, j) for j in range(min(wins, losses) + 1)) / 2**d)
    # Bonferroni simultaneous 97.5% binomial intervals on the mutually
    # exclusive block outcomes win and loss. No independence between arms
    # assumed. Conservative, with nonzero width even for all ties.
    w = _interval(wins, n, 0.0125)
    l = _interval(losses, n, 0.0125)
    return {
        "blocks": n,
        "wins": wins,
        "losses": losses,
        "ties": n - d,
        "great_rate_delta": (wins - losses) / n,
        "delta_ci95": [w[0] - l[1], w[1] - l[0]],
        "exact_sign_p_two_sided": p,
        "great_vs_keep": sum(a == "great" and b == "keep" for a, b in pairs),
        "keep_vs_great": sum(a == "keep" and b == "great" for a, b in pairs),
    }


def _arm(keys: list[str], grades: dict) -> dict:
    counts = Counter(grades[k] for k in keys)
    n = len(keys)
    g, k = counts["great"], counts["keep"]
    return {
        "n": n,
        "great": g,
        "plain_keep": k,
        "great_rate": g / n,
        "great_rate_ci95": _interval(g, n),
        "great_given_great_or_keep": _ratio(g, g + k),
        "great_given_great_or_keep_ci95": _interval(g, g + k),
    }


def _ranking(scores: dict, grades: dict) -> dict:
    great = [s for k, s in scores.items() if grades[k] == "great"]

    def auc(negatives):
        return _ratio(
            sum((x > y) + 0.5 * (x == y) for x in great for y in negatives),
            len(great) * len(negatives),
        )

    top = sorted(scores, key=lambda k: (-scores[k], k))[:20]
    return {
        "n": len(scores),
        "great_at_20": sum(grades[k] == "great" for k in top),
        "great_auc": auc([v for k, v in scores.items() if grades[k] != "great"]),
        "great_vs_keep_accuracy": auc(
            [v for k, v in scores.items() if grades[k] == "keep"]
        ),
    }


def _view(blocks: list[dict], items: dict, grades: dict) -> dict:
    return {
        "blocks": len(blocks),
        "arms": {
            arm: _arm([b[arm] for b in blocks if arm in b], grades) for arm in ARMS
        },
        "paired": {
            f"{a}_minus_{b}": _paired(blocks, grades, a, b)
            for a, b in ((ARMS[0], ARMS[1]), (ARMS[0], ARMS[2]), (ARMS[1], ARMS[2]))
        },
        "same_pool_ranking": {
            s: _ranking(
                {k: items[k]["frozen_scores"][s] for b in blocks for k in b.values()},
                grades,
            )
            for s in ("combination_rank_score", "max_component")
        },
    }


def score(package: bytes, answers: bytes) -> dict:
    """Return only aggregate results. Never echo a private row on failure."""
    try:
        export = json.loads(answers, object_pairs_hook=_unique)
        items = _verified_items(package, export)
        all_blocks, positive = _pools(items)
        grades = _verified_answers(export, items)
        return {
            "scope": (
                "Current saved responses may include edits. First responses and blind "
                "eligibility are unverified. Selected whole cards, one grader."
            ),
            "response_basis": "current_saved_responses",
            "may_include_edits": True,
            "first_responses_verified": False,
            "blind_eligibility_verified": False,
            "intervals": "95% Clopper-Pearson for rates. Paired differences use simultaneous exact bounds on wins and losses.",
            "primary_all": _view(all_blocks, items, grades),
            "sensitivity_positive_volume": _view(positive, items, grades),
        }
    except Refusal:
        raise
    except (KeyError, ValueError, OverflowError, TypeError, RecursionError):
        raise Refusal("malformed input or missing sealed fields") from None


def table(result: dict) -> str:
    """Paired and control denominators differ. Print each beside its estimate."""

    def pct(rate):
        return "n/a" if rate is None else f"{rate:.1%}"

    def interval(bounds):
        return f"[{pct(bounds[0])}, {pct(bounds[1])}]"

    def column(view):
        out = {"Blocks": str(view["blocks"])}
        for name, arm in view["arms"].items():
            label = name.replace("_", " ").capitalize()
            out[f"{label} Great (95% CI)"] = (
                f"{arm['great']}/{arm['n']} {pct(arm['great_rate'])} "
                f"{interval(arm['great_rate_ci95'])}"
            )
            out[f"{label} Keep | Great / (Great + Keep)"] = (
                f"{arm['plain_keep']} | {pct(arm['great_given_great_or_keep'])}"
            )
        for name, pair in view["paired"].items():
            label = name.replace("_minus_", " − ").replace("_", " ").capitalize()
            out[label] = (
                f"{pct(pair['great_rate_delta'])} {interval(pair['delta_ci95'])}"
            )
            out["  " + label + " W/L/T, p"] = (
                f"{pair['wins']}/{pair['losses']}/{pair['ties']}, {pair['exact_sign_p_two_sided']:.5g}"
            )
        for name, rank in view["same_pool_ranking"].items():
            out[name + " AUC | G vs K | G@20"] = (
                f"{pct(rank['great_auc'])} | {pct(rank['great_vs_keep_accuracy'])} | {rank['great_at_20']}/20"
            )
        return out

    primary = column(result["primary_all"])
    sensitivity = column(result["sensitivity_positive_volume"])
    rows = [
        result["scope"],
        f"{'Whole cards':<52}{'All blocks':<34}Positive-volume blocks",
    ]
    rows.extend(
        f"{label:<52}{value:<34}{sensitivity[label]}"
        for label, value in primary.items()
    )
    rows.extend(
        [
            result["intervals"],
            "Primary = challenger minus baseline. Matched controls are descriptive. W/L/T uses Great vs all other grades.",
        ]
    )
    return "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("answers", type=Path)
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print descriptive aggregate JSON for current saved responses",
    )
    args = parser.parse_args()
    try:
        report = score(args.package.read_bytes(), args.answers.read_bytes())
    except Refusal as exc:
        print(f"Cannot score — {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("Cannot read the supplied files", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
