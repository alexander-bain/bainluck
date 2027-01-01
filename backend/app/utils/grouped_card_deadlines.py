"""Deadline rules for a grouped card: which rows repeat, what day each row is for, and a
week's warning before the card empties.

A venue lists one story under several deadlines ("... by March 31, 2027?", "... before 2028?").
A card about people should show each story once, at its furthest deadline. Two markets on one
couple that settle on different days are two different chances, so they stay two rows and each
row says its day. And a card whose markets all end together disappears in one night, so the
builder says so a week ahead.

Everything here is a pure function of rows the builder already holds.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

CARD_EXPIRY_WARNING_DAYS = 7

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
#: A month by its full name or its usual short form, for use inside a larger pattern.
MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_NAMED_DAY = re.compile(
    rf"\b(by|before)\s+({MONTH_PATTERN})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_NAMED_YEAR = re.compile(
    r"\b(in|before|by\s+(?:the\s+)?end\s+of)\s+(\d{4})\b", re.IGNORECASE
)
#: Venues stamp a market's end in UTC, which can already be the next day at home.
_DEADLINE_ZONE = ZoneInfo("America/New_York")
_CLOSES = "closes"


def _day(day: date) -> str:
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"


def _last_day_phrase(last_day: date) -> str:
    """Say the last day that counts. The last day of a year reads as "before" the next one."""
    if (last_day.month, last_day.day) == (12, 31):
        return f"before {last_day.year + 1}"
    return f"by {_day(last_day)}"


def deadline_phrase(
    name: str, *, resolves_at: Optional[datetime], now: datetime
) -> str:
    """The period a market's name covers, said one way however the venue wrote it.

    "in 2025", "this year", "by end of 2025", "by December 31, 2025" and "before 2026" are one
    period, so all five read "before 2026", whenever each market closes. A name with no date
    promises no period, so it says the day its market closes and never reads like one that does:
    a market closing late on January 1 is not one that ends on December 31. Returns "" when
    neither says.
    """
    named = _NAMED_DAY.search(name)
    if named:
        word, month, day, year = named.groups()
        number = next(
            i
            for i, full in enumerate(_MONTHS, 1)
            if full.lower().startswith(month.lower()[:3])
        )
        try:
            last_day = date(int(year), number, int(day))
        except ValueError:
            return ""
        if word.lower() == "before":
            last_day -= timedelta(days=1)
        return _last_day_phrase(last_day)
    if re.search(r"\bthis\s+year\b", name, re.IGNORECASE):
        return f"before {now.year + 1}"
    named = _NAMED_YEAR.search(name)
    if named:
        word, year = named.group(1).lower(), int(named.group(2))
        if word == "before":
            return f"before {year}"
        # "in 2027" leaves 2026 out, so it is not "before 2028" until 2027 begins.
        return (
            f"in {year}" if word == "in" and year > now.year else f"before {year + 1}"
        )
    if resolves_at is None:
        return ""
    return f"{_CLOSES} {_day(resolves_at.astimezone(_DEADLINE_ZONE).date())}"


def rows_need_their_deadline(rows: Sequence[tuple[str, str]], *, now: datetime) -> bool:
    """Whether a card must print each row's deadline. ``rows`` holds (who, deadline) pairs.

    A card whose rows all run to the end of this year needs no dates. Any other card does, or a
    reader would compare a chance by June with a chance by December.
    """
    deadlines = {deadline for _who, deadline in rows if deadline}
    one_row_each = len({who for who, _deadline in rows}) == len(rows)
    year_end = {f"before {now.year + 1}", f"{_CLOSES} December 31, {now.year}"}
    return bool(deadlines) and not (deadlines.issubset(year_end) and one_row_each)


def label_with_deadline(label: str, deadline: str) -> str:
    """Ana & Ben by June 30, 2025. With no date in the name: Ana & Ben, closes June 30, 2025."""
    return f"{label}{',' if deadline.startswith(_CLOSES) else ''} {deadline}"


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
