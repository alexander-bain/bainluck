"""Deduplicate `futures_odds_snapshots` inserts by `(outcome_id, bookmaker, captured_at)`.

`futures_odds_snapshots` has no unique constraint on `(outcome_id, bookmaker, captured_at)`
(#14164), so calling `.on_conflict_do_nothing()` alone is a no-op and history
backfills (especially `open_sparse`) insert identical hourly rows repeatedly.
Callers keep their own `pg_insert(FuturesOddsSnapshot).values(...)` batch insert
and pass candidate dicts through `filter_new_snapshot_rows` first.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _snapshot_identity(row: dict[str, Any]) -> tuple[int, str, datetime]:
    return (
        int(row["outcome_id"]),
        str(row["bookmaker"]),
        _normalize_utc(row["captured_at"]),
    )


async def filter_new_snapshot_rows(
    session: AsyncSession,
    rows: Sequence[dict[str, Any]],
    *,
    outcome_chunk_size: int = 1000,
) -> list[dict[str, Any]]:
    """Return candidate rows excluding intra-batch and already-stored exact timestamp copies."""
    if not rows:
        return []

    from app.models.models import FuturesOddsSnapshot

    # 1. Collapse duplicates within the incoming batch first (preserve earliest row).
    unique_rows: list[dict[str, Any]] = []
    seen_in_batch: set[tuple[int, str, datetime]] = set()
    for row in rows:
        key = _snapshot_identity(row)
        if key in seen_in_batch:
            continue
        seen_in_batch.add(key)
        unique_rows.append(row)

    # 2. Query existing `(outcome_id, bookmaker, captured_at)` rows across the batch's window.
    outcome_ids = sorted({int(r["outcome_id"]) for r in unique_rows})
    bookmakers = sorted({str(r["bookmaker"]) for r in unique_rows})
    timestamps = [_normalize_utc(r["captured_at"]) for r in unique_rows]
    min_ts = min(timestamps)
    max_ts = max(timestamps)

    existing_keys: set[tuple[int, str, datetime]] = set()
    for i in range(0, len(outcome_ids), outcome_chunk_size):
        oid_chunk = outcome_ids[i : i + outcome_chunk_size]
        stmt = select(
            FuturesOddsSnapshot.outcome_id,
            FuturesOddsSnapshot.bookmaker,
            FuturesOddsSnapshot.captured_at,
        ).where(
            FuturesOddsSnapshot.outcome_id.in_(oid_chunk),
            FuturesOddsSnapshot.bookmaker.in_(bookmakers),
            FuturesOddsSnapshot.captured_at >= min_ts,
            FuturesOddsSnapshot.captured_at <= max_ts,
        )
        result = await session.execute(stmt)
        fetched = result.fetchall() if hasattr(result, "fetchall") else result.all()
        for oid, bm, captured_at in fetched:
            if captured_at is not None:
                existing_keys.add((int(oid), str(bm), _normalize_utc(captured_at)))

    return [row for row in unique_rows if _snapshot_identity(row) not in existing_keys]
