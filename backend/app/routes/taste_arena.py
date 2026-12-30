"""Taste Arena API routes (/api/admin/taste-arena/*)."""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.admin_utils import (
    _check_admin_secret,
    account_access_level,
    account_user_display_name,
    account_user_email,
    account_user_id,
    require_owner_account,
)
from app.services import friends_round_service, get_db, get_db_rw, pick_results
from app.services.helper_payouts import SettlementStateUnavailableError
from app.services.taste_arena_service import (
    DurableWriteError,
    MAX_RATE_CENTS,
    MIN_RATE_CENTS,
    build_next_duel,
    get_arena_state,
    get_owner_overview,
    mark_helper_paid,
    submit_duel_turn,
    undo_last_duel_turn,
    update_helper_rate,
)

router = APIRouter(prefix="/taste-arena", tags=["Taste Arena"])


def _caller_identity(request: Request) -> tuple[int, str, str, str]:
    """Extract authenticated caller metadata after ``_check_admin_secret`` passes."""
    uid = account_user_id(request)
    email = account_user_email(request) or ""
    display_name = account_user_display_name(request) or ""
    level = account_access_level(request) or "labeler"
    if uid is None:
        # Machine-token fallback for local/automated smoke calls
        uid = 0
        display_name = display_name or "Machine Admin"
        level = "admin"
    return uid, email, display_name, level


class TurnRequest(BaseModel):
    duel_id: str = Field(..., min_length=1, max_length=64)
    card_a_id: int
    card_b_id: int
    guess_a: Optional[Any] = None
    guess_b: Optional[Any] = None
    verdict: Literal["a_better", "b_better", "both_great", "both_dull"]
    issue_tags: list[str] = Field(default_factory=list)
    play_ms: int = Field(default=0, ge=0, le=600_000)
    enable_llm_quip: bool = True


class HelperRateRequest(BaseModel):
    user_id: int
    rate_cents: int = Field(..., ge=MIN_RATE_CENTS, le=MAX_RATE_CENTS)


class MarkPaidRequest(BaseModel):
    user_id: int
    amount_cents: int = Field(..., gt=0, le=1_000_000)
    note: Optional[str] = Field(default=None, max_length=120)
    idempotency_key: Optional[str] = Field(default=None, max_length=80)
    client_request_id: Optional[str] = Field(default=None, max_length=80)


class UndoTurnRequest(BaseModel):
    duel_id: Optional[str] = Field(default=None, max_length=64)


@router.get("/state")
async def arena_state(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _check_admin_secret(request=request, min_level="labeler")
    uid, _email, _display_name, level = _caller_identity(request)
    try:
        return await get_arena_state(db, user_id=uid, level=level)
    except (DurableWriteError, SettlementStateUnavailableError) as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error


@router.get("/next-duel")
async def arena_next_duel(
    request: Request,
    free_play: bool = False,
    client_request_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    _check_admin_secret(request=request, min_level="labeler")
    uid, _email, _display_name, level = _caller_identity(request)
    try:
        return await build_next_duel(
            db,
            user_id=uid,
            level=level,
            free_play=bool(free_play),
            client_request_id=client_request_id,
        )
    except DurableWriteError as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error


@router.post("/turn")
async def arena_submit_turn(
    body: TurnRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    _check_admin_secret(request=request, min_level="labeler")
    uid, _email, _display_name, level = _caller_identity(request)
    try:
        return await submit_duel_turn(
            db,
            user_id=uid,
            level=level,
            duel_id=body.duel_id,
            card_a_id=body.card_a_id,
            card_b_id=body.card_b_id,
            guess_a=body.guess_a,
            guess_b=body.guess_b,
            verdict=body.verdict,
            issue_tags=body.issue_tags,
            play_ms=body.play_ms,
            enable_llm_quip=body.enable_llm_quip,
        )
    except ValueError as validation_error:
        raise HTTPException(status_code=409, detail=str(validation_error)) from validation_error
    except (DurableWriteError, SettlementStateUnavailableError) as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error


@router.post("/undo")
async def arena_undo_last_turn(
    request: Request,
    body: Optional[UndoTurnRequest] = None,
    db: AsyncSession = Depends(get_db),
):
    _check_admin_secret(request=request, min_level="labeler")
    uid, _email, _display_name, _level = _caller_identity(request)
    restored = await undo_last_duel_turn(
        db,
        user_id=uid,
        duel_id=body.duel_id if body else None,
    )
    if restored is None:
        raise HTTPException(status_code=404, detail="No previous duel to go back to")
    return restored


@router.get("/results")
async def arena_pick_results(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """What Alex, friends and family, and everyone picked. Public cards only (#16556)."""
    _check_admin_secret(request=request)
    results = await pick_results.load_results(db)
    return {**results, "cards": await friends_round_service.cards_ready()}


@router.get("/owner/overview")
async def arena_owner_overview(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    require_owner_account(request)
    try:
        return await get_owner_overview(db)
    except (DurableWriteError, SettlementStateUnavailableError) as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error


@router.post("/owner/helper-rate")
async def arena_owner_helper_rate(
    body: HelperRateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    require_owner_account(request)
    try:
        return await update_helper_rate(
            db,
            helper_user_id=body.user_id,
            rate_cents=body.rate_cents,
        )
    except (DurableWriteError, SettlementStateUnavailableError) as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error


@router.post("/owner/mark-paid")
async def arena_owner_mark_paid(
    body: MarkPaidRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    owner_uid, _owner_email = require_owner_account(request)
    try:
        return await mark_helper_paid(
            db,
            helper_user_id=body.user_id,
            amount_cents=body.amount_cents,
            note=body.note,
            owner_user_id=owner_uid,
            idempotency_key=body.idempotency_key or body.client_request_id,
        )
    except ValueError as validation_error:
        raise HTTPException(status_code=422, detail=str(validation_error)) from validation_error
    except (DurableWriteError, SettlementStateUnavailableError) as write_error:
        raise HTTPException(status_code=503, detail=str(write_error)) from write_error
