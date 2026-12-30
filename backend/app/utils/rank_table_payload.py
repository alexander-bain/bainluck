"""#16554 / #12288: what a hub or Discover sends for the table of who is #1, #2 and #3.

Input: one podium from ``build_podium_cards`` and its markets, each with its whole list of
answers as its page has it. Output: the payload that ``frontend/lib/rankTablePayload.ts`` turns
into ``RankTableCard``, or the #1 market to show on its ordinary card, with the reason.

The numbers are the ones on each market's own page. ``normalize_display_probs`` shares 100
over the whole list before any row is picked, and the highest chance of a place comes from
that same list, also when its owner is not in the table.

Nothing calls this yet, and the switch is off. The rules repeat ``rankBoardGap`` in
``frontend/lib/rankTable.ts``; both test suites read the same cases, so they cannot drift.
"""

from __future__ import annotations

import math
import os
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, NamedTuple

from app.utils.discover_comparison_inputs import (
    DEADLINES,
    Record,
    identifier,
    instant,
    key,
    live,
    probability,
)
from app.utils.discover_podium import _OTHER
from app.utils.graded_card import rendered_percent
from app.utils.outcome_display import mark_kalshi_ask_ceilings, normalize_display_probs

#: The same day that `discover_kalshi_ranks` allows between a poll and its table.
MAX_AGE = timedelta(days=1)
#: Chances are read and rounded one market at a time, so a total may be two points over.
MOST_IN_TOTAL = 1.02 + 1e-9


class Words(NamedTuple):
    """The surface's own words. A list's template is not a sentence for a reader."""

    title: str
    #: What a row is: "Song", "Show", "Model", "Team".
    subject: str
    #: The one period of all places: "This week".
    period: str


class _Chance(NamedTuple):
    """In the order that decides who leads: the page's chance, then its whole percent."""

    probability: float
    percent: int

    def sent(self) -> dict[str, float | int]:
        return {"probability": self.probability, "rendered_percent": self.percent}


class _Gap(Exception):
    """The first reason why this podium can't be a table."""


def rank_table_enabled() -> bool:
    """One setting for the server and the website. Off unless it is exactly "1"."""
    return os.getenv("NEXT_PUBLIC_RANK_TABLE") == "1"


def _page(market: Record, now: datetime) -> tuple[dict[str, _Chance], datetime]:
    """Each answer's chance as the market's page prints it, and the oldest reading."""
    if market.get("mutually_exclusive") is not True:
        raise _Gap("places")
    legs = market.get("outcomes") or ()
    stamps = [instant(leg.get("last_updated")) for leg in legs]
    if not legs or any(at is None or not now - MAX_AGE < at <= now for at in stamps):
        raise _Gap("stale")
    if not live(market, now) or not all(live(leg, now, parent=market) for leg in legs):
        raise _Gap("decided")
    rows = [
        {
            "id": identifier(leg),
            "name": leg.get("name"),
            "probability": probability(leg),
        }
        for leg in legs
    ]
    mark_kalshi_ask_ceilings(
        SimpleNamespace(source=market.get("source"), status=market.get("status")),
        rows,
        {
            identifier(leg): SimpleNamespace(
                current_yes_bid=leg.get("current_yes_bid"),
                current_yes_ask=leg.get("current_yes_ask"),
                is_winner=leg.get("is_winner"),
                resolution_source=leg.get("resolution_source"),
            )
            for leg in legs
        },
    )
    # The highest chance of a place is unknown while anybody's chance of it is unknown.
    if any(r["probability"] is None and not r.get("kalshi_no_bid") for r in rows):
        raise _Gap("chance")
    normalize_display_probs(
        rows, mutually_exclusive=True, question=str(market.get("name") or "") or None
    )
    chances = {
        row["id"]: _Chance(
            row["probability"],
            (
                rendered_percent(row["probability"]) or 0
                if row.get("rendered_percent") is None
                else row["rendered_percent"]
            ),
        )
        for row in rows
        # Nobody offers to buy this answer. The page prints a ceiling for it, not a chance.
        if not row.get("kalshi_no_bid")
    }
    if not chances:
        raise _Gap("chance")
    return chances, min(at for at in stamps if at is not None)


def _most_outside(
    fields: Sequence[Record],
    pages: Sequence[Mapping[str, _Chance]],
    shown: set[tuple[int, str]],
) -> float:
    """The most that one contender who is not in the table has over all places together.

    An answer like "Other" can be somebody else for each place, so it is nobody here. The
    same name with another artist or entity is another contender. Matches carry on: #1 and
    #2 by name, and #2 and #3 by entity, are one contender in all three.
    """
    chances: list[float] = []
    members: defaultdict[tuple[str, ...], list[int]] = defaultdict(list)
    known: defaultdict[tuple[str, ...], set[tuple[str, str]]] = defaultdict(set)
    for place, (field, page) in enumerate(zip(fields, pages, strict=True)):
        for leg in field["outcomes"]:
            answer, name = identifier(leg), key(leg.get("name"))
            if (place, answer) in shown or answer not in page or name in _OTHER:
                continue
            entity, artist = (
                None if leg.get(kind) is None else key(str(leg[kind]))
                for kind in ("entity_id", "artist")
            )
            groups = [("name", name)]
            if artist is not None:
                groups.append(("artist", name, artist))
                known["name", name].add(("artist", artist))
            if entity is not None:
                for group in groups:
                    known[group].add(("entity", entity))
                groups.append(("entity", entity))
            for group in groups:
                members[group].append(len(chances))
            chances.append(page[answer].probability)
    contender = list(range(len(chances)))
    for group, legs in members.items():
        # Two artists, or two entities, are two contenders.
        if len({kind for kind, _ in known[group]}) == len(known[group]):
            same = {contender[leg] for leg in legs}
            contender = [min(same) if one in same else one for one in contender]
    totals: defaultdict[int, float] = defaultdict(float)
    for one, chance in zip(contender, chances, strict=True):
        totals[one] += chance
    return max(totals.values(), default=0.0)


def _check(
    rows: Sequence[Sequence[_Chance]],
    highest: Sequence[_Chance],
    most_outside: float,
    everybody: Sequence[float],
) -> None:
    """The rules of ``rankBoardGap`` that are about the numbers, in its order."""
    everything = [chance.probability for row in [*rows, highest] for chance in row]
    if any(chance.probability <= 0 for chance in highest):
        raise _Gap("chance")
    if max(everything) >= 1:
        raise _Gap("decided")
    places = list(zip(*rows, strict=True))
    outside = [
        not any(
            chance.probability >= top.probability and chance.percent >= top.percent
            for chance in place
        )
        for place, top in zip(places, highest, strict=True)
    ]
    if outside[0]:
        raise _Gap("favorite")
    totals = [sum(chance.probability for chance in row) for row in rows]
    totals.append(most_outside)
    # The rows are six at most. A place's whole list can be impossible while they add up.
    totals += everybody
    totals += [
        sum(chance.probability for chance in place) + (top.probability if out else 0)
        for place, top, out in zip(places, highest, outside, strict=True)
    ]
    if max(totals) > MOST_IN_TOTAL:
        raise _Gap("total")


def build_rank_table(
    podium: Mapping[str, Any],
    markets: Mapping[str, Record],
    words: Words,
    *,
    now: datetime,
) -> dict[str, Any]:
    """The table's payload, or ``{"kind": "ranked_fallback", ...}`` with the #1 market.

    ``markets`` maps a market ID, as text, to the market with its whole list of answers.
    """
    ids = [str(market_id) for market_id in podium.get("market_ids") or ()]
    try:
        columns = list(podium.get("columns") or ())
        if (
            columns not in ([1, 2], [1, 2, 3])
            or len(ids) != len(columns)
            or len(set(ids)) != len(ids)
            or any(market_id not in markets for market_id in ids)
        ):
            raise _Gap("places")
        fields = [markets[market_id] for market_id in ids]
        ends = [instant(field.get("resolution_date")) for field in fields]
        if ends[0] is None or any(end != ends[0] for end in ends):
            raise _Gap("period")
        people = podium.get("rows") or ()
        names = [key(row.get("name")) for row in people]
        if len(people) < 2 or not all(names) or len(set(names)) != len(names):
            raise _Gap("contenders")

        pages, read = zip(*(_page(field, now) for field in fields), strict=True)
        rows, shown = [], set()
        for row in people:
            answers = [str(answer) for answer in row.get("outcome_ids") or ()]
            if len(answers) != len(pages) or any(
                answer not in page for answer, page in zip(answers, pages, strict=True)
            ):
                raise _Gap("chance")
            shown.update(enumerate(answers))
            rows.append(
                [page[answer] for answer, page in zip(answers, pages, strict=True)]
            )
        highest = [max(page.values()) for page in pages]
        most_outside = _most_outside(fields, pages, shown)
        everybody = [
            math.fsum(chance.probability for chance in page.values()) for page in pages
        ]
        _check(rows, highest, most_outside, everybody)
    except _Gap as gap:
        return {
            "kind": "ranked_fallback",
            "market_id": ids[0] if ids else None,
            "reason": str(gap),
        }

    closes = [
        at
        for field in fields
        for row in (field, *field["outcomes"])
        for at in (instant(row.get(name)) for name in DEADLINES)
        if at
    ]
    return {
        "kind": "rank_table",
        **words._asdict(),
        "places": [
            {
                "place": place,
                "market_id": market_id,
                "highest": top.sent(),
                "total": total,
            }
            for place, market_id, top, total in zip(
                columns, ids, highest, everybody, strict=True
            )
        ],
        "rows": [
            {
                "name": person["name"],
                "detail": person.get("artist"),
                "art_key": person.get("art_key"),
                "chances": [chance.sent() for chance in chances],
            }
            for person, chances in zip(people, rows, strict=True)
        ],
        # The website can't see who was left out, so it gets this and each place's total.
        "most_outside": most_outside,
        # A page that stays open, or one from a cache, drops the table at this time.
        "good_until": min(min(read) + MAX_AGE, *closes).isoformat(),
    }


def rank_table_or_first_place(
    podium: Mapping[str, Any],
    markets: Mapping[str, Record],
    words: Words,
    *,
    now: datetime,
) -> dict[str, Any]:
    """:func:`build_rank_table` behind the switch: while it is off, always the #1 card."""
    if rank_table_enabled():
        return build_rank_table(podium, markets, words, now=now)
    first = next(iter(podium.get("market_ids") or ()), None)
    return {
        "kind": "ranked_fallback",
        "market_id": None if first is None else str(first),
        "reason": "off",
    }
