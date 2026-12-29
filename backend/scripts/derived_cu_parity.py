"""In-memory /grade/label snapshot replay for the two practice sets (#16813)."""

from __future__ import annotations

import json
from dataclasses import asdict

from app.services import private_card_drafts as drafts
from app.utils import unified_labeling as labels
from app.utils.derived_cu_review import BATCH_PREFIX
from app.utils.durable_state import DurableEnvelope, decode_envelope
from scripts.local_review_inbox import validate_batch


def _reopen(batches: dict[str, list[dict]]) -> dict:
    """Round-trip the private import payload without a database or owner session."""
    envelope = DurableEnvelope.build(
        identity="label-drafts:practice",
        schema_version=drafts.VERSION,
        source="labeling",
        payload=batches,
    )
    raw = {**asdict(envelope), "generated_at": envelope.generated_at.isoformat()}
    read = decode_envelope(
        json.loads(json.dumps(raw, allow_nan=False)),
        tier="durable",
        expected_version=drafts.VERSION,
        now=envelope.generated_at,
    )
    if not read.ok or not read.envelope or read.envelope.identity != envelope.identity:
        raise ValueError("invalid_review_snapshot")
    return read.envelope.payload


def _check_detail(batch: dict, expected: list[dict], stored: list[dict]) -> None:
    key = batch["batch_id"]
    payload = labels.build_batch_payload(key, spec_override=drafts._spec(key, stored))
    if (
        payload["batch_id"] != key
        or payload["already_completed"] != 0
        or payload["total_items"] != len(expected)
        or len(payload["items"]) != len(expected)
    ):
        raise ValueError("review_count_mismatch")
    for position, (row, original, item) in enumerate(
        zip(batch["drafts"], expected, payload["items"], strict=True), 1
    ):
        # Compare against the raw fixture too. Normalization at import could
        # otherwise change both sides of a comparison of prepared cards.
        source, shown = row["card"], item["card"]
        sub = source.get("sub_text")
        if (
            item["position"] != position
            or item["item_key"] != row["draft_id"]
            or shown != original["card"]
            or shown["headline"] != (source["prompt_text"] if sub else None)
            or shown["title"] != (sub or source["prompt_text"])
            or shown["date_line"] != source.get("date_line", "")
            or shown["category"] != source.get("category", "")
            or [r["label"] for r in shown["preview_rows"]]
            != [r["label"] for r in source.get("preview_rows", [])]
        ):
            raise ValueError("review_mismatch")


async def verify_reopen(batch: dict, previous: dict) -> dict[str, int]:
    """Replay both batches through the real parser and client-safe detail reader."""
    batches = {}
    used = set()
    for body in (previous, batch):
        if body.get("research") or body.get("sealed_manifest") is not None:
            raise ValueError("practice_only")
        items = await validate_batch(body)
        key = body["batch_id"]
        ids = {item["item_key"] for item in items}
        if not key.startswith(BATCH_PREFIX) or any(
            not k.startswith("practice:") for k in ids
        ):
            raise ValueError("practice_only")
        if key in batches or used & ids:
            raise ValueError("review_id_collision")
        used.update(ids)
        batches[key] = items

    reopened = _reopen(batches)
    if reopened != batches:
        raise ValueError("review_batch_mismatch")
    for body in (previous, batch):
        key = body["batch_id"]
        _check_detail(body, batches[key], reopened[key])
    return {
        "reopened": len(reopened[batch["batch_id"]]),
        "previous_reopened": len(reopened[previous["batch_id"]]),
    }
