"""Your Probability Radar & Taste Profile (#16662).

Two addresses, both for the signed-in person and about nobody else:

* ``GET /api/radar/me`` reads the radar: the newest edition, how far the next one
  is and what earns it. It writes nothing and asks no model.
* ``POST /api/radar/me/refresh`` adds an edition that has been earned and tries
  once for a model's report on it. The page calls it only when the read says to.

Neither is part of the feed. ``GET /api/feed`` never reaches this module.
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
