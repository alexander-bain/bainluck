"""#14528 Part 1: stop Kalshi write-side chart jumps between two levels.

Two write-side mechanisms produced >20 pp instant-to-instant jumps on
Discover futures:

1. Napa Rain (``65521875``) / Vogue (``56775621``): ``_kalshi_yes_probability``
   ranked any two-sided book with ``spread < 0.50`` ahead of an unrefuted
   ``last_price``. When a market maker's standing bid hovered near
   ``ask - 0.50`` (Napa ``0.15..0.20 / 0.65`` with ``last_price = 0.62``),
   every 1-cent bid tick crossed ``0.50`` and flipped the stored quote 20.5 pp
   between ``0.425`` and ``0.62`` seconds apart. Genuinely tight books
   (``spread < 0.10``) still beat ``last_price``; moderate/wide books with an
   unrefuted real trade hold ``last_price`` steady.
2. Grammy (``62368119``, ``KXGRAMMY-BCCA69``): ``poll_kalshi_markets`` graded
   ``finalized`` losing legs to ``is_winner=False, current_probability=0.0``
   but still inserted a ``FuturesOddsSnapshot(probability=prob)`` carrying the
   stale ``last_price`` (``0.24``, ``0.05``, ...) every 2 hours, transiently
   inflating the field normalization divisor by 1/3x (``0.8382 -> 0.6287``)
   until eligible-only writers refreshed the active legs.
"""

from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.tasks.kalshi import (
    _KALSHI_MIDPOINT_PREFERRED_SPREAD_MAX,
    _KALSHI_TIGHT_SPREAD_MAX,
    _kalshi_yes_probability,
)


def test_napa_spread_oscillation_holds_last_price_steady():
    """KXRAINNAPAM-01NOV26-31MAR27-T20: bid hovering across ask-0.50 holds 0.62."""
    # Production sequence recorded on 65521875 "Above 20 inches":
    # yes_ask=0.65, last_price=0.62, yes_bid moving 0.10 -> 0.15 -> 0.18 -> 0.20 -> 0.33.
    bids = [0.10, 0.15, 0.18, 0.20, 0.33, 0.15, 0.22]
    probs = [_kalshi_yes_probability(bid, 0.65, 0.62) for bid in bids]
    assert all(p == pytest.approx(0.62) for p in probs), probs


def test_vogue_wide_to_moderate_spread_with_unrefuted_trade_holds_steady():
    """KXVOGUECOVER-27: unrefuted trade (bid <= last_price <= ask) stays flat across 0.50."""
    # ask=0.55, last_price=0.12 (unrefuted when bid <= 0.12); bid moving across 0.05
    # changes spread across 0.50 (0.51 vs 0.45) without flipping to midpoint 0.325:
    assert _kalshi_yes_probability(0.04, 0.55, 0.12) == pytest.approx(0.12)
    assert _kalshi_yes_probability(0.10, 0.55, 0.12) == pytest.approx(0.12)


def test_tight_book_still_prefers_midpoint_and_moderate_book_without_trade_falls_back():
    assert _KALSHI_MIDPOINT_PREFERRED_SPREAD_MAX == 0.10
    assert _KALSHI_TIGHT_SPREAD_MAX == 0.50
    # Genuinely tight (< 0.10): midpoint wins even over last_price.
    assert _kalshi_yes_probability(0.48, 0.54, 0.52) == pytest.approx(0.51)
    # Moderate spread (0.10 <= spread < 0.50) with NO trade or refuted trade -> midpoint.
    assert _kalshi_yes_probability(0.20, 0.60, None) == pytest.approx(0.40)
    assert _kalshi_yes_probability(0.20, 0.50, 0.62) == pytest.approx(0.35)


class _PollResult:
    rowcount = 1
    _id_seq = 100

    def scalar_one(self):
        self._id_seq += 1
        return self._id_seq

    def scalar_one_or_none(self):
        return None

    def scalar(self):
        return None

    def mappings(self):
        return self

    def scalars(self):
        return self

    def all(self):
        return []

    def fetchall(self):
        return []

    def keys(self):
        return []

    def __iter__(self):
        return iter([])


class _PollSavepoint:
    is_active = True

    async def commit(self):
        self.is_active = False

    async def rollback(self):
        self.is_active = False

    def expunge_all(self):
        pass


class _PollSession:
    def __init__(self, sink):
        self.sink = sink

    async def execute(self, stmt, *a, **kw):
        self.sink.append(stmt)
        return _PollResult()

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def begin_nested(self):
        return _PollSavepoint()

    async def flush(self):
        pass

    async def close(self):
        pass

    def add(self, *a, **kw):
        pass


@pytest.mark.asyncio
async def test_poll_kalshi_markets_skips_snapshot_insert_for_settled_legs():
    """KXGRAMMY-BCCA69: finalized losing leg must NOT insert a FuturesOddsSnapshot."""
    from app.services.kalshi_api import KalshiEvent, KalshiMarket
    from app.tasks import kalshi as kalshi_task
    from app.tasks import redis_state

    now = datetime.now(timezone.utc)
    future_close = (now + timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past_close = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    event = KalshiEvent(
        event_ticker="KXGRAMMY-TEST-14528",
        series_ticker="KXGRAMMY",
        title="Grammy Winner: Test Category",
        category="Entertainment",
        mutually_exclusive=True,
        markets=[
            KalshiMarket(
                ticker="KXGRAMMY-TEST-14528-ACTIVE",
                event_ticker="KXGRAMMY-TEST-14528",
                title="Grammy Winner: Test Category",
                yes_sub_title="Dandelion",
                status="active",
                result="",
                yes_bid=0.85,
                yes_ask=0.86,
                last_price=0.85,
                close_time=future_close,
                expiration_time=future_close,
            ),
            KalshiMarket(
                ticker="KXGRAMMY-TEST-14528-GRADED",
                event_ticker="KXGRAMMY-TEST-14528",
                title="Grammy Winner: Test Category",
                yes_sub_title="The Great Divide",
                status="finalized",
                result="no",
                yes_bid=0.0,
                yes_ask=1.0,
                last_price=0.24,
                close_time=past_close,
                expiration_time=past_close,
            ),
        ],
    )

    sink: list = []

    @asynccontextmanager
    async def _session_cm(**_budget):
        yield _PollSession(sink)

    service = MagicMock()
    service.get_all_events = AsyncMock(return_value=[event])
    service.close = AsyncMock()

    with ExitStack() as es:
        es.enter_context(patch.object(redis_state, "get_redis_client", lambda: MagicMock()))
        es.enter_context(patch.object(kalshi_task, "get_task_session", _session_cm))
        es.enter_context(
            patch("app.services.kalshi_api.KalshiAPIService", return_value=service)
        )
        es.enter_context(patch.dict(os.environ, {"KALSHI_API_KEY": "test-key"}))
        stats = await kalshi_task._poll_kalshi_markets()

    assert stats["outcomes_updated"] == 2
    assert stats["snapshots_created"] == 1

    outcome_rows = []
    snapshot_rows = []
    for stmt in sink:
        table_name = getattr(getattr(stmt, "table", None), "name", None)
        if table_name == "futures_outcomes" and hasattr(stmt, "compile"):
            params = stmt.compile().params
            outcome_rows.append(params)
        elif table_name == "futures_odds_snapshots" and hasattr(stmt, "compile"):
            snapshot_rows.append(stmt.compile().params)

    assert len(snapshot_rows) == 1
    assert snapshot_rows[0]["probability"] == pytest.approx(0.855)
    graded_outcomes = [
        p
        for p in outcome_rows
        if any(
            k.startswith("external_id") and v == "KXGRAMMY-TEST-14528-GRADED"
            for k, v in p.items()
        )
    ]
    assert len(graded_outcomes) == 1
    assert graded_outcomes[0]["is_winner"] is False
    assert graded_outcomes[0]["current_probability"] == pytest.approx(0.0)
