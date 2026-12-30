"""Owner-only: the labeled links that let friends and family in to grade (#16556).

Mounted inside ``admin.router``, so the signed-in account is resolved for these
the same way as for every other admin route.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.admin_utils import require_owner_account
from app.services import friends_round_service, get_db, get_db_rw
from app.services.grader_invites import (
    Invite,
    InviteNotFound,
    InviteRefused,
    InvitesUnavailable,
    clean_label,
    create_invite,
    invite_link,
    load_invites,
    set_invite_active,
)

router = APIRouter()


class NewInviteIn(BaseModel):
    label: str


class InviteSwitchIn(BaseModel):
    active: bool


def _shown(invite: Invite, joined: dict[str, int] | None = None) -> dict:
    return {
        "id": invite["id"],
        "label": invite["label"],
        "link": invite_link(invite),
        "active": invite["active"],
        "created_at": invite["created_at"],
        # How many accounts came in by this link. None when that is not known.
        "joined": None if joined is None else joined.get(invite["id"], 0),
    }


@router.get("/grader-invites")
async def list_grader_invites(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    """Every link, newest first, ready to copy."""
    require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        invites, _generation = await load_invites(db)
    except InvitesUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="The links could not be read just now."
        ) from exc
    joined = await friends_round_service.joined_by_link(db)
    return {"invites": [_shown(i, joined) for i in reversed(invites)]}


@router.post("/grader-invites", status_code=201)
async def create_grader_invite(
    body: NewInviteIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
):
    """Make a link with a name on it. It works straight away."""
    owner_id, _email = require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        label = clean_label(body.label)
    except InviteRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return _shown(await create_invite(db, label, owner_id=owner_id), {})
    except InviteRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvitesUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="The link was not saved. Try again in a moment."
        ) from exc


@router.patch("/grader-invites/{invite_id}")
async def switch_grader_invite(
    invite_id: str,
    body: InviteSwitchIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
):
    """Switch one link on or off."""
    require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return _shown(await set_invite_active(db, invite_id, body.active))
    except InviteNotFound as exc:
        raise HTTPException(status_code=404, detail="That link was not found.") from exc
    except InvitesUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="The switch was not saved. Try again in a moment."
        ) from exc
