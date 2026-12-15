"""Validate owner-entered settings without echoing private values.

Shared plans activate prospectively. Earlier per-account drafts cannot set
a rate or change a credit. Revisions only detect stale edits.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, Request

from app.utils.durable_state import checksum_payload
from app.utils.label_ledger import KINDS

_FIELDS = {
    "rate",
    "daily_cap",
    "minimum_multiplier",
    "maximum_multiplier",
    "catch_bonus",
}
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
_REVISION = re.compile(r"[0-9a-f]{64}")
PRIVATE_HEADERS = {"Cache-Control": "private, no-store"}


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
        raise HTTPException(
            503, "Draft settings are unavailable.", headers=PRIVATE_HEADERS
        )
    return {
        "revision": checksum_payload(["label-terms", uid, label, version, values]),
        "values": values.copy() if values is not None else None,
    }


def _unique(keys: list[tuple[str, object]]) -> dict:
    data = dict(keys)
    if len(data) != len(keys):
        raise ValueError
    return data


async def read_draft(request: Request, *, shared: bool = False) -> tuple[str, dict]:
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
        validate = valid_plan if shared else _valid
        if not validate(data["values"]):
            raise ValueError
        return revision, data["values"]
    except (ValueError, RecursionError):
        raise HTTPException(
            422,
            "Check the settings." if shared else "Check the draft settings.",
            headers=PRIVATE_HEADERS,
        ) from None


def valid_plan(values: object) -> bool:
    """Validate a complete owner-entered schedule. No implicit rates or dates."""
    if not isinstance(values, dict) or values.keys() != {
        "rates",
        "catch_bonus",
        "daily_cap",
        "minimum_checks",
        "recent_checks",
        "zero_percent",
        "full_percent",
        "start_day",
    }:
        return False
    rates = values["rates"]
    if not isinstance(rates, dict) or rates.keys() != KINDS.keys():
        return False
    amounts = [
        *rates.values(),
        values["catch_bonus"],
        values["zero_percent"],
        values["full_percent"],
    ]
    if values["daily_cap"] is not None:
        amounts.append(values["daily_cap"])
    if not all(
        isinstance(x, str)
        and len(x) <= 32
        and _DECIMAL.fullmatch(x)
        and len(x.partition(".")[0]) <= 9
        for x in amounts
    ):
        return False
    if not Decimal(values["zero_percent"]) < Decimal(values["full_percent"]) <= 100:
        return False
    for key in ("minimum_checks", "recent_checks"):
        value = values[key]
        if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,8}", value):
            return False
    try:
        return (
            date.fromisoformat(values["start_day"]).isoformat() == values["start_day"]
        )
    except (TypeError, ValueError):
        return False


def plan_editor(version: int | None, values: dict | None) -> dict:
    return {
        "revision": checksum_payload(["shared-label-terms", version, values]),
        "kinds": [dict(key=key, label=label) for key, label in KINDS.items()],
        "values": values,
    }
