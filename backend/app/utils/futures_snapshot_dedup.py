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

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


_EXISTING_SNAPSHOT_KEYS_SQL = text("""
    SELECT v.oid, v.bm, v.ts
    FROM unnest(
        CAST(:oids AS integer[]),
        CAST(:bms AS text[]),
        CAST(:ts AS timestamptz[])
    ) AS v(oid, bm, ts)
    WHERE EXISTS (
        SELECT 1
        FROM futures_odds_snapshots fos
        WHERE fos.outcome_id = v.oid
          AND fos.bookmaker = v.bm
          AND fos.captured_at = v.ts
    )
""")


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
    chunk_size: int = 5000,
) -> list[dict[str, Any]]:
    """Return candidate rows excluding intra-batch and already-stored exact timestamp copies.

    Probes `futures_odds_snapshots` strictly by exact `(outcome_id, bookmaker, captured_at)`
    candidate keys (`idx_fos_outcome_captured`), never scanning the batch's full `[min_ts, max_ts]`
    time window.
    """
    if not rows:
        return []

    # 1. Collapse duplicates within the incoming batch first (preserve earliest row).
    unique_rows: list[dict[str, Any]] = []
    unique_keys: list[tuple[int, str, datetime]] = []
    seen_in_batch: set[tuple[int, str, datetime]] = set()
    for row in rows:
        key = _snapshot_identity(row)
        if key in seen_in_batch:
            continue
        seen_in_batch.add(key)
        unique_rows.append(row)
        unique_keys.append(key)

    # 2. Probe only the exact `(outcome_id, bookmaker, captured_at)` candidate keys.
    existing_keys: set[tuple[int, str, datetime]] = set()
    step = max(1, int(chunk_size))
    for i in range(0, len(unique_keys), step):
        chunk = unique_keys[i : i + step]
        result = await session.execute(
            _EXISTING_SNAPSHOT_KEYS_SQL,
            {
                "oids": [k[0] for k in chunk],
                "bms": [k[1] for k in chunk],
                "ts": [k[2] for k in chunk],
            },
        )
        fetched = result.fetchall() if hasattr(result, "fetchall") else result.all()
        for oid, bm, captured_at in fetched:
            if captured_at is not None:
                existing_keys.add((int(oid), str(bm), _normalize_utc(captured_at)))

    return [
        row
        for row, key in zip(unique_rows, unique_keys)
        if key not in existing_keys
    ]
