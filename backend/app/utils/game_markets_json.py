"""Zero-app-import JSON wire encoding helpers for ``game_markets_cache``."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any


def _json_default(obj: Any) -> Any:
    """Serialize non-JSON primitives identically to FastAPI's ``jsonable_encoder``."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        if obj.is_finite():
            return int(obj) if obj.as_tuple().exponent >= 0 else float(obj)
        from fastapi.encoders import jsonable_encoder

        return jsonable_encoder(obj)
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    from fastapi.encoders import jsonable_encoder

    return jsonable_encoder(obj)


def encode_json_str(payload: dict[str, Any]) -> str:
    """Fast C-json serialization matching ``jsonable_encoder`` wire output byte-for-byte."""
    return json.dumps(
        payload,
        default=_json_default,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def encode_json_bytes(payload: dict[str, Any]) -> bytes:
    """UTF-8 encoded wire JSON bytes for direct ``Response`` delivery."""
    return encode_json_str(payload).encode("utf-8")
