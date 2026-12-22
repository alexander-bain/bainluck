"""Aggregate-only integrity checks for a pre-offer offline export.

Use python -m tools.research_loop.power_and_ipw --self-audit for the planted
suite. Add --snapshot-sha256 with the independently retained pre-offer pin
and pipe a single JSON export on stdin to check that export too. No DB access.
self_fixture() documents the format. Membership keys are hex identity_digest
values from story_membership. Include all identity digests from atomization
and the unshortened semantic subjects. Include both sides of every applicable
offer, even when unanswered. Input completeness and pin timing require an
independent source. A self-generated pin cannot establish either.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import defaultdict

from .schema import sha256_json
from .split_guard import subject_keys


def _text(v):
    if not isinstance(v, str) or not v.strip():
        raise ValueError("missing identity")
    return v


def _digest(v):
    if len(_text(v)) != 64 or any(c not in "0123456789abcdef" for c in v):
        raise ValueError("bad digest")
    return v


def _rows(rows, key):
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("invalid records")
    index = {_text(r[key]): r for r in rows}
    if len(index) != len(rows):
        raise ValueError("ambiguous records")
    return dict(sorted(index.items()))


def _canonical(data):
    schema = {
        "market_atoms": "key",
        "story_membership": "identity_digest",
        "offers": "offer",
        "forecasts": "key",
    }
    if set(data) != set(schema):
        raise ValueError("incomplete export")
    return {field: _rows(data[field], key) for field, key in schema.items()}


def commitment(data):
    """Freeze before grading. Ignore row order, preserve member and display order."""
    return sha256_json(_canonical(data))


def _subjects(values):
    keys = set()
    for value in values:
        tags = subject_keys(_text(value))
        if not tags or "unknown" in tags:
            raise ValueError("unknown alias")
        keys.update(sha256_json(["alias", t]) for t in tags)
    return keys


def audit(data, expected, *, minimum_links=504):
    rows = _canonical(data)
    if sha256_json(rows) != _digest(expected):
        raise ValueError("snapshot changed")
    parent = {}
    held = set()
    folds = defaultdict(set)

    def root(s):
        _text(s)
        parent.setdefault(s, s)
        while s != parent[s]:
            parent[s] = parent[parent[s]]
            s = parent[s]
        return s

    def join(a, b):
        x, y = root(a), root(b)
        parent[max(x, y)] = min(x, y)

    def register(row):
        story = _text(row["story"])
        root(story)
        if type(row["sealed"]) is not bool or type(row["fold"]) is not int:
            raise ValueError("unresolved split")
        if row["sealed"] or row["fold"] not in range(5):
            held.add(story)
        else:
            folds[story].add(row["fold"])
        return story

    links = {}
    registry = rows["story_membership"]
    for identity, row in registry.items():
        links[_digest(identity)] = register(row)
    secondary = set()
    atoms = rows["market_atoms"]
    for k, row in atoms.items():
        story = register(row)
        if type(row["active_game"]) is not bool or row["active_game"]:
            held.add(story)
        if not isinstance(row["identities"], list) or not isinstance(
            row["secondary"], list
        ):
            raise TypeError("malformed links")
        identity = sha256_json(["atom", k])
        required = {identity, *(_digest(d) for d in row["identities"])}
        if not required <= registry.keys():
            raise ValueError("missing supplied membership")
        subjects = _subjects([row["primary"]])
        others = _subjects(row["secondary"])
        for alias in others:
            if alias in registry:
                secondary.add((k, alias, registry[alias]["story"]))
        marks = required | subjects | others
        for tag in sorted(marks):
            join(story, links.setdefault(tag, story))
    if len(secondary) < minimum_links:
        raise ValueError("insufficient secondary coverage")
    if any(root(atoms[k]["story"]) != root(previous) for k, _, previous in secondary):
        raise ValueError("broken secondary closure")
    blocked = {root(s) for s in held}
    fold_sets = defaultdict(set)
    for s, fs in folds.items():
        fold_sets[root(s)].update(fs)
    blocked.update(s for s, fs in fold_sets.items() if len(fs) != 1)
    versions = set()
    unanswered = 0
    for row in rows["offers"].values():
        versions.add(_text(row["version"]))
        if type(row["answered"]) is not bool:
            raise ValueError("unresolved offer")
        unanswered += not row["answered"]
        stories = row["stories"]
        if (
            not isinstance(stories, list)
            or not stories
            or not all(s in parent for s in stories)
        ):
            raise ValueError("unknown offer member")
        blocked.update(root(s) for s in stories)
    if not {"w7", "w7b"} <= versions or not unanswered:
        raise ValueError("unproven offer history")
    occupied = set()
    forecasts = rows["forecasts"]
    if not forecasts:
        raise ValueError("empty forecast set")
    for record in forecasts.values():
        _digest(record["display_hash"])
        if not all(
            type(record[f]) in (float, int) and 0 <= record[f] <= 1
            for f in ("max_e1", "residual")
        ):
            raise ValueError("invalid forecast")
        members = record["members"]
        if (
            not isinstance(members, list)
            or not 1 <= len(members) <= 2
            or len(set(members)) != len(members)
        ):
            raise ValueError("invalid card")
        components = {root(atoms[k]["story"]) for k in members}
        if len(components) != len(members) or components & (blocked | occupied):
            raise ValueError("contamination")
        occupied.update(components)
    return {
        "secondary_links": len(secondary),
        "cards": len(forecasts),
        "versions": len(versions),
        "unanswered": unanswered,
        "forecast_sha256": sha256_json(forecasts),
        "snapshot_sha256": expected,
    }


def self_fixture():
    data = {k: [] for k in ("market_atoms", "story_membership", "offers", "forecasts")}
    for i in range(540):
        story = f"s{i}"
        key = f"m{i}"
        base = {"story": story, "sealed": False, "fold": i % 5}
        data["market_atoms"].append(
            {
                **base,
                "key": key,
                "primary": f"x{i}",
                "identities": [],
                "secondary": [f"t{i}"] if i < 504 else [],
                "active_game": False,
            }
        )
        data["story_membership"].append(
            {**base, "identity_digest": sha256_json(["atom", key])}
        )
        if i < 504:
            data["story_membership"].append(
                {
                    **base,
                    "identity_digest": sha256_json(["alias", f"t{i}"]),
                    "story": f"legacy{i}",
                    "sealed": i == 3,
                }
            )
    for i, v in enumerate(("w7", "w7b", "other")):
        data["offers"].append(
            {
                "offer": str(i),
                "version": v,
                "stories": [f"legacy{i}"],
                "answered": i != 2,
            }
        )
    for i in (504, 506):
        data["forecasts"].append(
            {
                "key": str(i),
                "members": [f"m{i}", f"m{i + 1}"],
                "control": False,
                "max_e1": 0.2,
                "residual": 0.3,
                "display_hash": sha256_json(["synthetic", i]),
            }
        )
    return data


def self_audit():
    data = self_fixture()
    pin = commitment(data)
    result = audit(data, pin)
    if audit({k: list(reversed(v)) for k, v in data.items()}, pin) != result:
        raise ValueError("order-dependent")

    def reject(bad, expected=None):
        try:
            audit(bad, expected or commitment(bad))
        except ValueError:
            return
        raise ValueError("mutation escaped")

    # Repin deliberate eligibility violations so a digest mismatch cannot hide a faulty guard.
    for i in range(4):
        for side in range(2):
            bad = copy.deepcopy(data)
            bad["forecasts"][0]["members"][side] = f"m{i}"
            reject(bad)
    bad = copy.deepcopy(data)
    bad["story_membership"].pop(1)
    reject(bad)
    bad = copy.deepcopy(data)
    bad["forecasts"][0]["residual"] = 0.4
    reject(bad, pin)
    bad = copy.deepcopy(data)
    bad["market_atoms"][534]["secondary"] = ["x504"]
    bad["forecasts"][0]["members"][1] = "m534"
    reject(bad)
    bad = copy.deepcopy(data)
    bad["market_atoms"][504]["identities"].append(
        sha256_json(["venue", ["synthetic", "old"]])
    )
    reject(bad)
    return {**result, "mutations_rejected": 12, "synthetic": True}


def _unique(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("duplicate field")
    return d


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-audit", required=True, action="store_true")
    parser.add_argument("--snapshot-sha256")
    args = parser.parse_args()
    report = {"fixture": self_audit()}
    if args.snapshot_sha256 is not None:
        try:
            snapshot = json.load(sys.stdin, object_pairs_hook=_unique)
            report["export"] = audit(snapshot, args.snapshot_sha256)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            parser.error("offline verification failed")
    print(json.dumps(report, sort_keys=True))
