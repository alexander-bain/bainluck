"""The first question for people who came from one ad (#15273). Reads only; counts nothing."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import get_db
from app.utils.guess_ad_openers import ad_opener_card

router = APIRouter(prefix="/api/guess/openers", tags=["Guess Ad Openers"])


@router.get("/{name}")
async def get_ad_opener(
    name: str = Path(..., pattern=r"^[a-z0-9_]{1,24}$"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return one ad's card at live prices. 404 means that the game starts on its own card 1."""
    card = await ad_opener_card(db, name, datetime.now(timezone.utc))
    if card is None:
        raise HTTPException(status_code=404, detail="This question isn't open now.")
    return {"name": name, "card": card}
