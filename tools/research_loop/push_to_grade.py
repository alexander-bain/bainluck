"""Offline projection of a frozen study for E. No credentials, network or publication.

The two legacy build_* functions are pure rendering previews, never assignments.
Only bound_payload binds a checked forecast to an E handoff. For this schema the
choices are ordered secondary text, not interactive Play buttons.
"""

from __future__ import annotations

import json
import re

from app.utils.daily_label_set import is_placeholder_card_text

from .schema import sha256_json

SINGLES_BATCH_ID = "label-drafts-research-singles-01"
COMBOS_BATCH_ID = "label-drafts-research-combos-01"


def _line(text, max_len=500, *, frozen=False):
    if (
        not isinstance(text, str)
        or not text.strip()
        or text != text.strip()
        or len(text.splitlines()) != 1
    ):
        raise ValueError("invalid display line")
    # Legacy previews appended a quote AFTER the question. Never strip a
    # percentage inside a proposition or silently change a frozen display.
    prefix, sep, suffix = text.rpartition(" (")
    if (
        sep
        and prefix.endswith("?")
        and suffix.endswith("%)")
        and suffix[:-2].replace(".", "", 1).isdigit()
    ):
        if frozen:
            raise ValueError("quote in frozen display")
        text = prefix
    if is_placeholder_card_text(text):
        raise ValueError("placeholder display")
    if len(text) > max_len or text.endswith(("…", "...")):
        raise ValueError("overflow or clipped display")
    return text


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
        prompt = _line(display["prompt"], frozen=frozen)
        category = display.get(
            "context_line", "" if frozen else display.get("headline", "")
        )
        if category != "":
            category = _line(category, 60, frozen=True)
            if "%" in category:
                raise ValueError("quote in category")
        sub = ""
        if combo:
            members = display.get("member_titles")
            if not isinstance(members, list) or not 2 <= len(members) <= 5:
                raise ValueError("need two through five complete options")
            choices = [_line(m, 700, frozen=frozen) for m in members]
            if len(set(" ".join(m.casefold().split()) for m in choices)) != len(
                choices
            ):
                raise ValueError("duplicate option")
            sub = "\n".join(f"{letter}) {m}" for letter, m in zip("ABCDE", choices))
            if len(sub) > 700:
                raise ValueError("options exceed reader limit")
        elif "member_titles" in display:
            raise ValueError("unexpected choices")
        drafts.append(
            {
                "draft_id": ("rc1:" if combo else "rs1:") + cid,
                "card": {
                    "prompt_text": prompt,
                    "sub_text": sub,
                    "category": category,
                    "preview_rows": [],
                },
            }
        )
    payload = {"batch_id": batch_id, "drafts": drafts}
    if len(json.dumps(payload).encode()) > 1024 * 1024:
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


def bound_payload(conn, batch, blind_deck):
    """Validate identity, sequence, manifest and every original forecast at handoff."""
    from pathlib import Path
    from .prospective import (
        _get,
        _study,
        _lock_rows,
        _cards,
        _require,
        _sequence,
        _design,
    )

    _require(batch in (1, 2))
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
        if k not in ("cards", "frozen_at", "component_sample")
    }
    cards = _cards(conn, plan, batch, 50)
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
    return _project(cards, study["assignment_id"], combo=batch == 2, frozen=True)


if __name__ == "__main__":
    raise SystemExit(
        "Offline research only. Builder E owns all checked offers and exports."
    )
