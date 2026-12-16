"""Owner reviews of the individual market cards in the served Discover deck."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.utils.label_wording import has_label_text

FIRST_PAGE = 20  # Visible Discover page, independent of network fetch size.
TOP = 10
EDGE = 3  # Each side
RANDOM = 4
GATE = "discover_round"
SURFACES = ("discover", "web_discover", "native_discover")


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
