"""Lossless private Arena reader. A duel is never two ordinal judgments."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
import json
import re

SURFACE = "taste_arena_duel"
SLOTS = {
    "a_better": "interesting",
    "b_better": "interesting",
    "both_great": "great",
    "both_dull": "dull",
}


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
        or any(s != envelopes[0] for s in envelopes)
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
        graded_at=stamp,
    )


def document_rows(doc):
    items = doc.get("items")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise ValueError("Expected one response per Arena turn")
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
            datetime.fromisoformat(item["graded_at"]).astimezone(UTC).isoformat(),
        )
        evidence = (
            item["grade"],
            int(expert),
            json.dumps(payload, sort_keys=True, allow_nan=False),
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
