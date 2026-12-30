"""What tomorrow's Daily opens on (#15273). Reads only; counts nothing."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import get_db
from app.utils.guess_tomorrow import tomorrows_first_card

router = APIRouter(prefix="/api/guess/tomorrow", tags=["Guess Tomorrow"])


@router.get("")
async def get_tomorrows_first_card(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Return the day and its first card in one line. 404 while that isn't settled."""
    day, short = await tomorrows_first_card(db, datetime.now(timezone.utc))
    if short is None:
        raise HTTPException(status_code=404, detail="Tomorrow's first card isn't settled.")
    return {"day": day.isoformat(), "short": short}
