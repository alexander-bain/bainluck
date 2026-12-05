"""Read a venue history bank without importing the worker that fills it."""

import json
import logging
from collections.abc import Callable
from typing import Any

from app.utils.generic_market_history import cache_key

logger = logging.getLogger(__name__)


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
