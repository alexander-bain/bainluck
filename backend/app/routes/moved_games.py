"""``GET /api/events/{event_id}/moved``: where the old link to a merged game leads.

#15307. A reader's page asks this after ``/api/events/{event_id}`` answered 404.
200 with ``moved_to`` when a merge left a record of the surviving game, 404 when
nothing did. Read-only; ``app.utils.moved_games`` holds the rule.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.database import get_db
from app.utils.moved_games import moved_game_id

router = APIRouter()


@router.get("/{event_id}/moved")
async def get_moved_game(
    response: Response,
    # ``events.id`` is a 32-bit integer; a longer number is no game of ours.
    event_id: int = Path(ge=1, le=2**31 - 1),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    moved_to = await moved_game_id(db, event_id)
    if moved_to is None:
        raise HTTPException(status_code=404, detail="No newer address for this game")
    response.headers["Cache-Control"] = "public, max-age=300"
    return {"event_id": event_id, "moved_to": moved_to}
