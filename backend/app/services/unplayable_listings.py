"""A coming game that cannot be played any more is not on a list (#16536).

THE CARDS THIS EXISTS FOR. `/api/events?sport=americanfootball_ncaaf`, production,
2026-12-23, four days after the first round of the College Football Playoff:

    15359461  Iowa at Notre Dame        Jan 1, 9 AM PT   priced a minute ago
    15359462  Tennessee at Notre Dame   Jan 1, 9 AM PT   71%, last priced Dec 19, 9:20 AM PT
    15362933  TBD at Notre Dame         Jan 1, 9 AM PT   no price
    15359350  Iowa at Tennessee         Dec 19, 9 AM PT  final 25-24

Before a round is played the sportsbooks list both games that can follow it. When it
is over they stop pricing one of them, and its row stays. All four quarterfinals
stood on the list three times.

WHY NOTHING ELSE REACHES IT. It is not a copy: its opponent is another team, so the
folds decline. `same_instant_refutation` asks about games whose start has passed and
wants a final for both teams.

THE PROOF. A team plays one game at a time, so of two games at one hour at most one is
real. Which one, the two opponents have settled themselves: they met before it, and the
one who lost is out. Every part is read from finished games by team id.

WHERE IT MAY NOT SPEAK:

* only in sports where ONE game decides a round. In a series a single result settles
  nothing (:data:`ONE_GAME_ROUNDS`);
* not while the two opponents have another game to play before it;
* not when the team itself lost in that round: then it meets the other loser, as in the
  consolation games of a college tournament;
* never about a row ESPN's own schedule holds.

A PLACEHOLDER ("TBD") is left out beside the one named game it stands for, unless
markets hang on it. With two named games left, all of them stay.

Nothing is written. The row stays in the table and its own page still opens.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, FuturesMarket, Sport

logger = logging.getLogger(__name__)

#: One game decides a round here. Never a sport that plays a series or two legs.
ONE_GAME_ROUNDS = frozenset(
    {
        "americanfootball_ncaaf",
        "americanfootball_nfl",
        "basketball_ncaab",
        "basketball_wncaab",
    }
)
#: Two starts this close are one slot: no team plays both.
SAME_SLOT = timedelta(minutes=60)
#: Games of one round are this close together.
SAME_ROUND = timedelta(hours=48)
#: How long before a game the one that decided its teams can lie.
LOOK_BACK = timedelta(days=21)
#: Listings are read this far on both sides of now.
AHEAD, BEHIND = timedelta(days=21), timedelta(days=14)

_UNPLAYED = frozenset({"scheduled", "suspended"})
_FINAL = frozenset({"completed", "closed"})
_PLACEHOLDERS = frozenset({"tbd", "tba", "to be determined", "to be announced"})
#: One read serves every page of this server process for this long.
_KEEP_SECONDS = 300.0


class Game(NamedTuple):
    id: int
    sport_id: int
    start: datetime
    status: str
    home: Optional[int]
    away: Optional[int]
    home_name: str
    away_name: str
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    espn_id: Optional[str] = None

    @property
    def teams(self) -> set[int]:
        return {team for team in (self.home, self.away) if team is not None}

    @property
    def is_unplayed(self) -> bool:
        return (
            self.status in _UNPLAYED
            and self.home_score is None
            and self.away_score is None
        )

    @property
    def loser(self) -> Optional[int]:
        """Who lost, or None while it is open and after a draw."""
        if self.status not in _FINAL or None in (self.home_score, self.away_score):
            return None
        if self.home_score == self.away_score:
            return None
        return self.home if self.home_score < self.away_score else self.away

    @property
    def placeholder(self) -> bool:
        return bool({_plain(self.home_name), _plain(self.away_name)} & _PLACEHOLDERS)

    def facing(self, team: int) -> Optional[int]:
        return self.away if team == self.home else self.home


def _plain(name: Optional[str]) -> str:
    return " ".join(str(name or "").split()).casefold()


def _same_slot(one: Game, other: Game) -> bool:
    return one.id != other.id and abs(one.start - other.start) <= SAME_SLOT


def _by_team(games: Iterable[Game]) -> dict[tuple[int, int], list[Game]]:
    """Each team's games. Only teams with two at one hour are kept."""
    found: dict[tuple[int, int], list[Game]] = defaultdict(list)
    for game in games:
        for team in game.teams:
            found[(game.sport_id, team)].append(game)
    return {
        key: sorted(rows)
        for key, rows in found.items()
        if any(_same_slot(a, b) for a in rows for b in rows)
    }


def _settled_by(
    listing: Game, team: int, rival: int, loser: int, games: Iterable[Game]
) -> Optional[Game]:
    """The game in which ``rival`` put ``loser`` out before this listing, or None."""
    games = [g for g in games if g.sport_id == listing.sport_id]
    meetings = [
        g
        for g in games
        if g.teams == {rival, loser}
        and timedelta(0) < listing.start - g.start <= LOOK_BACK
    ]
    last = max(meetings, key=lambda g: g.start, default=None)
    # The newest meeting counts. One that is still to be played has no loser yet.
    if last is None or last.loser != loser:
        return None
    if any(g.loser == team and abs(g.start - last.start) <= SAME_ROUND for g in games):
        return None
    return last


def unplayable(
    near: Iterable[Game], history: Iterable[Game]
) -> dict[int, tuple[int, int]]:
    """``{listing: (the game that is played instead, the game that settled it)}``.

    ``near`` holds the listings to judge and what else is on at the time, ``history``
    every game of the teams involved. A placeholder is settled by the named game.
    """
    history = list(history)
    slots = _by_team(near)
    out: dict[int, tuple[int, int]] = {}
    for (_sport, team), games in slots.items():
        for listing in games:
            loser = listing.facing(team)
            if not listing.is_unplayed or listing.espn_id or loser is None:
                continue
            for other in games:
                rival = other.facing(team)
                if rival in (None, loser) or not _same_slot(listing, other):
                    continue
                proof = _settled_by(listing, team, rival, loser, history)
                if proof is not None:
                    out[listing.id] = (other.id, proof.id)
    for (_sport, team), games in slots.items():
        for listing in games:
            if not (listing.is_unplayed and listing.placeholder):
                continue
            named = [
                g
                for g in games
                if _same_slot(listing, g) and not g.placeholder and g.id not in out
            ]
            if len({g.facing(team) for g in named}) == 1:
                out[listing.id] = (named[0].id, named[0].id)
    return out


#: Plain columns: nothing here is an ORM row, so nothing is loaded or kept in the session.
_EVENTS = Event.__table__.c
_COLUMNS = tuple(
    _EVENTS[name]
    for name in (
        "id",
        "sport_id",
        "commence_time",
        "status",
        "home_team_id",
        "away_team_id",
        "home_team_name",
        "away_team_name",
        "home_score",
        "away_score",
        "espn_id",
    )
)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


async def _games(session: AsyncSession, *where: Any) -> list[Game]:
    rows = (await session.execute(select(*_COLUMNS).where(*where))).all()
    return [Game(*row[:2], _aware(row[2]), *row[3:]) for row in rows]


async def _read(session: AsyncSession, now: datetime) -> dict[int, tuple[int, int]]:
    sports = select(Sport.id).where(Sport.key.in_(sorted(ONE_GAME_ROUNDS)))
    near = await _games(
        session,
        Event.sport_id.in_(sports),
        Event.status.in_(sorted(_UNPLAYED | _FINAL | {"live"})),
        Event.commence_time >= now - BEHIND,
        Event.commence_time <= now + AHEAD,
    )
    slots = _by_team(near)
    if not slots:
        return {}
    teams = sorted({t for rows in slots.values() for g in rows for t in g.teams})
    history = await _games(
        session,
        and_(
            Event.sport_id.in_({sport for sport, _team in slots}),
            or_(Event.home_team_id.in_(teams), Event.away_team_id.in_(teams)),
            Event.status.in_(sorted(_UNPLAYED | _FINAL | {"live"})),
            Event.commence_time >= now - BEHIND - LOOK_BACK,
            Event.commence_time <= now + AHEAD,
        ),
    )
    found = unplayable(near, history)
    stand_ins = [g.id for g in near if g.id in found and g.placeholder]
    if stand_ins:
        kept = await session.execute(
            select(FuturesMarket.event_id).where(FuturesMarket.event_id.in_(stand_ins))
        )
        for event_id in kept.scalars().all():
            found.pop(event_id, None)
    return found


_kept: Optional[tuple[float, dict[int, tuple[int, int]]]] = None


def clear_unplayable_listings() -> None:
    """Forget the kept answer (tests)."""
    global _kept
    _kept = None


def _may_be_unplayable(row: Any, now: datetime) -> bool:
    """Cheap gate over what the row already holds, so most pages cost no query."""
    # Read from what is loaded: a gate must not send a query of its own.
    sport = getattr(row, "__dict__", {}).get("sport")
    if getattr(sport, "key", None) not in ONE_GAME_ROUNDS:
        return False
    if getattr(row, "status", None) not in _UNPLAYED:
        return False
    if row.home_score is not None or row.away_score is not None:
        return False
    start = getattr(row, "commence_time", None)
    return start is not None and now - BEHIND <= _aware(start) <= now + AHEAD


async def unplayable_on_page(
    session: AsyncSession, events: Sequence[Any], now: Optional[datetime] = None
) -> dict[int, tuple[int, int]]:
    """The rows of this page that must not be printed. See :func:`unplayable`."""
    global _kept
    now = now or datetime.now(timezone.utc)
    asked = {e.id for e in events if _may_be_unplayable(e, now)}
    if not asked:
        return {}
    if _kept is None or time.monotonic() >= _kept[0]:
        until = time.monotonic() + _KEEP_SECONDS
        if _kept is not None:
            # While this page reads again, the others go on with the last answer.
            _kept = (until, _kept[1])
        _kept = (until, await _read(session, now))
    return {event_id: why for event_id, why in _kept[1].items() if event_id in asked}


async def without_unplayable(session: AsyncSession, events: list) -> list:
    """The page without them. A failure serves the page as it was (gotcha #42)."""
    try:
        gone = await unplayable_on_page(session, events)
    except Exception:  # noqa: BLE001
        logger.exception("unplayable listings: check failed; serving the page as it is")
        return events
    if not gone:
        return events
    logger.info("unplayable listings: %d left out (%s)", len(gone), sorted(gone)[:20])
    return [e for e in events if e.id not in gone]
