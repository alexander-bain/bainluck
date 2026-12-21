"""Offline archive preference rehearsal. Never stage, score or authorize an offer.

A save export cannot enumerate missed or superseded displays. Start from an
independently reconciled inventory of frozen versions. Verify each version
against its own original catalog, including versions with no accepted saves.
Only the explicit approved revision for a day may contribute preferences.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .schema import sha256_json
from .split_guard import subject_keys

_PT = ZoneInfo("America/Los_Angeles")


def _require(ok):
    if not ok:
        raise ValueError("Unverified archive practice history")


def _instant(text):
    stamp = datetime.fromisoformat(text)
    _require(stamp.utcoffset() is not None)
    return stamp.astimezone(UTC)


def _version(cycle, record, owner, before):
    from app.services import fun_choices as service

    opened = _instant(record["opened_at"])
    manifest = record["manifest"]
    day = opened.astimezone(_PT).date().isoformat()
    _require(record["grader"] == owner and opened < before and day == manifest["day"])
    originals = cycle.n.markets(record["members"])
    _require({k: m.title for k, m in originals.items()} == manifest["titles"])
    candidates = [
        cycle.fun_choices.Market(k, m.title, "", "") for k, m in originals.items()
    ]
    choices = service._restore(day, candidates, manifest)
    _require(choices)
    # Restore alone allows an internally valid prefix and unused catalog rows.
    replay = service.DailyDeck(day, {}, choices, []).manifest()
    _require(sha256_json(replay) == sha256_json(manifest))
    return day, opened, originals


def _history(cycle, owner, now, review, versions, saves, training):
    """The trusted review is separate from both the application export and versions."""
    _require(
        review["complete"] is True
        and review["grader"] == owner
        and _instant(review["through"]) == now
        and versions
    )
    pins = review["versions"]
    _require(len(pins) == len(versions) == len(set(pins)))
    seen, times, approved, offered = set(), set(), {}, []
    for record in versions:
        pin = sha256_json(record)
        _require(pin in pins and pin not in seen)
        seen.add(pin)
        day, opened, originals = _version(cycle, record, owner, now)
        _require(opened not in times)
        times.add(opened)
        offered.extend(originals.values())
        if review["accepted"].get(day) == pin:
            approved[day] = (
                opened,
                pin,
                originals,
                {r["key"]: r for r in record["manifest"]["rows"]},
            )
    _require(set(approved) == set(review["accepted"]))
    # A withdrawn revision counts for exposure even if a newer one replaced
    # it before the grader answered. Only confirmed saves enter the fit.
    ordered = sorted(saves, key=lambda r: (_instant(r["time"]), r["row_id"]))
    _require(sha256_json(ordered) == review["saves_sha256"])
    rows, ids, items = [], set(), set()
    for save in ordered:
        key, ident, at = save["item_key"], save["row_id"], _instant(save["time"])
        day = at.astimezone(_PT).date().isoformat()
        _require(day in approved and save["grader"] == owner)
        opened, pin, originals, by_key = approved[day]
        _require(
            type(ident) is int
            and ident > 0
            and ident not in ids
            and key in by_key
            and key not in items
            and opened <= at < now
            and save["version"] == pin
            and save["surface"] == cycle.fun_choices.SURFACE
        )
        ids.add(ident)
        items.add(key)
        evidence = {k: v for k, v in by_key[key].items() if k not in {"key", "prompts"}}
        _require(sha256_json(save["evidence"]) == sha256_json(evidence))
        for member in evidence["left_keys"] + evidence["right_keys"]:
            _require(training[member].title == originals[member].title)
        rows.append(
            {
                **evidence,
                "item_key": key,
                "answer": cycle.fun_choices.DECODE[save["raw_grade"]],
                "time": save["time"],
            }
        )
    return offered, rows


def _blocked(cycle, offered, pool, equivalents):
    """Close exposure over the original and current versions of each identity."""
    edges = defaultdict(set)
    for market in [*offered, *pool]:
        key = ("key", market.key)
        subjects = subject_keys(cycle.r._subject_key(market.subject)) | subject_keys(
            market.subject
        )
        title = cycle.r.normalized(cycle.r._visible_text(market.title))
        _require(
            title
            and subjects
            and subjects.isdisjoint({"unknown", "unverified", "none", "na"})
        )
        links = [("title", title), *(("subject", s) for s in subjects)]
        if market.family:
            links.append(("family", market.family))
        for other in links:
            edges[key].add(other)
            edges[other].add(key)
    for a, b in equivalents:
        left, right = ("key", a), ("key", b)
        _require(left in edges and right in edges and left != right)
        edges[left].add(right)
        edges[right].add(left)
    pending = [("key", m.key) for m in offered]
    visited = set()
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            pending.extend(edges[node] - visited)
    return {value for kind, value in visited if kind == "key"}


def _inputs_sha256(packet: dict, incumbent: dict) -> str:
    # Bind the complete training population, exclusions, candidate slate, day
    # and prior model. Comparison evidence has its own raw export digest.
    return sha256_json(
        [incumbent, {k: v for k, v in packet.items() if k != "comparisons"}]
    )


def replay(
    cycle,
    packet: dict,
    incumbent: dict,
    now: datetime,
    *,
    owner: str,
    review: dict,
    review_sha256: str,
    versions: list[dict],
    saves: list[dict],
) -> dict:
    """Use one independently checked pool for both proposal and fallback.

    Input is a development-only nightly packet with an original single-grader
    comparison export. Obtain review_sha256 independently from the reviewer.
    A digest checks equality, not the provenance or completeness of an export.
    No choices are returned for assignment.
    """
    try:
        _require(
            isinstance(owner, str) and owner.strip() and now.utcoffset() is not None
        )
        _require(sha256_json(review) == review_sha256)
        _require(_inputs_sha256(packet, incumbent) == review["inputs_sha256"])
        training = cycle.n.markets(packet["training"])
        candidates = cycle.n.markets(packet["candidates"])
        _require(
            all(cycle.practice_key(k) for k in training.keys() | candidates.keys())
        )
        for row in packet["answers"]:
            _require(
                row["grader"] == owner
                and row["surface"] == "label_triage"
                and row["set"] != "label_claim"
                and row["answer"] in cycle.r.GRADES
                and _instant(row["time"]) < now
                and row["shown_title"] == training[row["item_key"]].title
            )
        offered, rows = _history(cycle, owner, now, review, versions, saves, training)
        comparison = packet["comparisons"]
        _require(
            type(comparison["count"]) is int
            and comparison["count"] == len(rows)
            and sha256_json(comparison["rows"]) == sha256_json(rows)
        )
        blocked = _blocked(
            cycle,
            offered,
            [*training.values(), *candidates.values()],
            review["equivalents"],
        )
        _require(blocked.isdisjoint(candidates))
        sources = {cycle.FUN_SINGLES, cycle.FUN_ROUND_TWO, cycle.FUN_SECOND_LOOK}
        allowed = {
            r["item_key"] for r in packet["answers"] if r["set"] in sources
        } - blocked
        trial, pairs = cycle.n.plan(packet, incumbent, now, pair_keys=allowed)
        _require(all(a in allowed and b in allowed for a, b in pairs["pairs"]))
        supply = cycle.comparison_supply(packet, training, pairs, allowed)
        return {
            "versions": len(versions),
            "accepted_saves": len(rows),
            "excluded_members": len(training.keys() & blocked),
            "nominations": len(pairs["pairs"]),
            "ranking_sha256": sha256_json([trial["old"], trial["new"]]),
            **supply,
        }
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, ValueError):
        raise ValueError(
            "Unverified or insufficient archive practice history"
        ) from None
