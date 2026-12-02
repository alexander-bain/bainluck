"""Tests for #14183 row 1 jump: /api/futures/movers never serves an unsupported 24h move."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes.futures import (
    _movers_candidate_limit,
    _movers_payload,
    build_and_cache_movers,
    get_futures_movers,
    movers_cache_key,
)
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


def test_garbage_outcome_names_excluded_even_with_fresh_dated_basis():
    """Fable 7321912764 item 3: _GARBAGE_OUTCOME_RE placeholders never enter /movers."""
    rows = [
        _make_outcome(
            oid=301,
            mid=7001,
            name="Player A",
            market_name="PGA Event",
            source="kalshi",
            current_prob=0.80,
            stored_change=0.50,
            basis=0.30,
        ),
        _make_outcome(
            oid=302,
            mid=7002,
            name="player AB",
            market_name="PGA Event",
            source="polymarket",
            current_prob=0.75,
            stored_change=0.45,
            basis=0.30,
        ),
        _make_outcome(
            oid=303,
            mid=7003,
            name="PLAYER XYZ",
            market_name="PGA Event",
            source="datagolf",
            current_prob=0.70,
            stored_change=0.40,
            basis=0.30,
        ),
        _make_outcome(
            oid=304,
            mid=7004,
            name="Scottie Scheffler",
            market_name="PGA Event",
            source="datagolf",
            current_prob=0.60,
            stored_change=0.25,
            basis=0.35,
        ),
        _make_outcome(
            oid=305,
            mid=7005,
            name="Player 1",
            market_name="MVP Winner",
            source="kalshi",
            current_prob=0.55,
            stored_change=0.20,
            basis=0.35,
        ),
    ]
    payload = _movers_payload(rows, 24)
    assert [r["name"] for r in payload["movers"]] == ["Scottie Scheffler", "Player 1"]


@pytest.mark.asyncio
async def test_overfetch_surfaces_valid_rank_11_plus_movers_when_top_raw_rows_lack_dated_basis():
    """Fable 7321912764 item 2: stale top-10 raw rows do not yield an empty list when 11+ are valid."""
    from sqlalchemy.dialects import postgresql

    stale_top_10 = [
        _make_outcome(
            oid=1001 + i,
            mid=8001 + i,
            name=f"Stale {i}",
            market_name=f"Market {i}",
            source="kalshi",
            current_prob=0.30,
            stored_change=-round(0.90 - 0.01 * i, 2),
            basis=None if i % 2 == 0 else 0.70,
            age_hours=30.0,
        )
        for i in range(10)
    ]
    # Ranks 11..15 have smaller raw deltas (0.50..0.46) and valid 18h dated moves
    # of varying sizes so post-filter order preserves SQL's stored per-write
    # probability_change_24h order (#4079 test_8) rather than re-ranking by dated delta.
    valid_11_to_15 = [
        _make_outcome(
            oid=1011, mid=8011, name="Valid 15pp", market_name="Valid M1",
            source="kalshi", current_prob=0.45, stored_change=0.50, basis=0.30,
        ),
        _make_outcome(
            oid=1012, mid=8012, name="Valid -45pp", market_name="Valid M2",
            source="polymarket", current_prob=0.15, stored_change=-0.49, basis=0.60,
        ),
        _make_outcome(
            oid=1013, mid=8013, name="Valid 25pp", market_name="Valid M3",
            source="kalshi", current_prob=0.55, stored_change=0.48, basis=0.30,
        ),
        _make_outcome(
            oid=1014, mid=8014, name="Valid 35pp", market_name="Valid M4",
            source="odds_api", current_prob=0.65, stored_change=0.47, basis=0.30,
        ),
        _make_outcome(
            oid=1015, mid=8015, name="Valid -5pp", market_name="Valid M5",
            source="datagolf", current_prob=0.25, stored_change=-0.46, basis=0.30,
        ),
    ]
    ranked_raw = sorted(
        stale_top_10 + valid_11_to_15,
        key=lambda o: abs(float(o.probability_change_24h)),
        reverse=True,
    )

    class _FakeDB:
        def __init__(self) -> None:
            self.compiled_sqls: list[str] = []

        async def execute(self, query):
            sql = " ".join(
                str(
                    query.compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                ).split()
            )
            self.compiled_sqls.append(sql)
            # Parse trailing LIMIT from query to prove SQL limit uses candidate over-fetch.
            lim = int(sql.rsplit("LIMIT ", 1)[1])
            rows = ranked_raw[:lim]
            return SimpleNamespace(
                unique=lambda: SimpleNamespace(
                    scalars=lambda: SimpleNamespace(all=lambda: rows)
                )
            )

    class _FakeRedis:
        def __init__(self) -> None:
            self.store: dict[str, tuple[int, str]] = {}

        def setex(self, key: str, ttl: int, val: str) -> None:
            self.store[key] = (ttl, val)

    db10 = _FakeDB()
    redis10 = _FakeRedis()
    expected_cand = _movers_candidate_limit(10)
    assert expected_cand > 10
    res10 = await build_and_cache_movers(24, 10, db10, redis10)
    assert db10.compiled_sqls[0].endswith(f"LIMIT {expected_cand}")
    assert [r["outcome_id"] for r in res10["movers"]] == [1011, 1012, 1013, 1014, 1015]
    assert list(redis10.store) == [movers_cache_key(24, 10)]

    # And when more valid rows exist than `limit`, the output is capped at `limit`.
    res3 = await build_and_cache_movers(24, 3, _FakeDB(), None)
    assert [r["outcome_id"] for r in res3["movers"]] == [1011, 1012, 1013]
