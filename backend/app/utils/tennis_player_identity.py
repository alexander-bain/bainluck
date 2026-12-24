"""Bind an anchored singles match to the athletes on ESPN's scorecard."""

import re
from typing import Any

from sqlalchemy import func, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Sport, Team
from app.utils.player_names import orient_sides

_TOUR_BY_DRAW = {"mens-singles": "atp", "womens-singles": "wta"}
_PLAYER_SLUG = re.compile(r"(?:atp|wta)-player-[1-9][0-9]*")

Athlete = tuple[int, str]
AnchoredPlayers = tuple[str, tuple[Athlete, Athlete]]


def is_tennis_player_slug(slug: str | None) -> bool:
    return isinstance(slug, str) and _PLAYER_SLUG.fullmatch(slug) is not None


def not_a_tennis_player_row():
    """SQL: this ``teams`` row is not a tour player (a row with no address is not)."""
    return func.coalesce(Team.slug, "").op("!~")(f"^{_PLAYER_SLUG.pattern}$")


async def tour_player_rows(session: AsyncSession, events) -> set[int]:
    """Which of the team rows these matches hold are tour players.

    The discovery job ties a listed tournament's matches to rows it made from the
    names alone (#13144). Those are not players, so such a match still needs its two.
    """
    held = {
        team_id
        for event in events
        for team_id in (
            getattr(event, "home_team_id", None),
            getattr(event, "away_team_id", None),
        )
        if team_id is not None
    }
    if not held:
        return set()
    rows = await session.execute(
        select(Team.id).where(Team.id.in_(sorted(held)), _is_a_player_row())
    )
    return set(rows.scalars().all())


def _is_a_player_row():
    slug = func.coalesce(Team.slug, "")
    return or_(slug.like("atp-player-%"), slug.like("wta-player-%"))


def _open_to(side, player_row_id: int):
    """This side is empty, already this player, or tied to a row made from the name."""
    made_from_the_name = (
        select(Team.id).where(Team.id == side, not_(_is_a_player_row())).exists()
    )
    return or_(side.is_(None), side == player_row_id, made_from_the_name)


def anchored_tennis_players(
    ours: list[str], competition: dict[str, Any]
) -> AnchoredPlayers | None:
    tour = _TOUR_BY_DRAW.get(competition.get("draw"))
    sides = orient_sides(ours, competition.get("sides") or [])
    if tour is None or sides is None:
        return None
    home, away = sides
    home_id, away_id = home.get("espn_athlete_id"), away.get("espn_athlete_id")
    if any(type(value) is not int or value <= 0 for value in (home_id, away_id)):
        return None
    if home_id == away_id or not home.get("name") or not away.get("name"):
        return None
    return tour, ((home_id, home["name"]), (away_id, away["name"]))


async def bind_tennis_match_players(
    session: AsyncSession,
    event_id: int,
    competition_id: str,
    players: AnchoredPlayers,
) -> bool:
    """Keep one tour row per ESPN athlete. Bind only an event with that match anchor."""
    anchor = await session.scalar(
        select(Event.id)
        .where(Event.id == event_id, Event.espn_id == competition_id)
        .with_for_update()
    )
    if anchor is None:
        return False

    tour, sides = players
    sport_id = await session.scalar(
        select(Sport.id).where(Sport.key == f"tennis_{tour}")
    )
    if sport_id is None:
        return False

    players_by_slug = {
        f"{tour}-player-{athlete_id}": str(athlete_id) for athlete_id, _ in sides
    }
    names = {str(athlete_id): name for athlete_id, name in sides}
    await session.execute(
        insert(Team)
        .values(
            [
                {
                    "sport_id": sport_id,
                    "espn_id": athlete_id,
                    "name": names[athlete_id],
                    "slug": slug,
                }
                for slug, athlete_id in sorted(players_by_slug.items())
            ]
        )
        .on_conflict_do_nothing(index_elements=[Team.slug])
    )
    rows = await session.execute(
        select(Team.id, Team.espn_id, Team.slug).where(
            Team.sport_id == sport_id, Team.slug.in_(players_by_slug)
        )
    )
    team_ids = {
        athlete_id: team_id
        for team_id, athlete_id, slug in rows
        if players_by_slug.get(slug) == athlete_id
    }
    if len(team_ids) != 2:
        return False

    home_id, away_id = (team_ids[str(athlete_id)] for athlete_id, _ in sides)
    result = await session.execute(
        update(Event)
        .where(
            Event.id == event_id,
            Event.espn_id == competition_id,
            _open_to(Event.home_team_id, home_id),
            _open_to(Event.away_team_id, away_id),
        )
        .values(home_team_id=home_id, away_team_id=away_id)
        .execution_options(synchronize_session=False)
    )
    return bool(result.rowcount)
