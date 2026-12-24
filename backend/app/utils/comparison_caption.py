"""Is a stored comparison caption still true of the rows in front of the reader? (#13551)

PILLAR: DISCOVER, TRUTH · SHIP: two sentences on a collection say why its top sits
above its bottom, and they are gone the moment that stops being so.

``comparison_caption_writer`` writes the words offline. They live in the collection's
own ``caption`` field beside the order they were written for. This is the reader's
half: it compares that order with the rows about to be shown, and answers yes or no.

When the order comes back, so does the caption, because the words are true again.

Pure: no database, network, clock or model, and nothing here can write a caption.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from itertools import pairwise
from typing import Any

from app.utils.graded_card import rendered_percent

COMPARISON_KIND = "comparison"

#: What a page needs to make the same check by itself while it is open.
ORDER_FIELDS = ("leaders", "last", "only", "holds_over")

#: A caption that rests on dated facts, such as records, is hidden after this long.
#: Seven days is what the market blurbs use too (``hook_staleness``).
MAX_FACT_AGE = timedelta(days=7)

#: What a row may say about its market and still have a chance to talk about.
_LIVE_STATUSES = frozenset({"", "open", "active", "scheduled", "live", "in_progress"})


class Hidden(str, Enum):
    """Why a stored caption is not shown."""

    UNREADABLE = "unreadable"
    OLD_FACTS = "old_facts"
    MEMBER_GONE = "named_member_settled_or_left"
    NEW_MEMBER = "a_new_member_joined"
    TIE = "tie"
    NEW_LEADER = "leader_order_changed"
    NEW_LAST = "last_places_changed"
    SHARE_CHANGED = "leaders_no_longer_hold_that_much"


@dataclass(frozen=True)
class Row:
    """A member that still has a chance, as the reader sees it."""

    id: str
    name: str
    shown: int  # the whole percent on the card


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def row_id(row: Mapping[str, Any]) -> str:
    """The outcome first: rows from one market all carry the same market id."""
    for key in ("outcome_id", "market_id", "event_id", "id"):
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _shown(row: Mapping[str, Any]) -> int | None:
    shown = row.get("rendered_percent")
    if type(shown) is int:
        return shown
    chance = row.get("probability")
    if isinstance(chance, (int, float)) and not isinstance(chance, bool):
        return rendered_percent(chance)
    return None


def _has_result(row: Mapping[str, Any]) -> bool:
    card = _mapping(row.get("card"))
    return bool(
        row.get("is_winner")
        or row.get("resolution_source")
        or row.get("is_settled")
        or row.get("settled")
        or _mapping(row.get("source_mark")).get("state") == "settled"
        or any(
            str(place.get("status") or "").strip().lower() not in _LIVE_STATUSES
            for place in (row, card)
        )
    )


def live_rows(rows: Iterable[Any]) -> tuple[Row, ...]:
    """The members that still have a chance, best first.

    A settled member shows its result and a withdrawn one has no number. Neither has
    a chance to compare, so neither is here.
    """
    live = []
    for row in rows:
        if not isinstance(row, Mapping) or _has_result(row):
            continue
        shown, identity = _shown(row), row_id(row)
        if shown is not None and identity:
            live.append(Row(identity, str(row.get("label") or "").strip(), shown))
    return tuple(sorted(live, key=lambda row: -row.shown))


def _ids(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return None
    return tuple(str(item) for item in value)


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def why_hidden(stored: Any, rows: Iterable[Any], *, now: datetime) -> Hidden | None:
    """Why this caption may not stand over these rows. ``None`` when it is still true.

    ``leaders``  the ids on top, in order. Same ids, same order, no tie.
    ``last``     the ids at the bottom, in any order. Empty when the words name none.
    ``only``     every id the words speak about. Absent when a new member is harmless.
    ``holds_over``  the points that the words say the leaders hold more than. Null when
                    they say nothing of the kind.
    ``facts_as_of``  the oldest dated fact. Null when no fact can go out of date.
    """
    if not isinstance(stored, Mapping) or stored.get("kind") != COMPARISON_KIND:
        return Hidden.UNREADABLE
    leaders, last = _ids(stored.get("leaders")), _ids(stored.get("last"))
    only = _ids(stored["only"]) if stored.get("only") is not None else ()
    holds_over = stored.get("holds_over")
    if not leaders or last is None or only is None:
        return Hidden.UNREADABLE
    if holds_over is not None and type(holds_over) is not int:
        return Hidden.UNREADABLE

    if stored.get("facts_as_of") is not None:
        as_of = _moment(stored["facts_as_of"])
        if as_of is None:
            return Hidden.UNREADABLE
        if not timedelta(0) <= now - as_of <= MAX_FACT_AGE:
            return Hidden.OLD_FACTS

    live = live_rows(rows)
    shown = {row.id: row.shown for row in live}
    if len(shown) != len(live):
        return Hidden.UNREADABLE  # two rows with one id cannot be put in order
    if not {*leaders, *last} <= shown.keys():
        return Hidden.MEMBER_GONE
    if only and not shown.keys() <= set(only):
        return Hidden.NEW_MEMBER

    top = [shown[member] for member in leaders]
    under_top = [chance for member, chance in shown.items() if member not in leaders]
    steps = [*top, *([max(under_top)] if under_top else [])]
    if any(upper < lower for upper, lower in pairwise(steps)):
        return Hidden.NEW_LEADER
    if any(upper == lower for upper, lower in pairwise(steps)):
        return Hidden.TIE

    bottom = [shown[member] for member in last]
    over_bottom = [chance for member, chance in shown.items() if member not in last]
    if bottom and over_bottom:
        if min(over_bottom) < max(bottom):
            return Hidden.NEW_LAST
        if min(over_bottom) == max(bottom):
            return Hidden.TIE

    if holds_over is None:
        return None
    still_held = sum(top) > holds_over and sum(under_top) < 100 - holds_over
    return None if still_held else Hidden.SHARE_CHANGED
