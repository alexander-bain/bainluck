"""Immutable durable storage & slot lookup for Oddly Fun public reminder editions (#15245 Child D).

Reuses the existing ``durable_state_snapshots`` table (via ``publish_cas_snapshot``
with ``expected_generation=None``) so each Pacific calendar day's finalized public
edition is written once and never overwritten or mutated by a subsequent read or
live price movement. Zero new DB tables or migrations.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope
from app.utils.oddly_fun_public_edition import (
    MIN_TARGET_SLOTS,
    PUBLIC_EDITION_IDENTITY_PREFIX,
    PUBLIC_EDITION_MAX_AGE_S,
    PUBLIC_EDITION_SCHEMA_VERSION,
    VALID_STORY_SLOTS,
    extract_public_edition_payload,
    normalize_story_route,
)

_ISO_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def normalize_edition_day(day_pt: date | str) -> str | None:
    """Return strict YYYY-MM-DD or None if invalid."""
    if isinstance(day_pt, datetime):
        return day_pt.date().isoformat()
    if isinstance(day_pt, date):
        return day_pt.isoformat()
    if isinstance(day_pt, str):
        raw = day_pt.strip()
        if _ISO_DAY_RE.match(raw):
            try:
                date.fromisoformat(raw)
            except ValueError:
                return None
            return raw
    return None


class PublicEditionUnavailableError(RuntimeError):
    """Raised when durable edition storage cannot be read (distinct from absent)."""


def public_edition_identity(day_pt: date | str) -> str:
    """Canonical ``durable_state_snapshots.identity`` for one send day's public edition."""
    day_str = normalize_edition_day(day_pt)
    if day_str is None:
        raise ValueError(f"Invalid Pacific edition day: {day_pt!r}")
    return f"{PUBLIC_EDITION_IDENTITY_PREFIX}{day_str}"


async def read_public_reminder_edition(
    db: AsyncSession,
    day_pt: date | str,
    *,
    now: datetime | None = None,
    raise_on_unavailable: bool = False,
) -> dict[str, Any] | None:
    """Read the saved public reminder edition for ``day_pt``, or ``None``."""
    day_str = normalize_edition_day(day_pt)
    if day_str is None:
        return None
    identity = f"{PUBLIC_EDITION_IDENTITY_PREFIX}{day_str}"
    read = await read_snapshot(
        db,
        identity,
        expected_version=PUBLIC_EDITION_SCHEMA_VERSION,
        max_age_s=PUBLIC_EDITION_MAX_AGE_S,
        now=now,
    )
    if read.unavailable and raise_on_unavailable:
        raise PublicEditionUnavailableError(read.error_class or "durable_read_unavailable")
    if not read.ok or read.envelope is None:
        return None
    payload = read.envelope.payload
    if not isinstance(payload, dict) or payload.get("day") != day_str:
        return None
    return payload


async def save_public_reminder_edition(
    db: AsyncSession,
    edition: Mapping[str, Any],
    *,
    now: datetime | None = None,
    source: str = "oddly_fun_public_edition",
) -> dict[str, Any]:
    """Atomically store a public edition once (`expected_generation=None`).

    If an edition for the same ``day_pt`` already exists, it is preserved
    untouched and returned under ``status='existing'`` so later price moves
    or a second call hours later cannot alter the dated answer.
    """
    day_str = normalize_edition_day(edition.get("day") or edition.get("day_pt") or "")
    if day_str is None:
        return {"status": "invalid_day", "edition": None}

    slots = edition.get("slots") or []
    if len(slots) < MIN_TARGET_SLOTS or edition.get("status") not in (None, "ready"):
        return {"status": "not_ready", "edition": None}

    payload = extract_public_edition_payload(edition)
    stamp = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)

    envelope = DurableEnvelope.build(
        identity=f"{PUBLIC_EDITION_IDENTITY_PREFIX}{day_str}",
        schema_version=PUBLIC_EDITION_SCHEMA_VERSION,
        payload=payload,
        generated_at=stamp,
        complete=True,
        source=source,
    )
    stage = await publish_cas_snapshot(db, envelope, expected_generation=None)
    if stage.get("status") == "ok":
        return {"status": "created", "edition": payload}
    if stage.get("status") == STATUS_CAS_MISS:
        existing = await read_public_reminder_edition(db, day_str, now=stamp)
        return {"status": "existing", "edition": existing}
    return {"status": stage.get("status") or "error", "edition": None, "detail": stage}


def resolve_public_reminder_slot(
    edition: Mapping[str, Any] | None,
    *,
    slot: str,
    path: str | None = None,
) -> dict[str, Any] | None:
    """Resolve one slot from a saved public edition, optionally matching its route."""
    if not isinstance(edition, Mapping) or slot not in VALID_STORY_SLOTS:
        return None
    slots = edition.get("slots")
    matched: Mapping[str, Any] | None = None
    if isinstance(slots, list):
        for entry in slots:
            if isinstance(entry, Mapping) and entry.get("slot") == slot:
                matched = entry
                break
    elif isinstance(slots, Mapping):
        candidate = slots.get(slot)
        if isinstance(candidate, Mapping) and candidate.get("slot") == slot:
            matched = candidate

    if matched is None:
        return None
    if path is not None:
        expected = normalize_story_route(path)
        actual = normalize_story_route(matched.get("route"))
        if not expected or not actual or expected != actual:
            return None
    if not str(matched.get("dated_answer") or "").strip():
        return None
    if not str(matched.get("observed_label") or "").strip():
        return None
    return dict(matched)
