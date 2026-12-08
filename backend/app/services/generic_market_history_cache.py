"""Read a venue history bank without importing the worker that fills it."""

import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.services.durable_snapshot_reads import read_snapshots
from app.utils.generic_market_history import (
    CACHE_VERSION,
    cache_key,
    durable_identity,
    durable_trade_identity,
    payload_has_trade_tape,
)

logger = logging.getLogger(__name__)


async def read_durable_trade_histories(db, market_ids: list[int], *, now: datetime):
    """Load marked boards in one query, including any older retained tape."""
    identities = {
        mid: (durable_trade_identity(mid), durable_identity(mid))
        for mid in market_ids
    }
    reads = await read_snapshots(
        db,
        [identity for pair in identities.values() for identity in pair],
        expected_version=CACHE_VERSION,
        max_age_s=float("inf"),
        now=now,
    )
    banks: dict[int, dict] = {}
    unavailable: set[int] = set()
    for mid, (trade_identity, quote_identity) in identities.items():
        trade = reads.get(trade_identity)
        if trade is not None and not trade.missing:
            if trade.ok and trade.envelope is not None:
                banks[mid] = trade.envelope.payload
            else:
                unavailable.add(mid)
            continue
        legacy = reads.get(quote_identity)
        if legacy is not None and legacy.ok and legacy.envelope is not None:
            payload = legacy.envelope.payload
            if payload_has_trade_tape(payload):
                banks[mid] = payload
    return banks, unavailable


def read_history_bank(market_id: int, get_client: Callable[[], Any]) -> dict | None:
    try:
        raw = get_client().get(cache_key(market_id))
        payload = json.loads(raw) if raw else None
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        logger.warning(
            "generic market history: cache read failed for %s: %s",
            market_id,
            str(exc)[:160],
        )
        return None
