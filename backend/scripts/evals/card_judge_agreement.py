"""Count five-way agreement for the guess_card_quality comparison (#14083).

From backend, run python3 -m scripts.evals.card_judge_agreement BALLOT SHA256 OWNER.
Use the SHA-256 the independent grader locked before the grades were opened.
Both private files are JSON lists of {"key": ..., "grade": ...}. A repeated
card uses the same key with a distinct @1, @2, ... occurrence suffix on both
sides. Repeated observations count separately but stay together for uncertainty.
The table uses owner rows and judge columns. No input identifiers leave the job.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.evals.cohort_sweep import _cluster_ratio_ci, wilson_interval

GRADES = ("great", "keep", "fix", "drop", "dull")
USE = frozenset(("great", "keep"))


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Repeated field")
    return fields


def _read(raw: bytes) -> dict[str, str]:
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing rows")
    grades = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"key", "grade"}:
            raise ValueError("Unexpected fields")
        key, grade = row["key"], row["grade"]
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[^@\s]+(?:@[1-9][0-9]*)?", key)
            or key in grades
            or grade not in GRADES
        ):
            raise ValueError("Invalid ballot")
        grades[key] = grade
    return grades


def compare(ballot: Path, digest: str, owner: Path) -> dict[str, Any]:
    raw = ballot.read_bytes()
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not hmac.compare_digest(
        hashlib.sha256(raw).hexdigest(), digest
    ):
        raise ValueError("Ballot lock mismatch")
    judge = _read(raw)
    reference = _read(owner.read_bytes())
    if judge.keys() != reference.keys():
        raise ValueError("Unpaired ballots")

    matrix = [[0] * len(GRADES) for _ in GRADES]
    use_matches = 0
    counts: Counter[str] = Counter()
    exact: Counter[str] = Counter()
    for key, expected in reference.items():
        choice = judge[key]
        matrix[GRADES.index(expected)][GRADES.index(choice)] += 1
        use_matches += (choice in USE) == (expected in USE)
        card = key.partition("@")[0]
        counts[card] += 1
        exact[card] += choice == expected

    matches = sum(exact.values())
    n = len(reference)
    method = "Wilson"
    interval = wilson_interval(matches, n)
    if len(counts) < n:
        method = "card cluster bootstrap"
        interval = _cluster_ratio_ci([(exact[k], counts[k]) for k in sorted(counts)])
    return {
        "n": n,
        "distinct_cards": len(counts),
        "exact": matches,
        "exact_95_interval": interval,
        "interval_method": method,
        "use_or_not": use_matches,
        "order": GRADES,
        "owner_rows_judge_columns": matrix,
    }


def main(args: list[str]) -> int:
    if len(args) != 3:
        print(
            "Expected a locked ballot, its SHA-256 and a reference file.",
            file=sys.stderr,
        )
        return 2
    try:
        report = compare(Path(args[0]), args[1], Path(args[2]))
    except (OSError, ValueError, RecursionError):
        print("Comparison refused. Check lock, keys and grades.", file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
