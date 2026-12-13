"""Apply private source decisions to complete candidates before any selection.

The trusted producer independently matches claims and supplies signed-off data.
The local digest binds a decision to its input, it does not authenticate a grader.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import re

from .originals import digest, instant
from .originals_shelves import tokens

# A failure applies to the calculation, even if the join or surface changes.
# The flattened registry cannot substantiate heights or identify schools reliably.
# Two more formats used a disputed birth record. New evidence alone cannot
# reopen a failed format. Require a new review of the method first.
_HELD_PROPERTIES = frozenset({"height_cm", "educated_at"})
_HELD_KINDS = frozenset({"birthday.birthday.birth_year", "lineup.common_birth_year"})


def _check_proof(fact: dict, proof: dict, at: datetime) -> None:
    if not isinstance(proof, dict) or set(proof) != {
        "entity",
        "property",
        "revision",
        "modified",
        "read",
        "sha256",
        "citation",
    }:
        raise ValueError("invalid source proof")
    modified, seen = instant(proof["modified"]), instant(proof["read"])
    if not (
        proof["entity"] == fact["entity"]
        and proof["property"] == fact["source"].rsplit("#", 1)[-1]
        and type(proof["revision"]) is int
        and proof["revision"] > 0
        and modified
        and seen
        and modified <= at
        and modified <= seen
        and isinstance(proof["sha256"], str)
        and re.fullmatch("[a-f0-9]{64}", proof["sha256"])
        and isinstance(proof["citation"], str)
        and re.fullmatch("[a-f0-9]{40}", proof["citation"])
    ):
        raise ValueError("invalid source proof")


def screen(
    pool: list[dict], at: datetime, checks: dict | None
) -> tuple[list[dict], dict]:
    """Never infer an answer by dropping unsupported members from a calculation."""
    batch = digest(pool)
    claims = {}
    blocked = set()
    rejected = set(_HELD_KINDS)
    if checks is not None:
        if (
            not isinstance(checks, dict)
            or set(checks) != {"batch", "claims", "blocked", "rejected"}
            or checks["batch"] != batch
            or not isinstance(checks["claims"], dict)
        ):
            raise ValueError("invalid source batch")
        for name, target, allowed in (
            ("blocked", blocked, {key for r in pool for key in tokens(r)}),
            ("rejected", rejected, {r["kind"] for r in pool}),
        ):
            values = checks[name]
            if (
                not isinstance(values, list)
                or any(type(k) is not str or k not in allowed for k in values)
                or len(values) != len(set(values))
            ):
                raise ValueError("invalid source restriction")
            target.update(values)
        claims = checks["claims"]

    holds = Counter()
    proofs = {}
    kept = []
    for row in pool:
        evidence = []
        for fact in row["facts"]:
            stamp = digest(fact)
            if stamp in claims:
                if stamp not in proofs:
                    _check_proof(fact, claims[stamp], at)
                    proofs[stamp] = claims[stamp]
                evidence.append(dict(fact, proof=proofs[stamp]))
        if row["kind"] in rejected:
            holds["rejected kind"] += 1
        elif any(f["property"] in _HELD_PROPERTIES for f in row["facts"]):
            holds["held property"] += 1
        elif not blocked.isdisjoint(tokens(row)):
            holds["disputed source or identity"] += 1
        elif len(evidence) != len(row["facts"]):
            holds["missing cited evidence"] += 1
        else:
            kept.append(dict(row, facts=evidence))
    if proofs.keys() != claims.keys():
        raise ValueError("unknown claim in source review")
    return kept, {
        "batch": batch,
        "checks": digest(checks) if checks is not None else None,
        "before": len(pool),
        "removed": dict(holds),
        "remaining": len(kept),
    }
