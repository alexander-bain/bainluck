"""The addresses behind a friends-and-family round (#16556).

Opened from a labeled link. The first two need the link's code and no account, and
save nothing. Everything after that needs an account, because no pick is ever saved
without the person who made it.

Mounted under ``/api/auth`` because a link is a way in. A friend never reaches an
``/api/admin`` address, and the ``friend`` level opens none of them.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user
from app.models.models import User
from app.routes.admin_utils import ACCESS_LEVEL_RANK, effective_access_level
from app.services import friends_round_service as rounds
from app.services import get_db, get_db_rw

router = APIRouter(prefix="/friends", tags=["Friends Round"])

#: The secret part of a link. It is called ``token`` on the wire because that is a name
#: the error reporter removes. It keeps the rest of a request's body, for one in ten.
Code = Field(alias="token", min_length=8, max_length=64)
OptionId = Field(min_length=1, max_length=24)
T = TypeVar("T")


class OpenIn(BaseModel):
    code: str = Code


class WarmUpPick(BaseModel):
    market_id: int = Field(gt=0)
    option: str = OptionId


class WarmUpIn(OpenIn):
    a: WarmUpPick
    b: WarmUpPick


class JoinIn(OpenIn):
    #: The two markets of the warm-up pair, so they are not dealt again.
    seen: list[int] = Field(default_factory=list, max_length=2)


class GuessesIn(BaseModel):
    pair_id: str = Field(min_length=1, max_length=64)
    a: str = OptionId
    b: str = OptionId
    play_ms: int = Field(default=0, ge=0, le=rounds.MAX_PLAY_MS)


class PickIn(BaseModel):
    pair_id: str = Field(min_length=1, max_length=64)
    verdict: Literal["a_better", "b_better", "both_great", "both_dull"]


async def _answer(response: Response, work: Awaitable[T]) -> T:
    """Run one request. Each way it can fail keeps its own code and plain words."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return await work
    except rounds.LinkClosed as exc:
        raise HTTPException(410, "This link does not work.") from exc
    except rounds.TakenOff as exc:
        raise HTTPException(
            403, "This account cannot play any more. Ask whoever invited you."
        ) from exc
    except rounds.RoundRefused as exc:
        raise HTTPException(409, str(exc)) from exc
    except rounds.RoundUnavailable as exc:
        raise HTTPException(
            503, "Could not load the cards. Try again in a minute."
        ) from exc


async def player(user: User = Depends(get_current_user)) -> tuple[int, str]:
    """The account that is playing, and its level. Read once, before any rollback."""
    level = effective_access_level(user)
    if ACCESS_LEVEL_RANK[level] < ACCESS_LEVEL_RANK[rounds.FRIEND]:
        raise HTTPException(403, "Open the link you were sent to play.")
    return int(user.id), level


@router.post("/open")
async def open_link(
    body: OpenIn, response: Response, db: AsyncSession = Depends(get_db)
):
    return await _answer(response, rounds.warm_up(db, body.code))


@router.post("/warm-up")
async def answer_warm_up(
    body: WarmUpIn, response: Response, db: AsyncSession = Depends(get_db)
):
    picks = {
        "a": (body.a.market_id, body.a.option),
        "b": (body.b.market_id, body.b.option),
    }
    return await _answer(response, rounds.answer_warm_up(db, body.code, picks))


@router.post("/join")
async def join(
    body: JoinIn,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Let this account in, then deal its first round."""
    user_id, level = int(user.id), effective_access_level(user)

    async def let_in() -> dict[str, Any]:
        await rounds.join(
            db, user_id=user_id, level=level, code=body.code, seen=body.seen
        )
        return await rounds.deal_round(db, user_id=user_id, level=level, by_link=True)

    return await _answer(response, let_in())


@router.post("/round")
async def deal_round(
    response: Response,
    who: tuple[int, str] = Depends(player),
    db: AsyncSession = Depends(get_db_rw),
):
    """The round under way, or a new one. A paid helper is sent to their own page."""
    return await _answer(response, rounds.deal_round(db, user_id=who[0], level=who[1]))


@router.post("/guesses")
async def save_guesses(
    body: GuessesIn,
    response: Response,
    who: tuple[int, str] = Depends(player),
    db: AsyncSession = Depends(get_db_rw),
):
    return await _answer(
        response,
        rounds.save_guesses(
            db,
            user_id=who[0],
            pair_id=body.pair_id,
            picks={"a": body.a, "b": body.b},
            play_ms=body.play_ms,
        ),
    )


@router.post("/pick")
async def save_pick(
    body: PickIn,
    response: Response,
    who: tuple[int, str] = Depends(player),
    db: AsyncSession = Depends(get_db_rw),
):
    return await _answer(
        response,
        rounds.save_pick(
            db, user_id=who[0], level=who[1], pair_id=body.pair_id, verdict=body.verdict
        ),
    )
