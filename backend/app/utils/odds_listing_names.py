"""One school's game, listed under another school's name. #14596.

THE ROW. Production, on two team pages on 2026-12-23, and in search when it was
reported on 2026-12-04:

    15357678  Lafayette Leopards @ Morehead St Eagles      Dec 2 22:15Z  suspended, no score

The Leopards were not there. Louisiana was, and won 66-59 (`15350781`). The odds
feed listed that game twice, with two of its own ids: once for the Louisiana Ragin'
Cajuns, and once, priced by a single sportsbook, for the Lafayette Leopards. The
University of Louisiana is in the city of Lafayette, and some venues still write it
that way: `15350781` itself is stored as "Louisiana-Lafayette". Lafayette College,
the Leopards, is in Pennsylvania.

WHY THE NAME IS FIXED HERE. A listing creates its own row and never joins another
by names and time (ruling 048), so by the time a row exists the wrong name is
stored and the game is on the site twice. The feed itself is the proof, and only
while it is being read: it says who really plays that opponent at that hour. So
the wrong copy is left out as the slate is read. Nothing is joined to it, renamed
or merged; the real listing already carries the game.

THE TABLE IS ABOUT NAMED SCHOOLS, like `VENUE_CLUB_SPELLINGS`, and each entry is
earned by a row that was really served. It runs one way: "Lafayette" is said of
Louisiana, and nobody calls the Leopards "Louisiana". Without the real listing
beside it a listing always stays, because then the Leopards may well be playing.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

#: The name a listing was given -> the school whose game it is, when the same slate
#: also lists that school against the same opponent at the same hour.
LISTED_UNDER_ANOTHER_SCHOOLS_NAME: dict[str, str] = {
    "Lafayette Leopards": "Louisiana Ragin' Cajuns",
}

#: The two listings are one game when they start this close together. An opponent
#: cannot host both schools inside an hour.
SAME_HOUR = timedelta(minutes=60)


def _key(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower()) if isinstance(name, str) else ""


_REAL_SCHOOL: dict[str, str] = {
    _key(listed): _key(real)
    for listed, real in LISTED_UNDER_ANOTHER_SCHOOLS_NAME.items()
}


def _start(listing: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(listing["commence_time"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def _real_listing(listing: dict, slate: list) -> dict | None:
    """The listing in ``slate`` that ``listing`` is a wrongly named copy of."""
    sides = _key(listing.get("home_team")), _key(listing.get("away_team"))
    start = _start(listing)
    if start is None:
        return None
    for named, opponent in (sides, sides[::-1]):
        real = _REAL_SCHOOL.get(named)
        if not real or not opponent:
            continue
        for other in slate:
            if not isinstance(other, dict):
                continue
            if {_key(other.get("home_team")), _key(other.get("away_team"))} != {
                real,
                opponent,
            }:
                continue
            other_start = _start(other)
            if other_start is not None and abs(other_start - start) <= SAME_HOUR:
                return other
    return None


def drop_misnamed_listings(slate: Any) -> Any:
    """``slate`` without the copies that name the wrong school.

    Every other listing comes back untouched and in order. Anything that is not a
    list of listings is returned as it came.
    """
    if not isinstance(slate, list):
        return slate
    kept = []
    for listing in slate:
        real = _real_listing(listing, slate) if isinstance(listing, dict) else None
        if real is None:
            kept.append(listing)
            continue
        logger.info(
            "odds feed: left out listing %s (%s at %s); listing %s is the same game "
            "under the right school's name",
            listing.get("id"),
            listing.get("away_team"),
            listing.get("home_team"),
            real.get("id"),
        )
    return kept
