"""Compare an original ordered import, a source review, and a saved projection.

Only returns aggregate mismatch counts. No service access, answers, assignments,
or calls to the grader. An exact match cannot establish who made an import,
whether a reader opened it or whether an experiment is admissible.
"""

from __future__ import annotations

from .schema import sha256_json


def _require(ok):
    if not ok:
        raise ValueError("incomplete projection evidence")


def _fields(face, *, saved=False):
    rows = face["preview_rows"]
    _require(isinstance(rows, list) and len(rows) >= 2)
    values = [(r.get("percent"), r.get("display_value")) for r in rows]
    _require(all((p is None) != (v is None) for p, v in values))
    _require(
        all(
            type(p) is int and 0 <= p <= 100
            if p is not None
            else isinstance(v, str) and v.strip()
            for p, v in values
        )
    )
    return {
        "category": face["category"],
        "date": face["date_line"],
        "prompt": face["title" if saved else "prompt_text"],
        "extra_text": (face.get("headline") if saved else face.get("sub_text")) or "",
        "footer": face.get("footer_note"),
        "source": face.get("source"),
        "layout": face.get("layout"),
        "labels": [r["label"] for r in rows],
        "values": values,
        "hidden_odds": all(p is None for p, _ in values)
        and not face.get("probability_text"),
    }


def compare_projection(*, reviewed, frozen, saved, pins):
    """Use externally pinned, complete objects. Never derive pins from incoming data.

    reviewed and frozen are draft batches in the original order. reviewed is
    independently reconstructed from ordered source evidence with explicit
    reader intent. saved has batch_id and the original ordered projected items.
    A missing member or changed order invalidates positional comparisons.
    """
    try:
        objects = {"reviewed": reviewed, "frozen": frozen, "saved": saved}
        _require(pins == {name: sha256_json(obj) for name, obj in objects.items()})
        _require(reviewed["batch_id"] == frozen["batch_id"] == saved["batch_id"])
        n = len(reviewed["drafts"])
        _require(0 < n <= 500 and n == len(frozen["drafts"]) == len(saved["items"]))
        ids = set()
        different = {
            "review_to_import": {},
            "import_to_saved": {},
            "review_to_saved": {},
        }
        affected = extra_instructions = 0
        for reference, original, item in zip(
            reviewed["drafts"], frozen["drafts"], saved["items"], strict=True
        ):
            key = reference["draft_id"]
            _require(
                isinstance(key, str)
                and key
                and key not in ids
                and key == original["draft_id"] == item["item_key"]
            )
            ids.add(key)
            expected = _fields(reference["card"])
            submitted = _fields(original["card"])
            stored = _fields(item["card"], saved=True)
            _require(
                expected["source"] in ("discover", "guess")
                and expected["layout"] in ("rows", "binary")
            )
            _require(
                expected["prompt"]
                and expected["category"]
                and not expected["extra_text"]
            )
            for face in (expected, submitted):
                face["badge_kind"] = "keep_fix_drop"
                face["instruction"] = {
                    "guess": "Great, keep, fix, dull, or drop this game card?",
                    "discover": "Great, keep, fix, dull, or drop this card?",
                }.get(face["source"])
                face["what_to_check"] = (
                    "Would you want to see this card in Discover? Is it clear on one read?"
                    if face["source"] == "discover"
                    else "Would you want to guess this? Is it clear on one read? Is the reveal line fair and fun?"
                )
            stored["badge_kind"] = item.get("kind")
            stored["instruction"] = item["prompt"]
            # Both clients print just the first instruction. Keep checking
            # the entire pinned payload, report unseen changes separately.
            checklist = item["card"].get("what_to_check")
            _require(
                isinstance(checklist, list)
                and all(isinstance(x, str) for x in checklist)
            )
            stored["what_to_check"] = checklist[0] if checklist else None
            extra_instructions += int(len(checklist) > 1)
            changed = False
            for stage, left, right in (
                ("review_to_import", expected, submitted),
                ("import_to_saved", submitted, stored),
                ("review_to_saved", expected, stored),
            ):
                for field in expected:
                    mismatch = left[field] != right[field]
                    different[stage][field] = different[stage].get(field, 0) + int(
                        mismatch
                    )
                    changed |= mismatch
            affected += int(changed)
        return {
            "positions": n,
            "affected": affected,
            "mismatches": different,
            "extra_saved_instructions": extra_instructions,
        }
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError):
        raise ValueError("incomplete projection evidence") from None
