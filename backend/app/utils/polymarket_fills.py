"""One market's real trades from the venue, for the tools a person runs by hand (#15227).

The venue retired the first version of its trade list: that address answers 410 for every
market. A tool that reads an error as an empty list reports "no trades" about a market it never
asked about. So there are two answers here and no third: the trades, or
:class:`FillsUnavailable` with the reason.

The request itself lives in one place, ``app.services.polymarket_api.fetch_market_trades``.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from typing import Any, NamedTuple

import httpx


class FillsUnavailable(RuntimeError):
    """The venue was not asked, refused, or sent rows nobody can read. Never "no trades"."""


class Fill(NamedTuple):
    at: float  # seconds since 1970
    size: float


class FillPage(NamedTuple):
    fills: list[Fill]
    #: The venue sent a full page, so there can be more than these.
    full: bool


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def readable(rows: list, condition_id: str) -> list[Fill]:
    """The rows that are trades of this market. Rows of which none is one raise."""
    fills = []
    for row in rows:
        if isinstance(row, Mapping) and row.get("condition_id") == condition_id:
            at, size = _positive(row.get("timestamp")), _positive(row.get("size"))
            if at and size:
                fills.append(Fill(at, size))
    if rows and not fills:
        raise FillsUnavailable(f"{len(rows)} rows came and none is a readable trade of this market")
    return fills


async def read_fills(client: httpx.AsyncClient, condition_id: str) -> FillPage:
    from app.services.polymarket_api import TRADES_PAGE, fetch_market_trades

    try:
        rows = await fetch_market_trades(client, condition_id)
    except httpx.HTTPStatusError as exc:
        raise FillsUnavailable(f"the venue answered {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise FillsUnavailable(f"{type(exc).__name__}: {exc}") from exc
    return FillPage(readable(rows, condition_id), len(rows) >= TRADES_PAGE)


def read_fills_now(condition_id: str) -> FillPage:
    """:func:`read_fills` for a script without a loop of its own."""

    async def read() -> FillPage:
        async with httpx.AsyncClient() as client:
            return await read_fills(client, condition_id)

    return asyncio.run(read())
