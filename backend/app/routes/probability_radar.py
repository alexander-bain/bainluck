"""Your Probability Radar & Taste Profile (#16662).

Four addresses, all for the signed-in person:

* ``GET /api/radar/me`` reads the radar: the newest edition, how far the next one
  is and what earns it. It writes nothing and asks no model.
* ``POST /api/radar/me/refresh`` adds an edition that has been earned and tries
  once for a model's report on it. The page calls it only when the read says to.
* ``GET /api/radar/skill`` reads the counts the website plays a game out from.
* ``GET /api/radar/chances`` reads their own chance on each card of one game, and of
  beating the one person who sent them a Showdown (#16674). That last number is all
  any of the four says about anybody else.

None is part of the feed. ``GET /api/feed`` never reaches this module.
"""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user
from app.models.models import User
from app.routes.admin_utils import ACCESS_LEVEL_RANK, effective_access_level
from app.services import friends_round_service as rounds
from app.services import get_db, get_db_rw
from app.services import play_chances_service as play
from app.services import probability_radar_service as service

router = APIRouter(prefix="/api/radar", tags=["Probability Radar"])


def _who(user: User) -> tuple[int, bool]:
    """The account asking, and whether the grading page is open to it."""
    level = effective_access_level(user)
    return int(user.id), ACCESS_LEVEL_RANK[level] >= ACCESS_LEVEL_RANK[rounds.FRIEND]


async def _answer(response: Response, work: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    # One person's own numbers: never kept by a browser or anything in between.
    response.headers["Cache-Control"] = "no-store"
    try:
        return await work
    except service.RadarUnavailable as exc:
        raise HTTPException(
            503,
            "Could not load your radar. Try again in a minute.",
            headers={"Cache-Control": "no-store"},
        ) from exc


@router.get("/me")
async def my_radar(
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id, can_grade = _who(user)
    return await _answer(
        response, service.read_radar(db, user_id=user_id, can_grade=can_grade)
    )


@router.post("/me/refresh")
async def refresh_my_radar(
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    user_id, can_grade = _who(user)
    return await _answer(
        response, service.refresh_radar(db, user_id=user_id, can_grade=can_grade)
    )


@router.get("/skill")
async def my_skill_profile(
    response: Response,
    exclude_day: date | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _answer(
        response,
        service.read_skill_profile(db, user_id=int(user.id), exclude_day=exclude_day),
    )


@router.get("/chances")
async def my_chances(
    response: Response,
    day: date | None = Query(default=None),
    showdown: str | None = Query(default=None, min_length=4, max_length=32),
    cards: str | None = Query(default=None, min_length=1, max_length=400),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The chance this person gets each card right, for one game: a Daily by its day,
    a link Showdown by its code, or the cards a page dealt by their ids."""
    dealt = [part.strip() for part in (cards or "").split(",") if part.strip()]
    if sum(asked is not None for asked in (day, showdown, cards)) != 1:
        raise HTTPException(422, "Ask about one game: day, showdown or cards.")
    if len(dealt) > play.MAX_CARDS or (cards is not None and not dealt):
        raise HTTPException(422, f"Ask about 1 to {play.MAX_CARDS} cards.")
    user_id = int(user.id)
    if day is not None:
        work = play.read_daily(db, user_id=user_id, day=day)
    elif showdown is not None:
        work = play.read_showdown(db, user_id=user_id, round_code=showdown)
    else:
        work = play.read_dealt(db, user_id=user_id, card_ids=dealt)
    try:
        return await _answer(response, work)
    except play.NoSuchGame as exc:
        raise HTTPException(
            404, str(exc), headers={"Cache-Control": "no-store"}
        ) from exc
