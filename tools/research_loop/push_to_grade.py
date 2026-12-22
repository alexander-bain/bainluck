"""Convert blinded research decks to ``private-drafts/v1`` and push/export via ``/grade``.

Both singles AND combinations emit ``preview_rows: []`` with clean formatted text
inside ``sub_text`` so they appear IMMEDIATELY on BOTH web (``/grade/label``) AND
iOS native (``My Stuff -> Labeling``) without waiting for a backend deploy.

Usage:
    python3 -m tools.research_loop.push_to_grade import --data-dir /path/to/data --dry-run
    python3 -m tools.research_loop.push_to_grade import --data-dir /path/to/data
    python3 -m tools.research_loop.push_to_grade export --data-dir /path/to/data --batch-id label-drafts-research-singles-01
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx

DEFAULT_API_BASE = "https://api.bainluck.com"
SINGLES_BATCH_ID = "label-drafts-research-singles-01"
COMBOS_BATCH_ID = "label-drafts-research-combos-01"

_DRAFT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}$")
_BATCH_ID_RE = re.compile(r"^label-drafts-[a-z0-9][a-z0-9_-]{0,49}$")
_PCT_RE = re.compile(r"\s*\(?\s*\d+(?:\.\d+)?\s*%\s*\)?")


def load_env_file(env_path: Path | None) -> None:
    if env_path is None or not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def _clip(text: str, max_len: int) -> str:
    s = re.sub(r"[ \t]+", " ", (text or "").replace("\r", "")).strip()
    if len(s) <= max_len:
        return s
    cut = s[: max_len - 1].rsplit(" ", 1)[0].strip()
    return (cut or s[: max_len - 1]) + "…"


def _strip_pct(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", _PCT_RE.sub("", text or "")).strip()


_CATEGORY_PRETTY = {
    "Sports": "Sports",
    "Politics Law": "Politics & Law",
    "Tech Ai": "Tech & AI",
    "Economy Weather": "Economy & Weather",
    "Entertainment Celebrity": "Culture",
    "Science Weird Religion": "Science & Wild Cards",
}


def build_singles_payload(
    blind_deck: dict[str, Any], *, batch_id: str = SINGLES_BATCH_ID
) -> dict[str, Any]:
    """Convert ``batch_1_singles_blind_deck.json`` to ``private-drafts/v1``."""
    cards = blind_deck.get("cards") or []
    drafts: list[dict[str, Any]] = []
    for c in cards:
        cid = str(c["card_id"])
        draft_id = f"rs1:{cid}"
        prompt = _clip(_strip_pct(str(c.get("prompt") or "")), 500)
        raw_cat = str(c.get("context_line") or "Market")
        cat = _clip(_CATEGORY_PRETTY.get(raw_cat, raw_cat), 60)
        sub_text = _clip(
            "Single market · Would you want to guess how likely this is? "
            "Great = standout / must-play · Keep = solid · Dull = skip · "
            "Fix = good idea, wording issue · Drop = unsuitable.",
            700,
        )
        drafts.append(
            {
                "draft_id": draft_id,
                "card": {
                    "prompt_text": prompt,
                    "sub_text": sub_text,
                    "category": cat,
                    "date_line": "Singles · Batch 1",
                    "preview_rows": [],
                    "footer_note": "Blind research batch (1 of 2: Singles). Odds hidden so you can judge pure appeal.",
                },
            }
        )
    payload = {"batch_id": batch_id, "drafts": drafts}
    validate_payload(payload)
    return payload


def build_combos_payload(
    blind_deck: dict[str, Any], *, batch_id: str = COMBOS_BATCH_ID
) -> dict[str, Any]:
    """Convert ``batch_2_combos_blind_deck.json`` to ``private-drafts/v1``.

    Renders the options cleanly inside ``sub_text`` with ``preview_rows: []`` so
    the batch appears immediately on BOTH web and iOS native.
    """
    cards = blind_deck.get("cards") or []
    drafts: list[dict[str, Any]] = []
    for c in cards:
        cid = str(c["card_id"])
        draft_id = f"rc1:{cid}"
        prompt = _clip(_strip_pct(str(c.get("prompt") or c.get("headline") or "")), 500)
        members = [_strip_pct(str(m)) for m in (c.get("member_titles") or []) if str(m).strip()]
        if len(members) == 2:
            option_lines = [f"A) {members[0]}", f"B) {members[1]}"]
        else:
            option_lines = [f"{i+1}) {m}" for i, m in enumerate(members)]
        headline = _strip_pct(str(c.get("headline") or "")).strip()
        parts: list[str] = []
        if option_lines:
            parts.append("\n".join(option_lines))
        parts.append("Grade the pairing as a whole: does putting these together make it fun to play?")
        sub_text = _clip("\n\n".join(parts), 700)
        cat = _clip(headline or "Combination", 60)
        drafts.append(
            {
                "draft_id": draft_id,
                "card": {
                    "prompt_text": prompt,
                    "sub_text": sub_text,
                    "category": cat,
                    "date_line": f"Combinations · {len(members)}-way",
                    "preview_rows": [],
                    "footer_note": (
                        "Blind research batch (2 of 2: Combinations). "
                        "Great = genuinely delightful pairing · Keep = works · Dull = meh · "
                        "Fix = good pairing, wording issue · Drop = bad or broken link."
                    ),
                },
            }
        )
    payload = {"batch_id": batch_id, "drafts": drafts}
    validate_payload(payload)
    return payload


def validate_payload(payload: dict[str, Any]) -> None:
    """Validate against ``private_card_drafts.py`` strict Pydantic constraints."""
    bid = str(payload.get("batch_id") or "")
    if not _BATCH_ID_RE.match(bid):
        raise ValueError(f"Invalid batch_id: {bid!r}")
    drafts = payload.get("drafts")
    if not isinstance(drafts, list) or not (1 <= len(drafts) <= 500):
        raise ValueError("drafts must be a non-empty list <= 500 items")
    seen: set[str] = set()
    for d in drafts:
        did = str(d.get("draft_id") or "")
        if not _DRAFT_ID_RE.match(did):
            raise ValueError(f"Invalid draft_id: {did!r}")
        if did in seen:
            raise ValueError(f"Duplicate draft_id: {did!r}")
        seen.add(did)
        card = d.get("card") or {}
        pt = str(card.get("prompt_text") or "")
        if not (1 <= len(pt) <= 500):
            raise ValueError(f"{did}: prompt_text length {len(pt)} out of range")
        if len(str(card.get("sub_text") or "")) > 700:
            raise ValueError(f"{did}: sub_text too long")
        if len(str(card.get("category") or "")) > 60:
            raise ValueError(f"{did}: category too long")
        if len(str(card.get("date_line") or "")) > 80:
            raise ValueError(f"{did}: date_line too long")
        if card.get("footer_note") is not None and len(str(card["footer_note"])) > 600:
            raise ValueError(f"{did}: footer_note too long")
        if "%" in pt:
            raise ValueError(f"{did}: percent leaked into prompt_text")
    raw_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    if raw_bytes > 1024 * 1024:
        raise ValueError(f"Payload too large: {raw_bytes} bytes")


def _import_one(api_base: str, admin_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = f"{api_base.rstrip('/')}/api/admin/ranking/label/drafts/import"
    r = httpx.post(
        url,
        headers={
            "Authorization": f"Bearer {admin_token}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=30.0,
    )
    if r.status_code != 200:
        raise RuntimeError(
            f"Import failed for {payload['batch_id']}: HTTP {r.status_code} ({r.text[:200]})"
        )
    return r.json()


def _export_one(api_base: str, readonly_token: str, batch_id: str) -> dict[str, Any]:
    url = f"{api_base.rstrip('/')}/api/admin/ranking/label/answers-export"
    r = httpx.get(
        url,
        params={"batch_id": batch_id},
        headers={"Authorization": f"Bearer {readonly_token}"},
        timeout=30.0,
    )
    if r.status_code != 200:
        raise RuntimeError(
            f"Export failed for {batch_id}: HTTP {r.status_code} ({r.text[:200]})"
        )
    return r.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_imp = sub.add_parser("import", help="Convert and import Batch 1 + Batch 2 into /grade")
    p_imp.add_argument("--data-dir", type=Path, required=True)
    p_imp.add_argument("--api-base", default=DEFAULT_API_BASE)
    p_imp.add_argument("--singles-batch-id", default=SINGLES_BATCH_ID)
    p_imp.add_argument("--combos-batch-id", default=COMBOS_BATCH_ID)
    p_imp.add_argument("--dry-run", action="store_true")

    p_exp = sub.add_parser("export", help="Export completed owner grades from /grade")
    p_exp.add_argument("--data-dir", type=Path, required=True)
    p_exp.add_argument("--batch-id", required=True)
    p_exp.add_argument("--api-base", default=DEFAULT_API_BASE)

    args = parser.parse_args(argv)
    load_env_file(args.data_dir / ".env.local")

    if args.cmd == "import":
        b1_deck = json.loads((args.data_dir / "batch_1_singles_blind_deck.json").read_text(encoding="utf-8"))
        b2_deck = json.loads((args.data_dir / "batch_2_combos_blind_deck.json").read_text(encoding="utf-8"))
        p1 = build_singles_payload(b1_deck, batch_id=args.singles_batch_id)
        p2 = build_combos_payload(b2_deck, batch_id=args.combos_batch_id)

        # Save formatted payloads strictly inside external data dir
        (args.data_dir / f"{args.singles_batch_id}.payload.json").write_text(
            json.dumps(p1, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (args.data_dir / f"{args.combos_batch_id}.payload.json").write_text(
            json.dumps(p2, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"Validated {p1['batch_id']}: {len(p1['drafts'])} cards")
        print(f"Validated {p2['batch_id']}: {len(p2['drafts'])} cards")

        if args.dry_run:
            print("\n--- Sample Singles Card ---")
            print(json.dumps(p1["drafts"][0], indent=2, ensure_ascii=False))
            print("\n--- Sample Combo Card ---")
            print(json.dumps(p2["drafts"][0], indent=2, ensure_ascii=False))
            return 0

        admin_tok = (os.environ.get("ADMIN_TOKEN") or "").strip()
        if not admin_tok:
            raise RuntimeError("Missing ADMIN_TOKEN in env or .env.local")
        r1 = _import_one(args.api_base, admin_tok, p1)
        r2 = _import_one(args.api_base, admin_tok, p2)
        print("IMPORT RECEIPT 1:", json.dumps(r1))
        print("IMPORT RECEIPT 2:", json.dumps(r2))
        return 0

    if args.cmd == "export":
        ro_tok = (os.environ.get("ADMIN_READONLY_TOKEN") or "").strip()
        if not ro_tok:
            raise RuntimeError("Missing ADMIN_READONLY_TOKEN in env or .env.local")
        data = _export_one(args.api_base, ro_tok, args.batch_id)
        out = args.data_dir / f"{args.batch_id}.grades.json"
        out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Exported {data.get('count', 0)} grades to {out}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
