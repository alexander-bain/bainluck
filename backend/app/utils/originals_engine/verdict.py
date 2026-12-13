"""Count independently returned checks against a frozen private batch.

The caller authenticates graders and holds the original assignment digest outside
the ballot. This module neither reads a reviewer identity nor authorizes release.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import re
from .originals import digest


def _index(rows):
    result = {}
    for row in rows:
        key = row["id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("empty or repeated assignment")
        result[key] = row
    return result


def _choice(x, options):
    if type(x) is not str or x not in options:
        raise ValueError("invalid decision")
    return x


def review(pool: list[dict], sheet: dict, pinned: str, returned: dict) -> dict:
    """Count only independently distinguished calculations.

    A numeric review names its calculation in ``method``. That identifier
    belongs to the independent reviewer, never the generator or the plan.
    Existing ballots without it still show direct failures and raw votes,
    but cannot substantiate the number of distinct calculations. These
    checks alone cannot establish how the ideas were discovered.
    """
    sections = {"links", "numbers", "originals", "sets", "days"}
    if set(sheet) != sections or set(returned) - sections:
        raise ValueError("unknown or missing section")
    candidates = _index(pool)
    kinds = Counter(x["kind"] for x in pool)
    if not candidates or not all(kinds) or digest([pool, sheet]) != pinned:
        raise ValueError("batch digest mismatch")
    assignments = set()

    def pairs(name):
        expected = _index(sheet[name])
        got = _index(returned.get(name, []))
        if got.keys() - expected.keys() or assignments.intersection(expected):
            raise ValueError("foreign or reused assignment")
        assignments.update(expected)
        return [(row, got.get(k)) for k, row in expected.items()]

    sample = pairs("links")
    total = right = wrong = attempted = unanswered = 0
    refs = set()
    for row, vote in sample:
        ref = row["ref"]
        if ref in refs or not ref:
            raise ValueError("bad sampled reference")
        refs.add(ref)
        link = row["subject"]
        if link is not None and (not isinstance(link, str) or not link):
            raise ValueError("bad proposed link")
        if type(row["no_subject"]) is not bool or link and row["no_subject"]:
            raise ValueError("incompatible link decision")
        if vote is None:
            continue
        total += 1
        actual = _choice(vote["decision"], ("one", "none", "unknown"))
        q = vote.get("subject_id")
        if (
            actual == "one"
            and (type(q) is not str or not q)
            or actual != "one"
            and q is not None
        ):
            raise ValueError("bad independent identity")
        if link:
            attempted += 1
        if actual == "unknown":
            unanswered += 1
        elif link:
            if q == link:
                right += 1
            else:
                wrong += 1
        elif actual == "none" and row["no_subject"]:
            right += 1
    identity = {
        "asked": len(sample),
        "answered": total,
        "correct": right,
        "wrong_links": wrong,
        "attempted": attempted,
        "unknown": unanswered,
        "within_link_error_rate": attempted > 0 and 100 * wrong <= 2 * attempted,
        "passed": total == len(sample) == 500
        and not unanswered
        and right >= 450
        and wrong <= 10,
    }

    checks = pairs("numbers")
    count = Counter()
    sampled = set()
    rejected = set()
    held = set()
    methods: dict[str, str] = {}
    variants: dict[str, set[str]] = defaultdict(set)
    ungrouped = set()
    for row, vote in checks:
        key = row["candidate"]
        if key not in candidates or key in sampled:
            raise ValueError("bad sample")
        sampled.add(key)
        item = candidates[key]
        kind = item["kind"]
        if vote is None:
            held.add(kind)
            continue
        count[kind] += 1
        status = _choice(vote["status"], ("verified", "unsupported", "unknown"))
        method = vote.get("method")
        if method is None:
            ungrouped.add(kind)
            held.add(kind)
        else:
            if type(method) is not str or not re.fullmatch(
                "[a-z][a-z0-9_]{0,95}", method
            ):
                raise ValueError("invalid calculation name")
            if methods.setdefault(kind, method) != method:
                raise ValueError("inconsistent grouping for one kind")
            variants[method].add(kind)
        if status == "unknown":
            held.add(kind)
        elif status == "unsupported":
            rejected.add(kind)
        else:
            if type(vote.get("answer")) is not str or not vote["answer"].strip():
                raise ValueError("missing independent number")
            if vote["answer"] != item["number"]:
                rejected.add(kind)
    held.update(kinds.keys() - count.keys())
    # Never use a verified variant to rescue a failed or unfinished one.
    # An unassigned label might be another variant of a failed calculation.
    # With a failure we cannot classify at all, no other result is safe.
    unmapped = kinds.keys() - methods.keys()
    if rejected & unmapped:
        held.update(kinds)
    failed = set()
    pending = set()
    for method, group in variants.items():
        if rejected & group:
            rejected.update(group)
            failed.add(method)
        elif held & group:
            held.update(group)
            pending.add(method)
    held -= rejected
    passed = kinds.keys() - held - rejected
    arithmetic = {
        "asked": len(checks),
        "answered": sum(count.values()),
        "rejected": sorted(rejected),
        "pending": sorted(held),
        "rejected_candidates": sum(kinds[k] for k in rejected),
        "eligible_candidates": sum(kinds[k] for k in passed),
        "eligible_kinds": len(passed),
        "eligible_methods": len(variants.keys() - failed - pending),
        "rejected_methods": sorted(failed),
        "pending_methods": sorted(pending),
        "unclassified_kinds": sorted(unmapped | ungrouped),
        "grouping_digest": digest(methods),
        "all_checked": not held and not rejected,
    }

    panels = {}
    for name, required in (("originals", 1000), ("sets", 50), ("days", 7)):
        deck = pairs(name)
        seen = set()
        answered = preferred = would_run = qualified = ties = 0
        for row, vote in deck:
            side = _choice(row["engine"], ("A", "B"))
            key = row["candidate"]
            if (
                type(key) is not str
                or not key
                or key in seen
                or name == "originals"
                and key not in candidates
            ):
                raise ValueError("bad candidate in comparison")
            seen.add(key)
            if vote is None:
                continue
            answer = _choice(vote["prefer"], ("A", "B", "tie", "neither"))
            if any(type(vote.get("run_" + k)) is not bool for k in "AB"):
                raise ValueError("two run votes required")
            answered += 1
            preferred += answer == side
            ties += answer in ("neither", "tie")
            if vote["run_" + side]:
                would_run += 1
                if name == "originals" and candidates[key]["kind"] in passed:
                    qualified += 1
        panels[name] = {
            "asked": len(deck),
            "answered": answered,
            "preferred": preferred,
            "ties_or_neither": ties,
            "would_run": would_run,
            "qualified_originals": qualified,
            "passed": answered == len(deck)
            and answered >= required
            and 5 * preferred >= 3 * answered
            and (name != "originals" or qualified >= 1000),
        }
    meets = bool(
        identity["passed"]
        and arithmetic["all_checked"]
        and arithmetic["eligible_candidates"] >= 10000
        and arithmetic["eligible_methods"] >= 50
        and all(panel["passed"] for panel in panels.values())
    )
    return {
        "digest": pinned,
        "identities": identity,
        "arithmetic": arithmetic,
        "preferences": panels,
        "meets_checks": meets,
        "publish": False,
    }
