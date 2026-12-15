"""Owner-only draft settings in the helper's existing private inbox snapshot.

The route verifies the owner and disables caching. A revision selects a current
helper from that owner's list. It never authorizes access by itself. Drafts do
not set active terms, calculate credit or modify any prior work.
"""

from __future__ import annotations

import hmac
import json
import re
from decimal import Decimal

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import cu_label_inbox as inbox
from app.utils.durable_state import checksum_payload

_FIELDS = {
    "rate",
    "daily_cap",
    "minimum_multiplier",
    "maximum_multiplier",
    "catch_bonus",
}
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
_REVISION = re.compile(r"[0-9a-f]{64}")
_PRIVATE = {"Cache-Control": "private, no-store"}


def _valid(values: object) -> bool:
    if not isinstance(values, dict) or values.keys() != _FIELDS:
        return False
    if not all(isinstance(s, str) and _DECIMAL.fullmatch(s) for s in values.values()):
        return False
    return Decimal(values["minimum_multiplier"]) <= Decimal(
        values["maximum_multiplier"]
    )


def editor(uid: int, label: str, book: dict, version: int | None) -> dict:
    """Return a detached copy for this owner's editor only."""
    values = book.get("terms_draft")
    if values is not None and not _valid(values):
        raise HTTPException(503, "Draft settings are unavailable.", headers=_PRIVATE)
    return {
        "revision": checksum_payload(["label-terms", uid, label, version, values]),
        "values": values.copy() if values is not None else None,
    }


def _unique(keys: list[tuple[str, object]]) -> dict:
    data = dict(keys)
    if len(data) != len(keys):
        raise ValueError
    return data


async def _read(request: Request) -> tuple[str, dict[str, str]]:
    # A body model would echo rejected inputs in FastAPI's validation response.
    mime = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    try:
        if request.url.query or mime != "application/json":
            raise ValueError
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise ValueError
            raw.extend(chunk)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(data, dict) or data.keys() != {"revision", "values"}:
            raise ValueError
        revision = data["revision"]
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
            raise ValueError
        if not _valid(data["values"]):
            raise ValueError
        return revision, data["values"]
    except (ValueError, RecursionError):
        raise HTTPException(
            422, "Check the draft settings.", headers=_PRIVATE
        ) from None


async def save_terms(db: AsyncSession, request: Request, owner: int) -> dict:
    """Save an exact draft after the route authenticates the owner's account."""
    revision, values = await _read(request)
    stale = HTTPException(
        409, "Settings changed. Refresh and try again.", headers=_PRIVATE
    )
    async for uid, label in inbox.helper_accounts(db):
        if uid == owner:
            continue
        book, version = await inbox.load(db, uid)
        if not hmac.compare_digest(
            editor(uid, label, book, version)["revision"], revision
        ):
            continue
        try:
            await inbox.save(
                db,
                uid,
                {**book, "terms_draft": values},
                version,
                inbox.utc_now(),
                helper_only=True,
            )
            await db.commit()
        except Exception as exc:
            # Database errors can carry the snapshot as a bound parameter.
            try:
                await db.rollback()
            except Exception:
                raise HTTPException(
                    503, "Could not save draft settings.", headers=_PRIVATE
                ) from None
            if isinstance(exc, HTTPException) and exc.status_code == 409:
                raise stale from None
            raise HTTPException(
                503, "Could not save draft settings.", headers=_PRIVATE
            ) from None
        return {"status": "ok"}
    raise stale
