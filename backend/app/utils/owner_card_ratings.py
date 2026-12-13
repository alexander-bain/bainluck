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


_VERDICT_STRICTNESS: dict[str, int] = {"bad": 0, "meh": 1, "good": 2}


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
    """Return ``"good"``, ``"meh"``, ``"bad"``, or ``None`` if unrated."""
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
