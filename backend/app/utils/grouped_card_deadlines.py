"""Deadline rules for a grouped card: one row per story, and a week's warning before it empties.

A venue lists one story under several deadlines ("... by March 31, 2027?", "... before 2028?").
A card about people should show each story once, at its furthest deadline. And a card whose
markets all end together disappears in one night, so the builder says so a week ahead.

Everything here is a pure function of rows the builder already holds.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

CARD_EXPIRY_WARNING_DAYS = 7


@dataclass(frozen=True)
class CardExpiryWarning:
    """A card that will have too few open markets within the warning window."""

    slug: str
    section: str
    runs_out_at: datetime
    still_open: int
    needed: int

    def sentence(self) -> str:
        return (
            f"Grouped card {self.slug} runs out on {self.runs_out_at:%Y-%m-%d}: "
            f"{self.still_open} of the {self.needed} markets that section {self.section} "
            f"needs will still be open {CARD_EXPIRY_WARNING_DAYS} days from now."
        )


def keep_furthest_deadline_per_group(
    markets: Sequence[Mapping[str, Any]],
    *,
    parse_date: Callable[[Any], Optional[datetime]],
) -> list[Mapping[str, Any]]:
    """Keep one market per venue group: the one with the furthest deadline.

    A market without a group stands for itself. Between two with the same deadline the
    yes-or-no market wins over the list of dates it belongs to, then the lower id, so the
    choice never depends on the order the rows arrived in.
    """

    def rank(market: Mapping[str, Any]) -> tuple[float, int, int]:
        deadline = parse_date(market.get("resolution_date"))
        rows = market.get("top_outcomes", market.get("outcomes")) or ()
        names = {
            str(row.get("name") or "").strip().lower()
            for row in rows
            if isinstance(row, Mapping)
        }
        return (
            deadline.timestamp() if deadline is not None else float("-inf"),
            1 if "yes" in names else 0,
            -int(market["id"]),
        )

    best: dict[str, Mapping[str, Any]] = {}
    for market in markets:
        key = str(market.get("group_id") or "").strip() or f"market:{market['id']}"
        held = best.get(key)
        if held is None or rank(market) > rank(held):
            best[key] = market
    kept = {int(market["id"]) for market in best.values()}
    return [market for market in markets if int(market["id"]) in kept]


def card_expiry_warning(
    *,
    slug: str,
    section: str,
    deadlines: Sequence[Optional[datetime]],
    needed: int,
    now: datetime,
) -> Optional[CardExpiryWarning]:
    """Warn when fewer than ``needed`` markets will still be open a week from now.

    ``deadlines`` holds one entry for every market the section could use today. ``None`` means
    the venue gave no date, and such a market never counts as running out. A section that is
    already short gets no warning: the builder reports that refusal itself.
    """
    if needed < 1 or len(deadlines) < needed:
        return None
    horizon = now + timedelta(days=CARD_EXPIRY_WARNING_DAYS)
    still_open = sum(
        1 for deadline in deadlines if deadline is None or deadline > horizon
    )
    if still_open >= needed:
        return None
    dated = sorted(deadline for deadline in deadlines if deadline is not None)
    return CardExpiryWarning(
        slug=slug,
        section=section,
        runs_out_at=dated[len(deadlines) - needed],
        still_open=still_open,
        needed=needed,
    )
