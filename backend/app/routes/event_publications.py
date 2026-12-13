"""#4974 reader slice 1: ``GET /api/events/{event_id}/publications``.

Read-only. Serves the event's stored probability checkpoints, one vertex per
``probability_publications`` row, so a finished game's chart can draw what was
actually recorded and nothing between. The body's meaning is
:mod:`app.utils.publication_reader`'s docstring; this module only decides which
row to read and reads it.

* **The served row.** Resolved exactly as ``/history`` resolves it
  (``resolve_served_event``, #6975), and only that ``event_id`` is read.
* **Folded rows serve nothing.** If the served row has fold contributors (the
  helpers ``event_stream._fold_stream_ids`` uses), their checkpoints belong to
  another row and slice 1 joins nothing: ``vertices: []``, no read.
* **Three columns.** ``rev, recorded_at, blend_probability``, ordered by
  ``rev``, capped at ``READ_LIMIT``. Never ``observations``, ``coverage``,
  ``queued_frame``, ``source_clocks`` or ``txn_started_at``.

No write, no flag, no migration. With recording off the table is empty and every
event serves ``vertices: []``, which the web reads as "draw today's chart".

Boundary: ``4974-UX-READER-SLICE-1-BOUNDARY.md`` section A.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Event
from app.models.models import ProbabilityPublication
from app.routes.events import resolve_served_event
from app.services.database import get_db
from app.utils import event_publications_cache as _pub_cache
from app.utils.proven_duplicates import folded_series_event_ids
from app.utils.publication_reader import READ_LIMIT, publications_body
from app.utils.serve_fold_absorbed import serve_fold_absorbed_rows

router = APIRouter()

CACHE_CONTROL = "public, max-age=60"
RECENTLY_FINISHED_WINDOW = timedelta(minutes=30)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _finished_reference_time(event: Event, rows) -> datetime | None:
    """Return finished timestamp from last checkpoint when present, else completed_at (#14074)."""
    candidate: datetime | None = None
    if rows:
        last_row = rows[-1]
        raw_t = getattr(last_row, "recorded_at", None)
        if raw_t is None and isinstance(last_row, (tuple, list)) and len(last_row) >= 2:
            raw_t = last_row[1]
        if isinstance(raw_t, datetime):
            candidate = raw_t
    if candidate is None:
        raw_completed = getattr(event, "completed_at", None)
        if isinstance(raw_completed, datetime):
            candidate = raw_completed
    if candidate is None:
        return None
    return candidate if candidate.tzinfo is not None else candidate.replace(tzinfo=timezone.utc)


def _encode_body(payload: dict) -> bytes:
    if _orjson is not None:
        return _orjson.dumps(payload)
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def publications_statement(event_id: int):
    """The one read: three columns of one event's rows, by ``rev``, capped."""
    return (
        select(
            ProbabilityPublication.rev,
            ProbabilityPublication.recorded_at,
            ProbabilityPublication.blend_probability,
        )
        .where(ProbabilityPublication.event_id == event_id)
        .order_by(ProbabilityPublication.rev)
        .limit(READ_LIMIT)
    )


async def _build_publications_payload(
    db: AsyncSession, requested_event_id: int
) -> tuple[bytes, float, bool]:
    event = (
        await db.execute(
            select(Event).options(selectinload(Event.sport)).where(Event.id == requested_event_id)
        )
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")

    served = await resolve_served_event(db, event, requested_id=requested_event_id)
    event = served.event
    served_event_id = served.event_id

    absorbed = await serve_fold_absorbed_rows(db, event)
    fold_ids = await folded_series_event_ids(db, served_event_id, absorbed)
    folded = len(fold_ids) > 1

    rows = None
    if not folded:
        rows = (await db.execute(publications_statement(served_event_id))).all()

    payload = publications_body(served_event_id, rows, folded=folded)
    status = str(getattr(event, "status", None) or "").lower()
    is_finished = status in _pub_cache.FINISHED_STATUSES
    finished_at = _finished_reference_time(event, rows) if is_finished else None
    recently_finished = (
        is_finished
        and finished_at is not None
        and (_now_utc() - finished_at) < RECENTLY_FINISHED_WINDOW
    )
    use_long_cache = is_finished and not recently_finished
    ttl = _pub_cache.FINISHED_TTL if use_long_cache else _pub_cache.LIVE_TTL
    return _encode_body(payload), ttl, use_long_cache


@router.get("/{event_id}/publications")
async def get_event_publications(
    event_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    fresh: bool = False,
):
    """Stored probability checkpoints for the event page's finished-game chart."""
    _ = response

    async def _refresh() -> tuple[bytes, float, bool]:
        from app.services.database import async_session_maker

        async with async_session_maker() as refresh_db:
            return await _build_publications_payload(refresh_db, event_id)

    return await _pub_cache.serve_cached_or_build(
        event_id=event_id,
        fresh=fresh,
        cache_control=CACHE_CONTROL,
        build=lambda: _build_publications_payload(db, event_id),
        refresh_build=_refresh,
    )
