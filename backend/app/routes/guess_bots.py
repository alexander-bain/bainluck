"""The AI bots' games on a day's cards, for the comparison after card 15 (#15273).

Read only: the bots play at night (``app/tasks/guess_bots.py``) and no request here ever asks one.
They are in no board, rank or player count.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition
from app.routes import guess_funnel
from app.services import get_db_rw
from app.services.durable_snapshots import read_snapshot
from app.utils.guess_bots import (
    BOTS,
    SCHEMA_VERSION,
    games_for,
    pack_cards,
    snapshot_identity,
)

router = APIRouter(prefix="/api/guess/bots", tags=["Guess Bots"])

REPLY_TTL_S = 300


@router.get("")
async def get_bots(
    response: Response,
    day: date = Query(),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Each bot that played that day: its fifteen answers and a line on each. Often fewer than three."""
    if day > guess_funnel._today_pt():
        raise HTTPException(status_code=404, detail="No cards for that day yet.")
    pack = await db.scalar(select(GuessDailyEdition.pack_json).where(GuessDailyEdition.day_pt == day))
    cards = pack_cards(pack)
    games: dict[str, dict[str, list[Any]]] = {}
    if cards is not None:
        read = await read_snapshot(
            db, snapshot_identity(day.isoformat()), expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
        if read.ok and read.envelope is not None:
            games = games_for(read.envelope.payload, cards)
        elif not read.missing:
            # A failed read is not a day without bots, and must not be kept as one for minutes.
            raise HTTPException(status_code=503, detail="The bots' games can't be read right now.")
    response.headers["Cache-Control"] = f"public, max-age={REPLY_TTL_S}"
    return {
        "day": day.isoformat(),
        "bots": [{"key": bot.key, "name": bot.name, **games[bot.key]} for bot in BOTS if bot.key in games],
    }
