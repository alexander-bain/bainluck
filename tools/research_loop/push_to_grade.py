"""Offline projection of a frozen study for E. No credentials, network or publication.

The two legacy build_* functions are pure rendering previews, never assignments.
Only bound_payload binds a checked forecast to an E handoff.
The compiler freezes only presentation fields supported by the installed importer.
"""

from __future__ import annotations

import json
import re

from .card_faces import compile_face, validate

from .schema import sha256_json

SINGLES_BATCH_ID = "label-drafts-research-singles-01"
COMBOS_BATCH_ID = "label-drafts-research-combos-01"


def _project(cards, batch_id, *, combo, frozen):
    if not isinstance(cards, list) or not 1 <= len(cards) <= 500:
        raise ValueError("invalid deck size")
    if not re.fullmatch(r"label-drafts-[a-z0-9][a-z0-9_-]{0,49}", batch_id):
        raise ValueError("invalid assignment")
    drafts, seen = [], set()
    for item in cards:
        cid = item["card_id"]
        if (
            not isinstance(cid, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,115}", cid)
            or cid in seen
        ):
            raise ValueError("invalid or repeated card")
        seen.add(cid)
        display = item["display"] if frozen else item
        if frozen and "face" in display:
            face = validate(display["face"])
            if face["prompt_text"] != display["prompt"]:
                raise ValueError("changed question")
        else:
            face = compile_face(display, combo=combo, frozen=frozen)
            if frozen:
                raise ValueError("missing frozen face")
        drafts.append({"draft_id": ("rc1:" if combo else "rs1:") + cid, "card": face})
    payload = {"batch_id": batch_id, "drafts": drafts}
    from app.services.private_card_drafts import Batch, MAX_BYTES

    try:
        parsed = Batch.model_validate(payload)
    except ValueError:
        raise ValueError("invalid private draft") from None
    if parsed.model_dump(exclude_unset=True) != payload:
        raise ValueError("draft import would alter frozen rows")
    if len(json.dumps(payload).encode()) > MAX_BYTES:
        raise ValueError("payload exceeds reader limit")
    return payload


def build_singles_payload(blind_deck, *, batch_id=SINGLES_BATCH_ID):
    if "manifest_sha256" in blind_deck:
        raise ValueError("use bound_payload for checked studies")
    return _project(blind_deck["cards"], batch_id, combo=False, frozen=False)


def build_combos_payload(blind_deck, *, batch_id=COMBOS_BATCH_ID):
    if "manifest_sha256" in blind_deck:
        raise ValueError("use bound_payload for checked studies")
    return _project(blind_deck["cards"], batch_id, combo=True, frozen=False)


def verify_handoff(conn, batch, blind_deck):
    """Validate identity, sequence, manifest, presentation and original forecasts."""
    from pathlib import Path
    from .prospective import (
        _get,
        _study,
        _lock_rows,
        _cards,
        _require,
        _sequence,
        _design,
        _handoff,
    )

    _require(batch in range(1, 6))
    study = _get(conn, _study(batch))
    _require(
        study and study["batch"] == batch and not _get(conn, _study(batch) + ":result"),
        "no outstanding study",
    )
    _sequence(conn, study)
    lock = _lock_rows(conn, study)
    plan = {
        k: v
        for k, v in study.items()
        if k not in ("frozen_at", "component_sample") and (k != "cards" or batch > 2)
    }
    cards = _cards(conn, plan, batch, 50 if batch <= 2 else len(study["cards"]))
    expected = {
        "manifest_sha256": lock["manifest_sha256"],
        "cards": [
            {k: c[k] for k in ("position", "card_id", "surface", "display")}
            for c in cards
        ],
    }
    _require(
        sha256_json(study["cards"]) == sha256_json(cards)
        and sha256_json(expected) == sha256_json(blind_deck),
        "changed blind display",
    )
    _require(
        not conn.execute(
            "SELECT 1 FROM unified_judgments WHERE slate_id=?", (plan["assignment_id"],)
        ).fetchone(),
        "already judged",
    )
    path = Path(
        next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")
    )
    _design(conn, path, plan, cards, batch)
    if batch <= 2:
        _project(cards, plan["assignment_id"], combo=batch == 2, frozen=True)
    for c in cards:
        display = c["display"]
        sides = (display["left"], display["right"]) if c["right_atom_ids"] else (display,)
        _require(
            all({"source", "layout"} <= side["face"].keys() for side in sides),
            "delivery requires explicit reader presentation",
        )
    receipt = _handoff(conn, study, create=True)
    return {**lock, "checked_at": receipt["checked_at"]}


def bound_payload(conn, batch, blind_deck):
    """Only the first two studies use E's existing private draft projection."""
    if batch not in (1, 2):
        raise ValueError("unsupported private draft projection")
    from .prospective import _get, _study

    verify_handoff(conn, batch, blind_deck)
    study = _get(conn, _study(batch))
    return _project(
        study["cards"], study["assignment_id"], combo=batch == 2, frozen=True
    )


if __name__ == "__main__":
    raise SystemExit(
        "Offline research only. Builder E owns all checked offers and exports."
    )
