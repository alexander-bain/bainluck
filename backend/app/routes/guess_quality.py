"""Owner-only /guess daily quality dashboard API routes (#14495)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes.admin_utils import (
    _admin_user_emails,
    _admin_user_ids,
    _check_admin_secret,
    admin_account_identity,
)
from app.services.database import get_db
from app.utils.guess_daily import today_pt
from app.utils.guess_quality import build_guess_quality_table, build_rodeo_bank_quality_summary

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/guess/admin", tags=["guess"])


def _is_missing_table_error(exc: Exception) -> bool:
    orig = getattr(exc, "orig", exc)
    pgcode = str(getattr(orig, "pgcode", "") or getattr(exc, "pgcode", "") or "")
    if pgcode == "42P01":
        return True
    msg = f"{orig} {exc}".lower()
    return (
        "no such table" in msg
        or "does not exist" in msg
        or "undefinedtable" in msg
        or "undefined table" in msg
    )

_CARD_RATINGS_SQL = text(
    """
    SELECT
        day_pt,
        card_id,
        card_up,
        card_down,
        roast_no,
        roast_okay,
        roast_good,
        roast_funny,
        roast_too_good,
        down_unknown_subject,
        down_too_hard,
        down_too_obvious,
        down_confusing,
        down_not_interesting
    FROM guess_card_ratings
    WHERE day_pt >= :start_day AND day_pt <= :end_day
    """
)

_OWNER_RATINGS_SQL = text(
    """
    SELECT r.day_pt, r.user_id, u.email, u.access_level
    FROM guess_card_user_ratings r
    LEFT JOIN users u ON u.id = r.user_id
    WHERE r.day_pt >= :start_day AND r.day_pt <= :end_day
    """
)

_RODEO_CARDS_SQL = text(
    """
    SELECT id, topic, tags, active
    FROM guess_rodeo_cards
    """
)

_RODEO_CARD_RATINGS_SQL = text(
    """
    SELECT
        day_pt,
        card_id,
        card_up,
        card_down,
        down_unknown_subject,
        down_too_hard,
        down_too_obvious,
        down_confusing,
        down_not_interesting
    FROM guess_card_ratings
    WHERE card_id LIKE 'srv-%'
    """
)


def _coerce_date(val: Any) -> Optional[date]:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        try:
            return date.fromisoformat(val[:10])
        except ValueError:
            return None
    return None


@router.get(
    "/quality",
    dependencies=[Depends(admin_account_identity)],
)
async def get_guess_admin_quality(
    request: Request,
    days: int = Query(default=14, ge=1, le=90),
    end_day: Optional[date] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Return owner-only per-day Layer 1 + Layer 3 quality rows (#14495, zero PII)."""
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request, allow_readonly=True)

    target_end = end_day or today_pt()
    start_day = target_end - timedelta(days=days - 1)
    query_end = target_end + timedelta(days=1)

    editions = (
        await db.scalars(
            select(GuessDailyEdition).where(
                GuessDailyEdition.day_pt >= start_day,
                GuessDailyEdition.day_pt <= query_end,
            )
        )
    ).all()

    entries = (
        await db.scalars(
            select(GuessGroupEntry).where(
                GuessGroupEntry.day_pt >= start_day,
                GuessGroupEntry.day_pt <= query_end,
                GuessGroupEntry.hidden_at.is_(None),
            )
        )
    ).all()

    card_ratings: list[dict[str, Any]] = []
    ratings_available = True
    ratings_error: Optional[str] = None
    try:
        res = await db.execute(
            _CARD_RATINGS_SQL,
            {"start_day": start_day, "end_day": target_end},
        )
        for m in res.mappings():
            r_day = _coerce_date(m.get("day_pt"))
            if r_day is None:
                continue
            card_ratings.append(
                {
                    "day_pt": r_day,
                    "card_id": m.get("card_id"),
                    "card_up": m.get("card_up"),
                    "card_down": m.get("card_down"),
                    "roast_no": m.get("roast_no"),
                    "roast_okay": m.get("roast_okay"),
                    "roast_good": m.get("roast_good"),
                    "roast_funny": m.get("roast_funny"),
                    "roast_too_good": m.get("roast_too_good"),
                    "down_unknown_subject": m.get("down_unknown_subject"),
                    "down_too_hard": m.get("down_too_hard"),
                    "down_too_obvious": m.get("down_too_obvious"),
                    "down_confusing": m.get("down_confusing"),
                    "down_not_interesting": m.get("down_not_interesting"),
                }
            )
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        card_ratings = []
        ratings_available = False
        if _is_missing_table_error(exc):
            ratings_error = "table_missing"
            logger.warning("guess_quality_ratings_unavailable reason=table_missing: %s", exc)
        else:
            ratings_error = "query_failed"
            logger.exception("guess_quality_ratings_unavailable reason=query_failed")

    owner_ratings_by_day: dict[date, int] = {}
    owner_ratings_available = True
    owner_ratings_error: Optional[str] = None
    try:
        res = await db.execute(
            _OWNER_RATINGS_SQL,
            {"start_day": start_day, "end_day": target_end},
        )
        owner_ids = _admin_user_ids()
        owner_emails = _admin_user_emails()
        for m in res.mappings():
            r_day = _coerce_date(m.get("day_pt"))
            if r_day is None:
                continue
            uid = m.get("user_id")
            email = str(m.get("email") or "").strip().lower()
            lvl = str(m.get("access_level") or "").strip().lower()
            is_owner = (
                (int(uid) in owner_ids if uid is not None else False)
                or (bool(email) and email in owner_emails)
                or lvl == "owner"
            )
            if is_owner:
                owner_ratings_by_day[r_day] = owner_ratings_by_day.get(r_day, 0) + 1
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        owner_ratings_by_day = {}
        owner_ratings_available = False
        if _is_missing_table_error(exc):
            owner_ratings_error = "table_missing"
            logger.warning("guess_quality_owner_ratings_unavailable reason=table_missing: %s", exc)
        else:
            owner_ratings_error = "query_failed"
            logger.exception("guess_quality_owner_ratings_unavailable reason=query_failed")

    table = build_guess_quality_table(
        editions,
        entries,
        end_day=target_end,
        days=days,
        card_ratings=card_ratings,
        owner_ratings_by_day=owner_ratings_by_day,
    )

    rodeo_cards: list[dict[str, Any]] = []
    rodeo_card_ratings: list[dict[str, Any]] = []
    rodeo_available = True
    rodeo_error: Optional[str] = None
    try:
        c_res = await db.execute(_RODEO_CARDS_SQL)
        for m in c_res.mappings():
            rodeo_cards.append(
                {
                    "id": m.get("id"),
                    "topic": m.get("topic"),
                    "tags": m.get("tags"),
                    "active": m.get("active"),
                }
            )
        r_res = await db.execute(_RODEO_CARD_RATINGS_SQL)
        for m in r_res.mappings():
            rodeo_card_ratings.append(
                {
                    "day_pt": _coerce_date(m.get("day_pt")),
                    "card_id": m.get("card_id"),
                    "card_up": m.get("card_up"),
                    "card_down": m.get("card_down"),
                    "down_unknown_subject": m.get("down_unknown_subject"),
                    "down_too_hard": m.get("down_too_hard"),
                    "down_too_obvious": m.get("down_too_obvious"),
                    "down_confusing": m.get("down_confusing"),
                    "down_not_interesting": m.get("down_not_interesting"),
                }
            )
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        rodeo_cards = []
        rodeo_card_ratings = []
        rodeo_available = False
        if _is_missing_table_error(exc):
            rodeo_error = "table_missing"
            logger.warning("guess_quality_rodeo_unavailable reason=table_missing: %s", exc)
        else:
            rodeo_error = "query_failed"
            logger.exception("guess_quality_rodeo_unavailable reason=query_failed")

    rodeo_bank = build_rodeo_bank_quality_summary(rodeo_cards, rodeo_card_ratings)

    return {
        "authorized": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ratings_available": ratings_available,
        "ratings_error": ratings_error,
        "owner_ratings_available": owner_ratings_available,
        "owner_ratings_error": owner_ratings_error,
        "rodeo_available": rodeo_available,
        "rodeo_error": rodeo_error,
        "rodeo_bank": rodeo_bank,
        **table,
    }


@router.get("/why-not-card", dependencies=[Depends(admin_account_identity)])
async def get_guess_why_not_card(
    request: Request,
    market_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only step-by-step Daily & Rodeo eligibility check for one market (Call 389, #15676)."""
    from app.utils.guess_why_not_card import diagnose_market_why_not_card

    _check_admin_secret(None, request=request, allow_readonly=True)
    return await diagnose_market_why_not_card(db, int(market_id))
