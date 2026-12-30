"""Reopen all four synthetic inbox batches in memory, without recording impressions."""

from __future__ import annotations

from app.utils.derived_cu_review import BATCH_PREFIX
from scripts.derived_cu_parity import _check_detail, _reopen
from scripts.local_review_inbox import validate_batch

_SIZES = (30, 30, 30, 4)
_INVALID = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
    ArithmeticError,
    RecursionError,
)


def _check_import(raw: dict, shown: dict, *, hub: bool) -> None:
    # _check_detail covers the headline, title, date, category and ordered
    # labels. Check the rest against the input before trusting parsed items.
    rows = [
        {"percent": None, "display_value": None, **row}
        for row in raw.get("preview_rows", [])
    ]
    if (
        raw.get("source") != ("discover" if hub else "guess")
        or shown["source"] != raw["source"]
        or shown["layout"] != (raw.get("layout") or "rows")
        or shown["footer_note"] != raw.get("footer_note")
        or shown["preview_rows"] != rows
        or shown["outcomes"] != [row["label"] for row in rows]
        or shown["probability_text"] is not None
        or shown["issue_context"]
    ):
        raise ValueError("review_field_mismatch")
    # Only the Discover snapshots intentionally carry numeric display rows.
    if not hub and any(
        row["percent"] is not None or row["display_value"] is not None for row in rows
    ):
        raise ValueError("unexpected_review_value")


async def verify_reopen(bodies: list[dict]) -> list[int]:
    """Replay three practice waves and the flagship snapshots in one durable envelope."""
    if not isinstance(bodies, list) or len(bodies) != len(_SIZES):
        raise ValueError("review_count_mismatch")
    batches: dict[str, list[dict]] = {}
    used: set[str] = set()
    for body, size in zip(bodies, _SIZES, strict=True):
        if (
            not isinstance(body, dict)
            or body.get("research")
            or body.get("sealed_manifest") is not None
        ):
            raise ValueError("practice_only")
        try:
            items = await validate_batch(body)
        except _INVALID:
            raise ValueError("invalid_preview_batch") from None
        if len(items) != size:
            raise ValueError("review_count_mismatch")
        key = body["batch_id"]
        hub = size == 4
        batch_prefix = "label-drafts-hubs-" if hub else BATCH_PREFIX
        item_prefix = ("hub:",) if hub else ("practice:cu-duel:", "practice:cu-rodeo:")
        ids = {item["item_key"] for item in items}
        if not key.startswith(batch_prefix) or any(
            not i.startswith(item_prefix) for i in ids
        ):
            raise ValueError("practice_only")
        if key in batches or len(ids) != size or used & ids:
            raise ValueError("review_id_collision")
        for row, item in zip(body["drafts"], items, strict=True):
            _check_import(row["card"], item["card"], hub=hub)
        used.update(ids)
        batches[key] = items

    try:
        reopened = _reopen(batches)
        if reopened != batches:
            raise ValueError("review_batch_mismatch")
        for body in bodies:
            key = body["batch_id"]
            _check_detail(body, batches[key], reopened[key])
    except _INVALID:
        raise ValueError("review_reopen_mismatch") from None
    return [len(reopened[body["batch_id"]]) for body in bodies]
