"""Lossless private Arena reader. A duel is never two ordinal judgments."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re

SURFACE = "taste_arena_duel"
SLOTS = {
    "a_better": "interesting",
    "b_better": "interesting",
    "both_great": "great",
    "both_dull": "dull",
}


def _has_evidence(row):
    for saved in (
        row,
        row.get("served_card"),
        row.get("shown"),
        row.get("served_card_json"),
    ):
        if isinstance(saved, dict) and (
            saved.get("surface") == SURFACE
            or ("duel_id" in saved and ("card_a_id" in saved or "card_b_id" in saved))
            or {"guess_a", "guess_b", "verdict"} <= saved.keys()
        ):
            return True
    return False


def contains_turn(doc):
    """Exclude even a misclassified Arena item from standalone scorecards."""
    return _has_evidence(doc) or any(
        isinstance(item, dict) and _has_evidence(item)
        for item in doc.get("items") or ()
    )


def is_turn(row):
    """Refuse a duel with a lost or contradictory surface before any fallback."""
    if row.get("surface") == SURFACE:
        return True
    if contains_turn(row):
        raise ValueError("Arena evidence requires an explicit Arena surface")
    return False


def evidence_json(value):
    """Use the same equality as stored evidence, including JSON scalar types."""
    # Dict equality conflates True, 1 and 1.0, even inside a nested guess.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def read_turn(row):
    """Validate both API envelopes and the exported document against the saved turn."""
    envelopes = [
        row[k]
        for k in ("served_card", "shown", "served_card_json")
        if row.get(k) is not None
    ]
    if (
        not envelopes
        or not isinstance(envelopes[0], dict)
        or len({evidence_json(s) for s in envelopes}) != 1
    ):
        raise ValueError("Arena requires the original served turn")
    original = envelopes[0]
    verdict = original.get("verdict")
    duel = original.get("duel_id")
    user, a, b = (original.get(k) for k in ("user_id", "card_a_id", "card_b_id"))
    if (
        row.get("surface") != SURFACE
        or not isinstance(duel, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", duel)
        or row.get("slate_id") != duel
        or type(row.get("expert")) is not bool
        or type(row.get("position")) is not int
        or row["position"] != 1
        or any(type(v) is not int or v < 1 for v in (user, a, b))
        or a == b
        or row.get("item_key") != f"{a}:{b}"
        or not isinstance(verdict, str)
        or verdict not in SLOTS
        or row.get("raw_grade", row.get("grade")) != SLOTS[verdict]
        or row.get("grade") not in (verdict, SLOTS[verdict])
        or row.get("verdict", verdict) != verdict
    ):
        raise ValueError("Inconsistent Arena identity or verdict")
    for side in ("a", "b"):
        actual = original.get("actual_" + side)
        error = original.get("surprise_" + side)
        if (
            not isinstance(original.get(f"card_{side}_title"), str)
            or "guess_" + side not in original
            or "surprise_" + side not in original
            or type(actual) is not int
            or not 0 <= actual <= 100
            or (error is not None and (type(error) is not int or not 0 <= error <= 100))
        ):
            raise ValueError("Incomplete Arena side")
    if (
        type(original.get("is_check")) is not bool
        or type(original.get("revised", False)) is not bool
        or type(original.get("play_ms")) is not int
        or not 0 <= original["play_ms"] <= 600000
        or not isinstance(original.get("issue_tags"), list)
        or not all(isinstance(x, str) for x in original["issue_tags"])
    ):
        raise ValueError("Incomplete Arena response")
    stamp = row.get("graded_at")
    if not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None:
        raise ValueError("Expected dated Arena response")
    key = "arena-" + sha256(f"arena-grader-v1/{user}".encode()).hexdigest()
    return key, dict(
        position=1,
        item_key=row["item_key"],
        grade=verdict,
        raw_grade=SLOTS[verdict],
        served_card=original,
        graded_at=instant(stamp),
    )


def document_rows(doc):
    if not isinstance(doc, dict) or doc.get("surface") != SURFACE:
        raise ValueError("Expected an Arena document")
    items = doc.get("items")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise ValueError("Expected one response per Arena turn")
    if any(
        k in items[0] and evidence_json(items[0][k]) != evidence_json(doc.get(k))
        for k in ("surface", "slate_id", "expert", "grader")
    ):
        raise ValueError("Contradictory Arena document")
    row = dict(
        items[0],
        surface=doc["surface"],
        slate_id=doc.get("slate_id"),
        expert=doc.get("expert"),
    )
    key, item = read_turn(row)
    if doc.get("grader") != key or item["grade"] != row.get("grade"):
        raise ValueError("Arena document disagrees with saved turn")
    return [row]


def export_name(raw: bytes) -> str:
    return "arena-" + sha256(raw).hexdigest() + ".json"


def directory_rows(directory: Path):
    """Replay one private CLI export directory, including observed revisions."""
    files = sorted(directory.glob("*.json"))
    if not files:
        raise ValueError("No Arena documents found")
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected regular Arena documents")
        raw = path.read_bytes()
        if export_name(raw) != path.name:
            raise ValueError("Changed or unrelated Arena document")
        yield from document_rows(json.loads(raw))


def instant(stamp):
    return datetime.fromisoformat(stamp).astimezone(UTC).isoformat()


def store_turns(conn, turns):
    """Append revisions as separate evidence. Exact replays are idempotent."""
    if not turns:
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS arena_turns_v1(
        grader_key TEXT NOT NULL, duel TEXT NOT NULL, graded_at TEXT NOT NULL,
        verdict TEXT NOT NULL, expert INTEGER NOT NULL, served_json TEXT NOT NULL,
        PRIMARY KEY(grader_key,duel,graded_at)) WITHOUT ROWID""")
    for key, item, expert in turns:
        payload = item["served_card"]
        identity = (
            key,
            payload["duel_id"],
            instant(item["graded_at"]),
        )
        evidence = (
            item["grade"],
            int(expert),
            evidence_json(payload),
        )
        prior = conn.execute(
            "SELECT verdict,expert,served_json FROM arena_turns_v1 WHERE grader_key=? AND duel=? AND graded_at=?",
            identity,
        ).fetchone()
        if prior and tuple(prior) != evidence:
            raise ValueError("Conflicting Arena replay")
        conn.execute(
            "INSERT OR IGNORE INTO arena_turns_v1 VALUES (?,?,?,?,?,?)",
            identity + evidence,
        )


def _references(value):
    """Keep both references. The writer can fall back to the ID on a bad index."""
    # A bare client integer can be a percentage or an option position.
    # Without the offered card it cannot name a stable choice.
    if type(value) is int:
        return {"integer": value}
    refs = {}
    if isinstance(value, dict):
        index = value.get("option_index")
        if index is not None and type(index) is not int:
            # An accepted Boolean can select by position while a float
            # falls through to the identifier. Neither proves which
            # option was scored. Retain the raw turn outside this mapping.
            return {}
        if type(index) is int and index >= 0:
            refs["index"] = index
        oid = value.get("option_id")
        if isinstance(oid, str) and oid.strip():
            refs["reference"] = oid.strip()
    if isinstance(value, str) and value.strip():
        refs["reference"] = value.strip()
    return refs or {"raw": json.dumps(value, sort_keys=True)}


def _pick(guess, actual, gap):
    refs = _references(guess)
    # For a multi-option card an unmatched lookup and a zero-priced
    # option both score the leader percentage. A bare string can also
    # match a label and an indexed request can fall back to its ID.
    # Only the single-lookup form lacks those alternative resolutions.
    single_lookup = isinstance(guess, dict) and refs.keys() in (
        {"index"},
        {"reference"},
    )
    return refs, gap, single_lookup, single_lookup and gap == actual


def _compare_picks(picks):
    """Never match different explicit choices just because their positions agree."""
    if len(picks) < 2:
        return False, any(not refs for refs, *_ in picks), False
    ids_at_index, indices_for_id = {}, {}
    shared_kinds = set(picks[0][0])
    for refs, *_ in picks:
        shared_kinds.intersection_update(refs)
        if "reference" in refs and "index" in refs:
            ids_at_index.setdefault(refs["index"], set()).add(refs["reference"])
            indices_for_id.setdefault(refs["reference"], set()).add(refs["index"])
    ambiguous = {i for i, ids in ids_at_index.items() if len(ids) > 1}
    # An indexed request can carry a fallback ID which the scorer never
    # consulted. Do not equate it with an ID-only request for that choice.
    fallback_only = {
        refs["reference"]
        for refs, *_ in picks
        if "reference" in refs and "index" not in refs
    }
    competing = fallback_only.intersection(indices_for_id)
    unresolved = (
        bool(competing)
        or len({r["integer"] for r, *_ in picks if "integer" in r}) > 1
        or (
            "index" in shared_kinds
            and "reference" not in shared_kinds
            and len({r["index"] for r, *_ in picks}) > 1
        )
        or not shared_kinds
        or bool(ambiguous)
        or any(len(indices) > 1 for indices in indices_for_id.values())
    )
    gaps = {}
    indexed_gaps = {}
    for refs, gap, single_lookup, possible_miss in picks:
        for kind, value in refs.items():
            if kind == "index" and value in ambiguous and "reference" in refs:
                # Conflicting fallbacks break cross-form matching only.
                # Still compare position-only requests to one another.
                # Dual requests retain their (position, ID) key below.
                continue
            if kind == "reference" and "index" in refs:
                # The same fallback ID can accompany different valid indices
                # on a fixed offer. Keep that signal, without attributing
                # the difference to a change in price or option order.
                indexed_gaps.setdefault(value, set()).add(gap)
                value = (refs["index"], value)
            misses, direct, flexible = gaps.setdefault(
                (kind, value), (set(), set(), set())
            )
            if possible_miss:
                misses.add(gap)
            elif single_lookup:
                direct.add(gap)
            else:
                flexible.add(gap)

    changed = False
    for misses, direct, flexible in gaps.values():
        # A lookup miss only compares to another request of the same form.
        # Keep every observation so the result is independent of edit order.
        if len(misses | direct) > 1 or len(direct | flexible) > 1:
            changed = True
        if misses and flexible and len(misses | flexible) > 1:
            unresolved = True
    moved_gap = any(
        len(indices_for_id[oid]) > 1 and len(values) > 1
        for oid, values in indexed_gaps.items()
    )
    return changed, unresolved, moved_gap


def replay_counts(conn):
    """Report observed changes to the scoring basis, never infer an original offer."""
    # A new guess or verdict is a normal edit. A different gap for the
    # same pick can expose price drift even when the leader is unchanged.
    rows = conn.execute(
        "SELECT grader_key,duel,served_json FROM arena_turns_v1 "
        "ORDER BY grader_key,duel,graded_at"
    )
    duels = versions = changed = unresolved = moved_gap = 0
    for _, history in groupby(rows, key=lambda row: (row[0], row[1])):
        duels += 1
        bases = set()
        choices = {"a": [], "b": []}
        for _, _, saved in history:
            versions += 1
            payload = json.loads(saved)
            bases.add(
                tuple(
                    payload[k]
                    for k in (
                        "card_a_id",
                        "card_b_id",
                        "card_a_title",
                        "card_b_title",
                        "actual_a",
                        "actual_b",
                        "is_check",
                    )
                )
            )
            for side in ("a", "b"):
                guess = payload["guess_" + side]
                if guess is not None:
                    choices[side].append(
                        _pick(
                            guess,
                            payload["actual_" + side],
                            payload["surprise_" + side],
                        )
                    )
        checks = [_compare_picks(picks) for picks in choices.values()]
        changed += len(bases) > 1 or any(drift for drift, _, _ in checks)
        unresolved += any(unknown for _, unknown, _ in checks)
        moved_gap += any(moved for _, _, moved in checks)
    result = dict(
        duels=duels,
        observed_versions=versions,
        changed_basis=changed,
        unresolved_pick_mapping=unresolved,
    )
    if moved_gap:
        result["unresolved_reference_gap"] = moved_gap
    return result
