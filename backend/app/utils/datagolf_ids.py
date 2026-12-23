"""The ids we give DataGolf's markets, and telling one year of a tournament from the next.

    datagolf:{tour}:{event}:{type}           datagolf:pga:14:win
    datagolf:{tour}:{event}-{year}:{type}    datagolf:pga:14-2021:win

DataGolf keeps one number for a PGA tournament for good (14 is the Masters, every year)
and our id is unique, so a tournament that came back found its id held by last year's
finished market and got no market of its own (#13985). A year that finds the plain id
taken by an EARLIER year now gets a dated one. Nothing stored is renamed, and a
tournament that has not come back yet keeps the plain id it always had.

So the event part is not always DataGolf's own number: ask :func:`parse_datagolf_id`.
`tests/test_datagolf_returning_tournament_13985.py` fails code that reads it by hand.
Everything else about an id is unchanged. The type is still the fourth part, and
`LIKE 'datagolf:pga:14:%'` cannot match another year, so :attr:`DataGolfId.prefix` is
exactly the rows of one edition.

Pure: no database, no clock, nothing imported from the app.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, TypeVar

#: How far from a tournament a date may sit and still be about that year's playing.
#: A venue closes a golf market up to about two weeks after the last putt, and no
#: tournament has come back in less than five months.
EDITION_DATE_MATCH_WINDOW = timedelta(days=21)

#: First day to last, as `DataGolfAPIService.get_schedule` works out an end date.
_TOURNAMENT_LENGTH = timedelta(days=3)

#: The year is exactly four digits after a dash, so the DP World Tour's own ids, which
#: start with one (`2026140`), are never taken for a dated id.
_DATED_EVENT_RE = re.compile(r"(?P<event>.+)-(?P<year>20[0-9]{2})")

_Found = TypeVar("_Found")


class DataGolfId(NamedTuple):
    """One stored id, taken apart."""

    tour: str
    #: DataGolf's own event id, the one to send back to DataGolf.
    event_id: str
    #: The year in a dated id. `None` for a plain one, whose row's dates say the year.
    year: int | None
    market_type: str

    @property
    def prefix(self) -> str:
        """The id up to its type: every market of this edition and no other year's."""
        return datagolf_id(self.tour, self.event_id, "", self.year)


def datagolf_id(
    tour: str, event_id: str, market_type: str, year: int | None = None
) -> str:
    """Build a market id; with ``year``, the dated one a returning tournament takes."""
    event = f"{event_id}-{year}" if year else event_id
    return f"datagolf:{tour}:{event}:{market_type}"


def parse_datagolf_id(external_id: str | None) -> DataGolfId | None:
    """Take an id apart. `None` for anything that is not one of ours, so a truncated or
    foreign id can never be read as an event."""
    parts = (external_id or "").split(":")
    if len(parts) != 4 or not all(parts) or parts[0] != "datagolf":
        return None
    _, tour, event, market_type = parts
    dated = _DATED_EVENT_RE.fullmatch(event)
    if dated:
        return DataGolfId(tour, dated["event"], int(dated["year"]), market_type)
    return DataGolfId(tour, event, None, market_type)


def pick_edition(
    editions: Iterable[tuple[datetime, _Found]], *dates: datetime | None
) -> _Found | None:
    """What was found for the one YEAR of a tournament that a market is about.

    A name cannot say the year ("Masters Tournament Winner" is every year), so each
    edition comes with its first day and the market's own dates choose. EVERY date it
    carries must sit within three weeks of that year's tournament. A market with no
    date, or with dates in two different years, belongs to none of them: the caller
    leaves it as it is rather than grade or date it from the wrong year.
    """
    known = [_utc(day) for day in dates if day is not None]
    if not known:
        return None
    for first_day, found in editions:
        opens = _utc(first_day) - EDITION_DATE_MATCH_WINDOW
        shuts = _utc(first_day) + _TOURNAMENT_LENGTH + EDITION_DATE_MATCH_WINDOW
        if all(opens <= day <= shuts for day in known):
            return found
    return None


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)
