"""Bounded reads of durable snapshots without task or route dependencies."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.durable_state import EnvelopeRead, decode_envelope

TIER_DURABLE = "durable"

# Bound fallback reads so a wedged database cannot hold the public page.
DURABLE_READ_TIMEOUT_MS = 2000

_SELECT_MANY_SQL = text(
    """
    SELECT identity, schema_version, generation, generated_at,
           payload, checksum, complete, source
    FROM durable_state_snapshots
    WHERE identity = ANY(CAST(:identities AS text[]))
    """
)


def decode_durable_row(
    row: Any,
    expected_version: str | None,
    max_age_s: float,
    now: datetime | None,
) -> EnvelopeRead:
    generated_at = row["generated_at"]
    if isinstance(generated_at, datetime) and generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)

    raw: dict[str, Any] = {
        "identity": row["identity"],
        "schema_version": row["schema_version"],
        "generation": int(row["generation"]),
        "generated_at": generated_at,
        "payload": row["payload"],
        "checksum": row["checksum"],
        "complete": bool(row["complete"]),
        "source": row["source"],
    }
    return decode_envelope(
        raw,
        tier=TIER_DURABLE,
        expected_version=expected_version,
        max_age_s=max_age_s,
        now=now,
    )


async def read_snapshots(
    db: AsyncSession,
    identities: list[str],
    *,
    expected_version: str,
    max_age_s: float,
    now: datetime,
) -> dict[str, EnvelopeRead]:
    """Read several banks in one statement, checking each envelope separately."""
    if not identities:
        return {}
    await db.execute(text(f"SET LOCAL statement_timeout = {DURABLE_READ_TIMEOUT_MS}"))
    result = await db.execute(_SELECT_MANY_SQL, {"identities": identities})
    return {
        row["identity"]: decode_durable_row(row, expected_version, max_age_s, now)
        for row in result.mappings()
    }
