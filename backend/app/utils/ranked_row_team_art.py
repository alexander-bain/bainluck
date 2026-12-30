"""The logo and colour a ranked row shows for the team it names (#13776, #14888).

A Discover card that ranks teams ("Division winner") lists one row per team. The
app draws a picture beside a row that carries one, and no row carried one.

A link to a team is not enough: an option that names a PLAYER is linked to the
player's club too, and now and then an option sits on the wrong club ("Los Angeles
Angels" on the Dodgers' row, #8627). So the row's own name must be one of the
club's names, read by the matcher that links options to clubs in the first place
("Denver", "Los Angeles D", "Montana St."). Any other row keeps today's look.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Team
from app.utils.team_linking import match_outcome_to_league_team

#: ESPN's stand-in picture for a team it has no logo for. The grouped cards refuse
#: it by the same ending (`container_machinery._extract_team_crest_record`; that
#: module reaches `routes.feed`, so importing it here would close an import loop).
_STAND_IN_LOGO_ENDING = "/default.png"


class TeamArt(NamedTuple):
    """One team's picture, with the names a row has to match to wear it."""

    name: str
    alternate_names: tuple[str, ...]
    art: dict[str, str]


async def team_art_by_id(
    db: AsyncSession, team_names: Mapping[int, str]
) -> dict[int, TeamArt]:
    """`{team_id: TeamArt}` for the teams that have a logo, in one read per pool.

    ``team_names`` is the map the feed has already resolved for the same pool, so a
    pool that names no team asks nothing. A team with no logo, or only the stand-in
    picture, is absent: its rows keep the letters.
    """
    if not team_names:
        return {}
    rows = await db.execute(
        select(
            Team.id,
            Team.abbreviation,
            Team.alternate_names,
            Team.logo_url_small,
            Team.logo_url_large,
            Team.primary_color,
        ).where(Team.id.in_(list(team_names)))
    )
    found: dict[int, TeamArt] = {}
    for team_id, abbreviation, aliases, small, large, color in rows.all():
        logo = next((url for url in (small, large) if _is_a_real_logo(url)), None)
        if logo is None:
            continue
        found[team_id] = TeamArt(
            name=team_names[team_id],
            alternate_names=tuple(
                alias
                for alias in (aliases if isinstance(aliases, list) else ())
                if isinstance(alias, str)
            ),
            art={
                "url": logo.strip(),
                "kind": "team_logo",
                "detail": (abbreviation or "").strip().upper(),
                # Empty when we hold no colour: a made-up one would be painted.
                "accent_color": (color or "").strip(),
            },
        )
    return found


def ranked_row_team_art(
    outcome: Any, team_art: Mapping[int, TeamArt]
) -> dict[str, str] | None:
    """The picture for this row, or None when the row is not that team itself."""
    team = team_art.get(getattr(outcome, "team_id", None))
    if team is None or not _names_the_team(
        outcome.name, team.name, team.alternate_names
    ):
        return None
    return dict(team.art)


def _is_a_real_logo(url: str | None) -> bool:
    """A secure address that is not the stand-in (the app draws https only)."""
    link = (url or "").strip()
    return link.startswith("https://") and not link.endswith(_STAND_IN_LOGO_ENDING)


@lru_cache(maxsize=8192)
def _names_the_team(
    outcome_name: str | None, team_name: str, alternate_names: tuple[str, ...]
) -> bool:
    team = {"id": 0, "name": team_name, "alternate_names": list(alternate_names)}
    return match_outcome_to_league_team(outcome_name or "", [team]) is not None
