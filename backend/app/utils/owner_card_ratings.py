"""Owner card rating lookup keyed by normalized statement hash (#14971, Call 189).

Reads ``backend/data/guess/owner_card_ratings.json`` without storing any card
wording or free-text notes in the repository.
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Optional

OWNER_CARD_RATINGS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "owner_card_ratings.json"
)
_HASH_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def owner_statement_hash(statement: str) -> str:
    """First 16 hex chars of sha256(lowercase a-z0-9 space-normalized statement)."""
    normalized = _HASH_NON_ALNUM_RE.sub(" ", (statement or "").lower()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


_VERDICT_STRICTNESS: dict[str, int] = {"bad": 0, "meh": 1, "good": 2, "great": 3}
OWNER_POSITIVE_VERDICTS: tuple[str, str] = ("good", "great")

_SRC_GAME_AUTHOR: dict[str, tuple[str, str]] = {
    "hand": ("daily", "hand"),
    "daily_machine": ("daily", "machine"),
    "rodeo_hand": ("rodeo", "hand"),
    "rodeo_machine": ("rodeo", "machine"),
}


def is_owner_positive_verdict(verdict: Optional[str]) -> bool:
    """True when ``verdict`` is ``\"good\"`` or ``\"great\"``."""
    return str(verdict or "").strip().lower() in OWNER_POSITIVE_VERDICTS


def parse_owner_rating_src(src: str) -> tuple[str, str]:
    """Map an ``owner_card_ratings.json`` ``src`` label to ``(game, author)``."""
    clean = str(src or "").strip().lower()
    if clean in _SRC_GAME_AUTHOR:
        return _SRC_GAME_AUTHOR[clean]
    if clean.endswith("_hand"):
        return (clean[: -len("_hand")] or "unknown", "hand")
    if clean.endswith("_machine"):
        return (clean[: -len("_machine")] or "unknown", "machine")
    if clean.endswith("_server"):
        return (clean[: -len("_server")] or "unknown", "machine")
    if clean == "machine":
        return ("unknown", "machine")
    return ("unknown", clean or "unknown")


def _new_grade_acc() -> dict[str, int]:
    return {"rated": 0, "great": 0, "good": 0, "meh": 0, "bad": 0}


def _record_grade(acc: dict[str, int], verdict: str) -> None:
    acc["rated"] += 1
    acc[verdict] += 1


def _finalize_grade_acc(acc: dict[str, int]) -> dict[str, Any]:
    rated = acc["rated"]
    great = acc["great"]
    good = acc["good"]
    good_or_better = great + good
    return {
        "rated": rated,
        "great": great,
        "good": good,
        "good_or_better": good_or_better,
        "meh": acc["meh"],
        "bad": acc["bad"],
        "share_great": round(great / rated, 4) if rated > 0 else None,
        "share_good_or_better": round(good_or_better / rated, 4) if rated > 0 else None,
    }


def summarize_owner_card_grades(rows: Any) -> dict[str, Any]:
    """Summarize owner card grades overall, by game, and by card author (zero card words)."""
    deduped: list[tuple[str, str]] = []
    seen_hashes: dict[str, int] = {}
    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        v = str(row.get("v") or "").strip().lower()
        if v not in _VERDICT_STRICTNESS:
            continue
        h = str(row.get("h") or "").strip().lower()
        src = str(row.get("src") or "").strip().lower()
        if h:
            idx = seen_hashes.get(h)
            if idx is None:
                seen_hashes[h] = len(deduped)
                deduped.append((src, v))
            elif _VERDICT_STRICTNESS[v] < _VERDICT_STRICTNESS[deduped[idx][1]]:
                deduped[idx] = (src or deduped[idx][0], v)
        else:
            deduped.append((src, v))

    overall = _new_grade_acc()
    by_game: dict[str, dict[str, int]] = {}
    by_author: dict[str, dict[str, int]] = {}
    by_game_and_author: dict[str, dict[str, dict[str, int]]] = {}
    by_src: dict[str, dict[str, int]] = {}

    for src, v in deduped:
        game, author = parse_owner_rating_src(src)
        _record_grade(overall, v)
        _record_grade(by_game.setdefault(game, _new_grade_acc()), v)
        _record_grade(by_author.setdefault(author, _new_grade_acc()), v)
        _record_grade(
            by_game_and_author.setdefault(game, {}).setdefault(author, _new_grade_acc()),
            v,
        )
        src_key = src or "unknown"
        _record_grade(by_src.setdefault(src_key, _new_grade_acc()), v)

    return {
        "has_great": overall["great"] > 0,
        "overall": _finalize_grade_acc(overall),
        "by_game": {k: _finalize_grade_acc(by_game[k]) for k in sorted(by_game)},
        "by_author": {k: _finalize_grade_acc(by_author[k]) for k in sorted(by_author)},
        "by_game_and_author": {
            game: {
                author: _finalize_grade_acc(acc)
                for author, acc in sorted(authors.items())
            }
            for game, authors in sorted(by_game_and_author.items())
        },
        "by_src": {k: _finalize_grade_acc(by_src[k]) for k in sorted(by_src)},
    }


@lru_cache(maxsize=4)
def load_owner_card_ratings_rows(
    path: Path = OWNER_CARD_RATINGS_PATH,
) -> tuple[dict[str, Any], ...]:
    """Return raw owner rating rows from ``owner_card_ratings.json`` without statement text."""
    if not path.exists():
        return ()
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for row in raw.get("rows") or ():
        if not isinstance(row, Mapping):
            continue
        out.append(
            {
                "h": str(row.get("h") or "").strip().lower(),
                "src": str(row.get("src") or "").strip(),
                "topic": str(row.get("topic") or "").strip(),
                "v": str(row.get("v") or "").strip().lower(),
                "why": [str(w).strip().lower() for w in (row.get("why") or ()) if str(w).strip()],
            }
        )
    return tuple(out)


@lru_cache(maxsize=4)
def load_owner_card_ratings_map(
    path: Path = OWNER_CARD_RATINGS_PATH,
) -> dict[str, str]:
    """Return ``{hash16: verdict}`` from ``owner_card_ratings.json`` (or ``{}`` if missing)."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for row in raw.get("rows") or ():
        h = str(row.get("h") or "").strip().lower()
        v = str(row.get("v") or "").strip().lower()
        if h and v in _VERDICT_STRICTNESS:
            existing = out.get(h)
            if existing is None or _VERDICT_STRICTNESS[v] < _VERDICT_STRICTNESS[existing]:
                out[h] = v
    return out


def owner_card_rating_for_statement(
    statement: str,
    *,
    ratings_map: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Return ``\"great\"``, ``\"good\"``, ``\"meh\"``, ``\"bad\"``, or ``None`` if unrated."""
    clean = str(statement or "").strip()
    if not clean:
        return None
    mapping = ratings_map if ratings_map is not None else load_owner_card_ratings_map()
    if not mapping:
        return None
    return mapping.get(owner_statement_hash(clean))


def is_owner_rated_statement(
    statement: str,
    *,
    ratings_map: Optional[Mapping[str, str]] = None,
) -> bool:
    """True when ``statement`` already has an owner rating in ``owner-card-ratings/v1``."""
    return owner_card_rating_for_statement(statement, ratings_map=ratings_map) is not None
