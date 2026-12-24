"""Canonical NFL week and round identities shared by assembly and readers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

STAGE_PRESEASON = "Pre Season"
STAGE_REGULAR = "Regular Season"
STAGE_POSTSEASON = "Post Season"

#: StatPal's three stage names, exactly as served, to the slug fragment each
#: puts in a container slug. The regular season is the default and carries none.
_STAGE_SLUGS = {
    STAGE_PRESEASON: "preseason-",
    STAGE_REGULAR: "",
    STAGE_POSTSEASON: "postseason-",
}

#: `round_info` is `"<stage> / <week>"` (`StatPalAPIService._parse_nfl_season_schedule`).
_ROUND_SEPARATOR = " / "

#: StatPal names the playoff rounds instead of numbering them, in this order
#: (tests/fixtures/statpal_nfl_post_season_placeholders_20260909.json). A round's
#: place in the order is its number, so it has one slug like any other week:
#: ``nfl-2026-postseason-week-1`` is the Wild Card round (#12609).
POSTSEASON_ROUNDS = (
    "Wild Card",
    "Divisional Round",
    "Conference Championships",
    "Pro Bowl",
    "Super Bowl",
)

#: Every other week needs its number. `Hall of Fame Weekend` is a real stage name
#: without one, and falls out as `no_week_identity` rather than being guessed one.
_WEEK_RE = re.compile(r"^Week (\d{1,2})$")
_WEEK_SLUG_RE = re.compile(r"^nfl-(\d{4})-(?:preseason-|postseason-)?week-(\d{1,2})$")


@dataclass(frozen=True)
class NflWeek:
    """One NFL week, named by the three values the authority files it under."""

    season: int
    week: int
    stage: str = STAGE_REGULAR

    def __post_init__(self) -> None:
        if self.stage not in _STAGE_SLUGS:
            raise ValueError(
                f"stage={self.stage!r} is not one of {sorted(_STAGE_SLUGS)}"
            )
        if self.week < 1:
            raise ValueError(f"week={self.week!r} must be 1 or more")

    @property
    def slug(self) -> str:
        return f"nfl-{self.season}-{_STAGE_SLUGS[self.stage]}week-{self.week}"

    @property
    def week_name(self) -> str:
        """``Week 16``, ``Pre Season Week 2``, or a playoff round's own name."""
        if self.stage == STAGE_POSTSEASON and self.week <= len(POSTSEASON_ROUNDS):
            return POSTSEASON_ROUNDS[self.week - 1]
        prefix = "" if self.stage == STAGE_REGULAR else f"{self.stage} "
        return f"{prefix}Week {self.week}"

    @property
    def display_name(self) -> str:
        return f"NFL {self.season} · {self.week_name}"


def parse_round_identity(round_info: Optional[str]) -> Optional[tuple[str, int]]:
    """``"Regular Season / Week 1"`` → ``("Regular Season", 1)``; else None.

    ``"Post Season / Wild Card"`` → ``("Post Season", 1)``. Exact, not fuzzy: an
    unknown stage, an unnumbered week or an unknown round is no identity, and no
    identity is an exclusion the report names — never a nearest guess.
    """
    if not isinstance(round_info, str):
        return None
    parts = round_info.split(_ROUND_SEPARATOR)
    if len(parts) != 2:
        return None
    stage, week = (p.strip() for p in parts)
    if stage not in _STAGE_SLUGS:
        return None
    if stage == STAGE_POSTSEASON and week in POSTSEASON_ROUNDS:
        return stage, POSTSEASON_ROUNDS.index(week) + 1
    match = _WEEK_RE.match(week)
    if match is None:
        return None
    return stage, int(match.group(1))


def parse_nfl_week_slug(slug: str) -> NflWeek | None:
    """Return the week only when its canonical slug matches byte for byte."""
    if not isinstance(slug, str):
        return None
    match = _WEEK_SLUG_RE.fullmatch(slug)
    if match is None:
        return None
    season, week = int(match.group(1)), int(match.group(2))
    if week < 1:
        return None
    for stage in _STAGE_SLUGS:
        identity = NflWeek(season=season, week=week, stage=stage)
        if identity.slug == slug:
            return identity
    return None
