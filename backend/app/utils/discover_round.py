"""Owner reviews of the individual market cards in the served Discover deck."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.utils.label_wording import has_label_text

FIRST_PAGE = 20  # Visible Discover page, independent of network fetch size.
TOP = 10
EDGE = 3  # Each side
RANDOM = 4
GATE = "discover_round"
SURFACES = ("discover", "web_discover", "native_discover")
DISCOVER_RANKING_LABEL: dict[str, str] = {
    "great": "love",
    "keep": "fine",
    "fix": "bad",
    "dull": "bad",
    "drop": "bad",
}


def _parse_utc_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            if value.tzinfo is not None
            else value.replace(tzinfo=timezone.utc)
        )
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (
            dt.astimezone(timezone.utc)
            if dt.tzinfo is not None
            else dt.replace(tzinfo=timezone.utc)
        )
    return None


def reconstruct_discover_judgment_as_of(
    *,
    label: str,
    created_at: Any,
    label_metadata: Any,
    before: datetime | None = None,
) -> dict[str, Any] | None:
    """Reconstruct a Discover judgment strictly before ``before`` (``at < before``).

    Handles in-place revisions written by ``discover_round._change_answer``
    (#16314 / 905 A) where ``label_metadata`` records ``discover_answer``,
    ``revised_at``, and ``earlier_answers`` while keeping original ``created_at``.

    - When ``before`` is ``None`` (unbounded export): returns the current choice
      with its real timestamp (``revised_at`` if revised, else ``created_at``) and
      full metadata preserved.
    - When ``before`` is given: keeps only versions with ``at < before`` (exact
      cutoff is holdout). Returns ``None`` if no version existed before ``before``.
      Otherwise strips any post-cutoff ``revised_at`` / ``earlier_answers`` so
      later answers and timestamps never leak into earlier windows.
    """
    created_dt = _parse_utc_dt(created_at)
    cutoff_dt = _parse_utc_dt(before) if before is not None else None
    meta = dict(label_metadata) if isinstance(label_metadata, dict) else {}
    raw_earlier = meta.get("earlier_answers")
    raw_revised_at = meta.get("revised_at")
    has_revision_history = (
        (isinstance(raw_earlier, list) and len(raw_earlier) > 0)
        or raw_revised_at not in (None, "")
    )
    current_answer = meta.get("discover_answer")
    if not has_revision_history or not isinstance(current_answer, str):
        # Unrevised row (or non-Discover judgment): date by created_at.
        if cutoff_dt is not None and (created_dt is None or created_dt >= cutoff_dt):
            return None
        return {
            "label": str(label or ""),
            "discover_answer": current_answer if isinstance(current_answer, str) else None,
            "effective_at": created_dt,
            "first_answered_at": created_dt,
            "revised": False,
            "label_metadata": meta,
        }

    # Build chronological version list from earlier_answers + current answer.
    versions: list[tuple[datetime, str]] = []
    if isinstance(raw_earlier, list):
        for entry in raw_earlier:
            if not isinstance(entry, dict):
                continue
            ans = entry.get("answer")
            at_dt = _parse_utc_dt(entry.get("at"))
            if isinstance(ans, str) and ans in DISCOVER_RANKING_LABEL and at_dt is not None:
                versions.append((at_dt, ans))
    current_at = _parse_utc_dt(raw_revised_at) or created_dt
    if current_answer in DISCOVER_RANKING_LABEL and current_at is not None:
        versions.append((current_at, current_answer))

    if not versions:
        if cutoff_dt is not None and (created_dt is None or created_dt >= cutoff_dt):
            return None
        return {
            "label": str(label or ""),
            "discover_answer": current_answer,
            "effective_at": current_at or created_dt,
            "first_answered_at": created_dt,
            "revised": bool(raw_revised_at),
            "label_metadata": meta,
        }

    # Stable sort preserves write order if two edits share the exact same timestamp.
    versions.sort(key=lambda item: item[0])
    visible = (
        [v for v in versions if v[0] < cutoff_dt]
        if cutoff_dt is not None
        else versions
    )
    if not visible:
        return None

    chosen_at, chosen_answer = visible[-1]
    prior_visible = visible[:-1]
    first_at = created_dt or visible[0][0]
    cleaned_meta = dict(meta)
    cleaned_meta["discover_answer"] = chosen_answer
    if prior_visible:
        cleaned_meta["revised_at"] = chosen_at.isoformat()
        cleaned_meta["earlier_answers"] = [
            {"answer": ans, "at": at_dt.isoformat()}
            for at_dt, ans in prior_visible
        ]
    else:
        cleaned_meta.pop("revised_at", None)
        cleaned_meta.pop("earlier_answers", None)

    return {
        "label": DISCOVER_RANKING_LABEL.get(chosen_answer, str(label or "")),
        "discover_answer": chosen_answer,
        "effective_at": chosen_at,
        "first_answered_at": first_at,
        "revised": bool(prior_visible),
        "label_metadata": cleaned_meta,
    }


def held_back(key: str) -> bool:
    """Call 362. Split the stable item, never a vote, draw or position."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[0] in "0123"


def identities(
    market_id: int,
    *,
    name: str | None = None,
    story: str | None = None,
    group: str | None = None,
    canonical: str | None = None,
    event: int | None = None,
) -> set[str]:
    keys = {f"futures:{market_id}"}
    if event:
        keys.add(f"event:{event}")
    for kind, value in (
        ("story", story),
        ("group", group),
        ("canonical", canonical),
        ("name", name),
    ):
        if value and value.strip():
            keys.add(f"{kind}:{' '.join(value.casefold().split())}")
    return keys


@dataclass
class History:
    seen: set[str] = field(default_factory=set)
    total: int = 0
    reserved: int = 0

    def record(self, key: str, related: set[str]) -> None:
        self.seen.add(key)
        self.seen.update(related)
        self.total += 1
        self.reserved += int(held_back(key))

    def counts(self) -> dict[str, int]:
        return {"total": self.total, "held_back": self.reserved}


@dataclass
class Candidate:
    card: dict[str, Any]
    keys: set[str]


def readable(card: dict[str, Any]) -> bool:
    outcomes = card.get("top_outcomes")
    return bool(
        has_label_text(card.get("name"))
        and card.get("card_fingerprint")
        and isinstance(outcomes, list)
        and outcomes
        and all(has_label_text(row.get("name")) for row in outcomes)
    )


def choose(
    candidates: list[Candidate],
    history: History,
    *,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Preserve real ranks, even when a nonmarket or an old vote leaves a gap."""
    seen = history.seen.copy()
    chosen = []
    ranked = sorted(candidates, key=lambda candidate: candidate.card["rank"])

    def take(rows: Iterable[Candidate], size: int, reason: str) -> None:
        for row in rows:
            if not seen.isdisjoint(row.keys) or not readable(row.card):
                continue
            chosen.append({**row.card, "selection_reason": reason})
            seen.update(row.keys)
            size -= 1
            if not size:
                break

    take((row for row in ranked if row.card["rank"] <= TOP), TOP, "top")
    take(
        (row for row in reversed(ranked) if TOP < row.card["rank"] <= FIRST_PAGE),
        EDGE,
        "edge",
    )
    take((row for row in ranked if row.card["rank"] > FIRST_PAGE), EDGE, "edge")
    (rng or random.SystemRandom()).shuffle(ranked)
    take(ranked, RANDOM, "random")
    return chosen
