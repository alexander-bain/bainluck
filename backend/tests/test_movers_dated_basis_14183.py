"""Tests for #14183 row 1 jump: /api/futures/movers never serves an unsupported 24h move."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes.futures import _movers_payload, get_futures_movers, movers_cache_key
from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY


def _make_outcome(
    *,
    oid: int,
    mid: int,
    name: str,
    market_name: str,
    source: str,
    current_prob: float | None,
    stored_change: float | None,
    basis: float | None,
    age_hours: float = 18.0,
):
    metadata: dict = {}
    if basis is not None:
        stamp = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
        metadata = {DATED_BASIS_METADATA_KEY: {str(oid): [basis, stamp]}}
    market = SimpleNamespace(
        id=mid,
        source=source,
        name=market_name,
        market_metadata=metadata,
    )
    return SimpleNamespace(
        id=oid,
        market_id=mid,
        external_id=f"EXT-{oid}",
        name=name,
        market=market,
        current_probability=current_prob,
        probability_change_24h=Decimal(str(stored_change)) if stored_change is not None else None,
        current_american_odds=200,
        rank=1,
        rank_change_24h=0,
    )


def test_production_repro_malik_nabers_and_trevor_lawrence_omitted_without_fresh_basis():
    """#14183 row 1: Kalshi markets whose own detail shows no 24h move must be omitted."""
    malik = _make_outcome(
        oid=9001,
        mid=29206916,
        name="Malik Nabers",
        market_name="Pro Football: 6+ Receiving Touchdowns Season",
        source="kalshi",
        current_prob=0.30,
        stored_change=-0.54,
        basis=None,
    )
    trevor = _make_outcome(
        oid=9002,
        mid=59164988,
        name="Trevor Lawrence",
        market_name="MVP Finalists",
        source="kalshi",
        current_prob=0.10,
        stored_change=-0.495,
        basis=0.595,
        age_hours=30.0,  # expired >24h dated basis
    )
    payload = _movers_payload([malik, trevor], 24)
    assert payload == {"movers": [], "timeframe_hours": 24}


@pytest.mark.parametrize("source", ["kalshi", "polymarket", "odds_api", "datagolf"])
def test_all_venues_with_fresh_dated_basis_serve_exact_dated_delta(source):
    """Any venue with a valid 12h-24h basis serves current - basis consistently."""
    row = _make_outcome(
        oid=101,
        mid=5001,
        name="Contender",
        market_name="Title Winner",
        source=source,
        current_prob=0.45,
        stored_change=0.35,  # raw per-write column intentionally differs
        basis=0.30,
        age_hours=18.0,
    )
    payload = _movers_payload([row], 24)
    assert len(payload["movers"]) == 1
    assert payload["movers"][0]["probability_change_24h"] == pytest.approx(0.15)


def test_flat_dated_move_and_stale_cache_rows_are_filtered_out():
    """If current == basis (flat 24h), row is omitted even with huge raw probability_change_24h."""
    flat = _make_outcome(
        oid=201,
        mid=6001,
        name="Flat Runner",
        market_name="Championship",
        source="kalshi",
        current_prob=0.40,
        stored_change=-0.50,
        basis=0.40,
        age_hours=18.0,
    )
    assert _movers_payload([flat], 24) == {"movers": [], "timeframe_hours": 24}


@pytest.mark.asyncio
async def test_route_uses_v2_cache_key_and_drops_null_or_zero_delta_cached_rows(monkeypatch):
    from app.tasks import redis_state

    assert ":v2:" in movers_cache_key(24, 10)
    stale_cached = {
        "movers": [
            {"outcome_id": 1, "current_probability": 0.30, "probability_change_24h": None},
            {"outcome_id": 2, "current_probability": 0.25, "probability_change_24h": 0},
            {"outcome_id": 3, "current_probability": None, "probability_change_24h": -0.20},
            {"outcome_id": 4, "current_probability": 0.45, "probability_change_24h": 0.12},
        ],
        "timeframe_hours": 24,
    }
    monkeypatch.setattr(
        redis_state,
        "get_redis_client",
        lambda: SimpleNamespace(get=lambda key: json.dumps(stale_cached)),
    )
    served = await get_futures_movers(hours=24, limit=10, db=None)
    assert served == {
        "movers": [{"outcome_id": 4, "current_probability": 0.45, "probability_change_24h": 0.12}],
        "timeframe_hours": 24,
    }
