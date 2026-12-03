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
async def test_route_uses_v3_cache_key_and_drops_null_or_zero_delta_cached_rows(monkeypatch):
    from app.tasks import redis_state

    assert ":v3:" in movers_cache_key(24, 10)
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
    # of varying sizes so post-filter order sorts by descending printed dated
    # magnitude (#14183 Call 77) rather than SQL's stored per-write delta order.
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
    assert [r["outcome_id"] for r in res10["movers"]] == [1012, 1014, 1013, 1011, 1015]
    printed_mags = [abs(r["probability_change_24h"]) for r in res10["movers"]]
    assert printed_mags == sorted(printed_mags, reverse=True)
    assert list(redis10.store) == [movers_cache_key(24, 10)]

    # And when more valid rows exist than `limit`, the output is capped at `limit`.
    res3 = await build_and_cache_movers(24, 3, _FakeDB(), None)
    assert [r["outcome_id"] for r in res3["movers"]] == [1012, 1014, 1013]


def _attach_outcomes(
    *,
    mid: int,
    market_name: str,
    source: str,
    specs: list[tuple[int, str, float | None, float | None, float | None]],
    event_id: int | None = None,
    created_at: datetime | None = None,
    status: str = "open",
    settled_at: datetime | None = None,
    mutually_exclusive: bool = True,
    winner_oid: int | None = None,
    resolution_source: str | None = None,
    graded_oids: dict[int, tuple[bool, str | None]] | None = None,
    group_id: str | None = None,
    canonical_market_key: str | None = None,
):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat()
    basis_map = {
        str(oid): [basis, stamp]
        for oid, _name, _prob, _chg, basis in specs
        if basis is not None
    }
    market_obj = SimpleNamespace(
        id=mid,
        source=source,
        name=market_name,
        event_id=event_id,
        created_at=created_at,
        status=status,
        settled_at=settled_at,
        mutually_exclusive=mutually_exclusive,
        group_id=group_id,
        canonical_market_key=canonical_market_key,
        market_metadata={DATED_BASIS_METADATA_KEY: basis_map},
        outcomes=[],
    )
    rows = []
    for oid, name, prob, stored_chg, _basis in specs:
        if graded_oids and oid in graded_oids:
            is_winner, row_res_source = graded_oids[oid]
        else:
            is_winner = (oid == winner_oid) if winner_oid is not None else False
            row_res_source = resolution_source
        rows.append(
            SimpleNamespace(
                id=oid,
                market_id=mid,
                external_id=f"EXT-{oid}",
                name=name,
                market=market_obj,
                current_probability=prob,
                probability_change_24h=Decimal(str(stored_chg)) if stored_chg is not None else None,
                current_american_odds=200,
                rank=1,
                rank_change_24h=0,
                is_winner=is_winner,
                resolution_source=row_res_source,
            )
        )
    market_obj.outcomes = rows
    return rows


def test_call77_excludes_decided_tennis_match_both_legs_and_weather_bracket():
    """#14183 Call 77: decided tennis/weather markets leave /api/futures/movers."""
    tennis_rows = _attach_outcomes(
        mid=73518152,
        market_name="W15 Gurugram: Jaya Kapoor vs Fang An Lin",
        source="polymarket",
        specs=[
            (279595587, "Jaya Kapoor", 0.9995, 0.8945, 0.1050),
            (279595588, "Fang An Lin", 0.0005, -0.8945, 0.8950),
        ],
    )
    # Multi-bracket market where only the losing 32°C leg has a mover row, while
    # sibling 33°C is already >= 0.99 and every other bracket is <= 0.01.
    weather_rows = _attach_outcomes(
        mid=73269560,
        market_name="Highest temperature in Singapore today?",
        source="polymarket",
        specs=[
            (278367101, "33°C", 0.9950, None, None),
            (278367102, "30°C", 0.0005, None, None),
            (278367103, "32°C", 0.0005, -0.4245, 0.4250),
        ],
    )
    open_rows = _attach_outcomes(
        mid=70442903,
        market_name="Will Qatar join the Mecca Agreement?",
        source="polymarket",
        specs=[
            (265346822, "Yes", 0.70, 0.60, 0.10),
            (265346823, "No", 0.30, -0.60, 0.90),
        ],
    )

    payload = _movers_payload(tennis_rows + [weather_rows[2]] + open_rows, 24)
    # #14183 Call 102: one market gives one row (the rising Yes leg at +0.60).
    assert [(r["market_id"], r["name"]) for r in payload["movers"]] == [(70442903, "Yes")]


def test_call77_keeps_independent_market_with_99pct_leg_beside_60pct_legs():
    """#14183 Call 77 + Call 102: undecided market stays and emits its single biggest-moving leg."""
    independent_rows = _attach_outcomes(
        mid=91001,
        market_name="Which teams make the playoffs?",
        source="polymarket",
        specs=[
            (910011, "Team Alpha", 0.995, 0.10, 0.895),
            (910012, "Team Beta", 0.60, 0.25, 0.35),
            (910013, "Team Gamma", 0.40, -0.25, 0.65),
        ],
    )
    payload = _movers_payload(independent_rows, 24)
    assert [r["outcome_id"] for r in payload["movers"]] == [910012]


def test_call77_orders_by_printed_dated_delta_not_stored_per_write_delta():
    """#14183 Call 77 Done-when #2: movers list orders by printed probability_change_24h."""
    a_rows = _attach_outcomes(
        mid=92001,
        market_name="Market A",
        source="kalshi",
        specs=[(920011, "A Yes", 0.25, 0.40, 0.85)],  # stored 0.40, printed -0.60
    )
    b_rows = _attach_outcomes(
        mid=92002,
        market_name="Market B",
        source="polymarket",
        specs=[(920021, "B Yes", 0.18, 0.50, 0.60)],  # stored 0.50, printed -0.42
    )
    c_rows = _attach_outcomes(
        mid=92003,
        market_name="Market C",
        source="kalshi",
        specs=[(920031, "C Yes", 0.74, 0.45, 0.30)],  # stored 0.45, printed +0.44
    )
    payload = _movers_payload(b_rows + c_rows + a_rows, 24)
    assert [r["market_id"] for r in payload["movers"]] == [92001, 92003, 92002]
    assert [r["probability_change_24h"] for r in payload["movers"]] == pytest.approx(
        [-0.60, 0.44, -0.42]
    )


@pytest.mark.asyncio
async def test_call77_build_and_cache_movers_end_to_end_real_sqlite_loads_siblings(monkeypatch):
    """Real ORM query loads market.outcomes siblings on both pooled and oracle arms."""
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport
    from app.routes import futures as futures_routes

    eng = create_engine("sqlite://")
    Base.metadata.create_all(
        eng,
        tables=[
            Sport.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
        ],
    )
    stamp_iso = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess

        async def execute(self, query):
            return self._sess.execute(query)

    with Session(eng) as s:
        # 1. Decided tennis match (0.9995 / 0.0005) — excluded even with huge move.
        s.add(
            FuturesMarket(
                id=1,
                source="polymarket",
                external_id="M1",
                name="W15 Tennis Decided",
                status="open",
                max_movement_24h=0.8945,
                market_metadata={
                    DATED_BASIS_METADATA_KEY: {
                        "11": [0.1050, stamp_iso],
                        "12": [0.8950, stamp_iso],
                    }
                },
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=11, market_id=1, external_id="O11", name="Winner",
                    current_probability=0.9995, probability_change_24h=Decimal("0.8945"),
                ),
                FuturesOutcome(
                    id=12, market_id=1, external_id="O12", name="Loser",
                    current_probability=0.0005, probability_change_24h=Decimal("-0.8945"),
                ),
            ]
        )

        # 2. Decided multi-bracket weather market — sibling 33°C at 0.995 has no
        #    probability_change_24h so SQL never fetches it directly; selectinload
        #    must load it so the losing 32°C leg is recognized as decided!
        s.add(
            FuturesMarket(
                id=2,
                source="polymarket",
                external_id="M2",
                name="Weather Singapore High Temp",
                status="open",
                max_movement_24h=0.4245,
                market_metadata={DATED_BASIS_METADATA_KEY: {"22": [0.4250, stamp_iso]}},
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=21, market_id=2, external_id="O21", name="33°C",
                    current_probability=0.9950, probability_change_24h=None,
                ),
                FuturesOutcome(
                    id=22, market_id=2, external_id="O22", name="32°C",
                    current_probability=0.0005, probability_change_24h=Decimal("-0.4245"),
                ),
            ]
        )

        # 3. Independent Yes/No with 0.995 leg beside 0.60 leg — must stay.
        s.add(
            FuturesMarket(
                id=3,
                source="polymarket",
                external_id="M3",
                name="Independent Playoffs",
                status="open",
                max_movement_24h=0.25,
                market_metadata={DATED_BASIS_METADATA_KEY: {"31": [0.8950, stamp_iso]}},
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=31, market_id=3, external_id="O31", name="Team 99",
                    current_probability=0.9950, probability_change_24h=Decimal("0.10"),
                ),
                FuturesOutcome(
                    id=32, market_id=3, external_id="O32", name="Team 60",
                    current_probability=0.60, probability_change_24h=Decimal("0.25"),
                ),
            ]
        )

        # 4. Printed-order pair (#4079 test_8 inversion): stored 0.05/dated 0.15 vs stored 0.12/dated 0.08.
        s.add(
            FuturesMarket(
                id=4,
                source="kalshi",
                external_id="M4",
                name="Printed Bigger",
                status="open",
                max_movement_24h=0.05,
                market_metadata={DATED_BASIS_METADATA_KEY: {"41": [0.35, stamp_iso]}},
            )
        )
        s.add(
            FuturesOutcome(
                id=41, market_id=4, external_id="O41", name="Yes",
                current_probability=0.50, probability_change_24h=Decimal("0.05"),
            )
        )
        s.add(
            FuturesMarket(
                id=5,
                source="kalshi",
                external_id="M5",
                name="Stored Bigger",
                status="open",
                max_movement_24h=0.12,
                market_metadata={DATED_BASIS_METADATA_KEY: {"51": [0.50, stamp_iso]}},
            )
        )
        s.add(
            FuturesOutcome(
                id=51, market_id=5, external_id="O51", name="Yes",
                current_probability=0.58, probability_change_24h=Decimal("0.12"),
            )
        )
        s.commit()

        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            res = await build_and_cache_movers(24, 10, _SyncAsyncDB(s), None)
            assert [r["outcome_id"] for r in res["movers"]] == [41, 31, 51]
            assert [r["probability_change_24h"] for r in res["movers"]] == pytest.approx(
                [0.15, 0.10, 0.08]
            )


def test_decision_535a_narrowed_decided_rule_age_and_game_link():
    """#14183 535: A: old unlinked decided market keeps seat; <7d or game-tied stays off; undecided stays."""
    now = datetime.now(timezone.utc)
    # 1. Decided, 30 days old, no event_id, ungraded -> listed with dated move.
    old_unlinked = _attach_outcomes(
        mid=95001,
        market_name="Fed Chair Nominee?",
        source="kalshi",
        event_id=None,
        created_at=now - timedelta(days=30),
        specs=[
            (950011, "Candidate A", 0.995, 0.65, 0.345),
            (950012, "Candidate B", 0.005, -0.65, 0.655),
        ],
    )
    # 2. Decided, 2 days old, no event_id -> dropped.
    young_unlinked = _attach_outcomes(
        mid=95002,
        market_name="Two-day Tennis Match",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=2),
        specs=[
            (950021, "Player One", 0.995, 0.70, 0.295),
            (950022, "Player Two", 0.005, -0.70, 0.705),
        ],
    )
    # 3. Decided, 30 days old, tied to a game (event_id set) -> dropped however old.
    old_game_tied = _attach_outcomes(
        mid=95003,
        market_name="Super Bowl Game Winner",
        source="kalshi",
        event_id=88001,
        created_at=now - timedelta(days=30),
        specs=[
            (950031, "Team A", 0.995, 0.60, 0.395),
            (950032, "Team B", 0.005, -0.60, 0.605),
        ],
    )
    # 4. Undecided open non-game market (2 days old, no event_id) -> listed as before.
    undecided = _attach_outcomes(
        mid=95004,
        market_name="2026 Senate Control",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=2),
        specs=[
            (950041, "Yes", 0.68, 0.22, 0.46),
            (950042, "No", 0.32, -0.22, 0.54),
        ],
    )
    # 5. Undecided open game-tied market (Decision 560: A) -> dropped at all times.
    undecided_game = _attach_outcomes(
        mid=95005,
        market_name="Game Moneyline",
        source="polymarket",
        event_id=88002,
        created_at=now - timedelta(days=2),
        specs=[
            (950051, "Team X", 0.68, 0.42, 0.26),
            (950052, "Team Y", 0.32, -0.42, 0.74),
        ],
    )

    payload = _movers_payload(
        old_unlinked + young_unlinked + old_game_tied + undecided + undecided_game, 24
    )
    returned_ids = [r["market_id"] for r in payload["movers"]]
    # #14183 535: A + 560: A: 30d unlinked decided market and undecided non-game market stay; games stay off.
    assert returned_ids == [95001, 95004]
    assert [r["probability_change_24h"] for r in payload["movers"]] == pytest.approx([0.65, 0.22])


def test_decision_535a_settled_means_settled_excludes_graded_markets():
    """#14183 535: A: graded/settled markets never appear on open movers even when >= 7d old."""
    old = datetime.now(timezone.utc) - timedelta(days=30)
    graded_status = _attach_outcomes(
        mid=96001,
        market_name="Resolved Election",
        source="kalshi",
        created_at=old,
        status="resolved",
        specs=[(960011, "Yes", 0.995, 0.50, 0.495)],
    )
    graded_settled_at = _attach_outcomes(
        mid=96002,
        market_name="Stamped Settled Market",
        source="polymarket",
        created_at=old,
        status="open",
        settled_at=datetime.now(timezone.utc) - timedelta(hours=1),
        specs=[(960021, "Yes", 0.995, 0.50, 0.495)],
    )
    graded_winner = _attach_outcomes(
        mid=96003,
        market_name="Outcome Crowned Winner",
        source="kalshi",
        created_at=old,
        status="open",
        winner_oid=960031,
        resolution_source="kalshi_settled",
        specs=[
            (960031, "Winner", 0.995, 0.50, 0.495),
            (960032, "Loser", 0.005, -0.50, 0.505),
        ],
    )
    assert _movers_payload(graded_status + graded_settled_at + graded_winner, 24) == {
        "movers": [],
        "timeframe_hours": 24,
    }


@pytest.mark.asyncio
async def test_decision_535a_end_to_end_real_sqlite_long_running_vs_young_and_game(monkeypatch):
    """Real ORM query + _movers_payload preserves 30d unlinked decided market and drops 2d / game-tied."""
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport
    from app.routes import futures as futures_routes

    eng = create_engine("sqlite://")
    Base.metadata.create_all(
        eng,
        tables=[
            Sport.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
        ],
    )
    now = datetime.now(timezone.utc)
    stamp_iso = (now - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess

        async def execute(self, query):
            return self._sess.execute(query)

    with Session(eng) as s:
        s.add(Sport(id=1, key="basketball_nba", name="NBA"))
        s.add(
            Event(
                id=777,
                sport_id=1,
                external_id="EV-777",
                home_team_name="Team A",
                away_team_name="Team B",
                commence_time=now - timedelta(hours=3),
                status="live",
            )
        )
        # 1. 30-day unlinked decided ungraded market -> kept even on its resolution day (#14375).
        s.add(
            FuturesMarket(
                id=101,
                source="kalshi",
                external_id="M101",
                name="Long-running Nominee",
                status="open",
                event_id=None,
                created_at=now - timedelta(days=30),
                resolution_date=now + timedelta(hours=2),
                max_movement_24h=0.60,
                market_metadata={DATED_BASIS_METADATA_KEY: {"1011": [0.395, stamp_iso]}},
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=1011, market_id=101, external_id="O1011", name="Yes",
                    current_probability=0.995, probability_change_24h=Decimal("0.60"),
                ),
                FuturesOutcome(
                    id=1012, market_id=101, external_id="O1012", name="No",
                    current_probability=0.005, probability_change_24h=None,
                ),
            ]
        )
        # 2. 2-day unlinked decided market -> dropped.
        s.add(
            FuturesMarket(
                id=102,
                source="polymarket",
                external_id="M102",
                name="Short-lived Decided",
                status="open",
                event_id=None,
                created_at=now - timedelta(days=2),
                max_movement_24h=0.70,
                market_metadata={DATED_BASIS_METADATA_KEY: {"1021": [0.295, stamp_iso]}},
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=1021, market_id=102, external_id="O1021", name="Winner",
                    current_probability=0.995, probability_change_24h=Decimal("0.70"),
                ),
                FuturesOutcome(
                    id=1022, market_id=102, external_id="O1022", name="Loser",
                    current_probability=0.005, probability_change_24h=None,
                ),
            ]
        )
        # 3. 30-day game-tied decided market -> dropped.
        s.add(
            FuturesMarket(
                id=103,
                source="kalshi",
                external_id="M103",
                name="Old Game-Tied Decided",
                status="open",
                event_id=777,
                created_at=now - timedelta(days=30),
                max_movement_24h=0.80,
                market_metadata={DATED_BASIS_METADATA_KEY: {"1031": [0.195, stamp_iso]}},
            )
        )
        s.add_all(
            [
                FuturesOutcome(
                    id=1031, market_id=103, external_id="O1031", name="Team A",
                    current_probability=0.995, probability_change_24h=Decimal("0.80"),
                ),
                FuturesOutcome(
                    id=1032, market_id=103, external_id="O1032", name="Team B",
                    current_probability=0.005, probability_change_24h=None,
                ),
            ]
        )
        s.commit()

        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            res = await build_and_cache_movers(24, 10, _SyncAsyncDB(s), None)
            assert [r["market_id"] for r in res["movers"]] == [101]
            assert res["movers"][0]["probability_change_24h"] == pytest.approx(0.60)


def test_decision_535a_ladder_with_graded_and_live_rungs_keeps_live_drops_graded():
    """4d non-exclusive ladder with 6 graded rungs and 12 live rungs keeps live rungs and omits graded rows."""
    now = datetime.now(timezone.utc)
    graded_map = {970100 + i: (True, "kalshi_settled") for i in range(6)}
    specs = [
        (970100 + i, f"$Hit {i}", 0.995, 0.45, 0.545)
        for i in range(6)
    ] + [
        (970100 + 6 + j, f"$Live {j}", 0.26, -0.355 if j == 0 else -0.10, 0.615 if j == 0 else 0.36)
        for j in range(12)
    ]
    rows = _attach_outcomes(
        mid=9701,
        market_name="What will Silver (XAGUSD) hit Week of Nov 30?",
        source="kalshi",
        created_at=now - timedelta(days=4),
        mutually_exclusive=False,
        graded_oids=graded_map,
        specs=specs,
    )
    payload = _movers_payload(rows, 24)
    # #14183 Call 102: graded legs are dropped and the single largest live leg represents the market.
    assert [r["outcome_id"] for r in payload["movers"]] == [970106]
    assert payload["movers"][0]["outcome_id"] not in graded_map


def test_decision_535a_season_eliminated_and_crowned_winner_vs_live():
    """90d mutually-exclusive season winner: eliminated contenders drop individually; crowned winner drops market."""
    now = datetime.now(timezone.utc)
    season_graded = {970200 + i: (False, "eliminated") for i in range(3)}
    season_rows = _attach_outcomes(
        mid=9702,
        market_name="2027 Pro Championship",
        source="polymarket",
        created_at=now - timedelta(days=90),
        mutually_exclusive=True,
        graded_oids=season_graded,
        specs=[
            (970200 + i, f"Eliminated {i}", 0.005, -0.40, 0.405)
            for i in range(3)
        ] + [
            (970200 + 3 + j, f"Contender {j}", 0.32, 0.18, 0.14)
            for j in range(5)
        ],
    )
    # One winner crowned on mutually-exclusive market while sibling has no resolution_source -> entire market excluded.
    crowned_market = _attach_outcomes(
        mid=9705,
        market_name="2026 Cup Winner",
        source="kalshi",
        created_at=now - timedelta(days=90),
        mutually_exclusive=True,
        graded_oids={970501: (True, None)},
        specs=[
            (970501, "Champion", 0.995, 0.45, 0.545),
            (970502, "Runner-up", 0.005, -0.45, 0.455),
        ],
    )
    # Non-exclusive market where ALL loaded siblings are graded -> entire market excluded.
    all_graded_nonexcl = _attach_outcomes(
        mid=9704,
        market_name="All Graded Ladder",
        source="kalshi",
        created_at=now - timedelta(days=30),
        mutually_exclusive=False,
        graded_oids={970401: (True, "kalshi_settled"), 970402: (False, "kalshi_settled")},
        specs=[
            (970401, "$100", 0.995, 0.55, 0.445),
            (970402, "$120", 0.005, -0.55, 0.555),
        ],
    )
    payload = _movers_payload(season_rows + crowned_market + all_graded_nonexcl, 24)
    returned_oids = {r["outcome_id"] for r in payload["movers"]}
    assert returned_oids == {970203}
    assert returned_oids.isdisjoint({970200, 970201, 970202, 970501, 970502, 970401, 970402})


def test_decision_535a_golf_withdrawn_drops_withdrawn_keeps_live_golfers():
    """Mutually-exclusive golf market: withdrawn golfer drops and top live golfer leads."""
    now = datetime.now(timezone.utc)
    golf_rows = _attach_outcomes(
        mid=9703,
        market_name="Masters Winner",
        source="kalshi",
        created_at=now - timedelta(days=5),
        mutually_exclusive=True,
        graded_oids={970301: (False, "withdrew")},
        specs=[
            (970301, "Withdrawn Player", 0.005, -0.50, 0.505),
            (970302, "Live Leader", 0.44, 0.24, 0.20),
            (970303, "Live Chaser", 0.22, 0.12, 0.10),
        ],
    )
    payload = _movers_payload(golf_rows, 24)
    assert [r["outcome_id"] for r in payload["movers"]] == [970302]


@pytest.mark.parametrize(
    "market_name",
    [
        "Kentucky Wildcats vs. Virginia Cavaliers",
        "Grizzlies vs. Pistons",
        "Deportivo Toluca FC vs. CF Cruz Azul - More Markets",
        "Los Angeles L vs New Orleans: Assists",
        "Santos FC vs. Botafogo FR - More Markets",
    ],
)
def test_amended_call102_detector_knows_all_five_single_game_containers(market_name: str):
    """Amended Call 102 (#14183): unlinked single-game detector knows tonight's five by name."""
    from types import SimpleNamespace
    from app.routes.futures import _movers_is_single_game

    container = SimpleNamespace(
        name=market_name,
        external_id="poly-123",
        event_id=None,
        container_of_event_id=None,
        sport_id=None,
        llm_sport_category="sports",
        sport=None,
    )
    assert _movers_is_single_game(container) is True

    title_market = SimpleNamespace(
        name="NBA Champion 2027",
        external_id="poly-title",
        event_id=None,
        container_of_event_id=None,
        sport_id=1,
        llm_sport_category="basketball",
        sport=None,
    )
    assert _movers_is_single_game(title_market) is False


def test_amended_call102_six_shapes_preserve_535a_and_exclude_single_game():
    """Amended Call 102 (#14183): exact 6-shape truth table for _movers_should_exclude_decided + payload."""
    now = datetime.now(timezone.utc)

    # Shape 1: Open 60d, no sport; decided 2h ago, on its resolution day (resolved 2h ago) -> ON.
    shape1 = _attach_outcomes(
        mid=98011,
        market_name="Federal Shutdown Resolution Day Market",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=60),
        specs=[
            (281001, "Yes", 0.995, 0.55, 0.445),
            (281002, "No", 0.005, -0.55, 0.555),
        ],
    )
    shape1[0].market.resolution_date = now - timedelta(hours=2)

    # Shape 2: Open 60d, no sport; decided this afternoon, resolving tonight -> ON.
    shape2 = _attach_outcomes(
        mid=98012,
        market_name="Decided This Afternoon Resolving Tonight",
        source="kalshi",
        event_id=None,
        created_at=now - timedelta(days=60),
        specs=[
            (281003, "Yes", 0.995, 0.52, 0.475),
            (281004, "No", 0.005, -0.52, 0.525),
        ],
    )
    shape2[0].market.resolution_date = now + timedelta(hours=3)

    # Shape 3: Title market decided the night title is won (sport + group + commence_time set, resolves in 3 weeks) -> ON.
    shape3 = _attach_outcomes(
        mid=98013,
        market_name="2027 World Series Champion",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=60),
        specs=[
            (281005, "Dodgers", 0.995, 0.48, 0.515),
            (281006, "Yankees", 0.005, -0.48, 0.485),
        ],
    )
    shape3[0].market.group_id = "polymarket:title-98013"
    shape3[0].market.llm_sport_category = "baseball"
    shape3[0].market.sport_id = 3
    shape3[0].market.commence_time = now - timedelta(days=60)
    shape3[0].market.resolution_date = now + timedelta(days=21)

    # Shape 4: Long-running market decided early, resolving in a month, no sport -> ON.
    shape4 = _attach_outcomes(
        mid=98014,
        market_name="Long-running Early Decided Month Out",
        source="kalshi",
        event_id=None,
        created_at=now - timedelta(days=60),
        specs=[
            (281007, "Yes", 0.995, 0.45, 0.545),
            (281008, "No", 0.005, -0.45, 0.455),
        ],
    )
    shape4[0].market.resolution_date = now + timedelta(days=30)

    # Shape 5: Kentucky-Virginia single-game container (unlinked, 14d old, resolution_date 2.5h ago) -> OFF.
    shape5 = _attach_outcomes(
        mid=71087346,
        market_name="Kentucky Wildcats vs. Virginia Cavaliers",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=14),
        mutually_exclusive=False,
        specs=[
            (281009, "Spread -2.5", 0.995, 0.925, 0.070),
            (281010, "Spread -1.5", 0.005, -0.830, 0.835),
        ],
    )
    shape5[0].market.group_id = "polymarket:1414405"
    shape5[0].market.llm_sport_category = "basketball"
    shape5[0].market.sport_id = 12
    shape5[0].market.commence_time = now - timedelta(days=14)
    shape5[0].market.resolution_date = now - timedelta(hours=2, minutes=30)

    # Shape 5b: Single-game container still undecided whose game time has already passed -> OFF.
    shape5_undecided_past = _attach_outcomes(
        mid=71087347,
        market_name="Grizzlies vs. Pistons",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=2),
        mutually_exclusive=False,
        specs=[
            (281011, "Spread -3.5", 0.60, 0.40, 0.20),
            (281012, "Spread +3.5", 0.40, -0.40, 0.80),
        ],
    )
    shape5_undecided_past[0].market.llm_sport_category = "basketball"
    shape5_undecided_past[0].market.resolution_date = now - timedelta(hours=1)

    # Shape 6: Undecided long-running market 1 hour past its resolution time -> ON.
    shape6 = _attach_outcomes(
        mid=98016,
        market_name="Undecided Past Resolution Time Market",
        source="polymarket",
        event_id=None,
        created_at=now - timedelta(days=60),
        specs=[
            (281013, "Yes", 0.65, 0.30, 0.35),
            (281014, "No", 0.35, -0.30, 0.65),
        ],
    )
    shape6[0].market.resolution_date = now - timedelta(hours=1)

    payload = _movers_payload(
        shape1 + shape2 + shape3 + shape4 + shape5 + shape5_undecided_past + shape6,
        24,
        limit=10,
    )
    assert [r["market_id"] for r in payload["movers"]] == [98011, 98012, 98013, 98014, 98016]


def test_call102_one_market_one_row_flood_and_two_sided_tie_and_quiet_day():
    """Fault 2 (#14183 Call 102): one row per market, rising leg wins ties, quiet day still serves."""
    now = datetime.now(timezone.utc)
    # 1. Flood from Grizzlies vs. Pistons (11 outcomes on mid=71087229) vs 5 other distinct markets.
    grizzlies_rows = _attach_outcomes(
        mid=71087229,
        market_name="Grizzlies vs. Pistons",
        source="polymarket",
        created_at=now - timedelta(days=1),
        mutually_exclusive=False,
        specs=[
            (722900 + i, f"O/U {188 + i}.5", 0.05 + 0.01 * i, -(0.90 - 0.02 * i), 0.95 - 0.01 * i)
            for i in range(11)
        ],
    )
    grizzlies_rows[0].market.resolution_date = now + timedelta(hours=4)

    # 2. Two-sided tie with slight float precision drift: rising No (+0.8109999999999999) beats falling Yes (-0.811).
    two_sided = _attach_outcomes(
        mid=73447555,
        market_name="Two-sided event market",
        source="polymarket",
        created_at=now - timedelta(days=3),
        specs=[
            (734401, "Yes", 0.044, -0.811, 0.855),
            (734402, "No", 0.956, 0.8109999999999999, 0.145),
        ],
    )
    two_sided[0].market.resolution_date = now + timedelta(days=2)

    others = [
        row
        for idx in range(4)
        for row in _attach_outcomes(
            mid=80001 + idx,
            market_name=f"Other Market {idx}",
            source="kalshi",
            created_at=now - timedelta(days=2),
            specs=[(80010 + idx, "Yes", 0.60, 0.25 - 0.02 * idx, 0.35 + 0.02 * idx)],
        )
    ]

    payload = _movers_payload(grizzlies_rows + two_sided + others, 24, limit=10)
    mids = [r["market_id"] for r in payload["movers"]]
    assert len(mids) == 6
    assert len(mids) == len(set(mids)), f"duplicate market in movers: {mids}"
    assert mids[0] == 71087229
    assert payload["movers"][0]["outcome_id"] == 722900  # largest move (-0.90)
    assert mids[1] == 73447555
    assert payload["movers"][1]["outcome_id"] == 734402  # rising No side won the tie

    # 3. Quiet day guard: only 2 distinct markets still return both cleanly.
    quiet = _movers_payload(two_sided + others[:1], 24, limit=10)
    assert [r["market_id"] for r in quiet["movers"]] == [73447555, 80001]


def _build_call111_sqlite_engine():
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
        return "JSON"

    from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport

    eng = create_engine("sqlite://")
    Base.metadata.create_all(
        eng,
        tables=[
            Sport.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
        ],
    )
    return eng


@pytest.mark.asyncio
async def test_call111_forty_game_legs_ahead_of_ten_movers_returns_all_ten(monkeypatch):
    """#14183 Call 111: 40 game-market legs (linked & unlinked) cannot starve 10 long-running movers."""
    from sqlalchemy.orm import Session
    from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport
    from app.routes import futures as futures_routes

    eng = _build_call111_sqlite_engine()
    now = datetime.now(timezone.utc)
    stamp_iso = (now - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess
            self.calls = 0

        async def execute(self, query):
            self.calls += 1
            return self._sess.execute(query)

    with Session(eng) as s:
        s.add(Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True))
        s.add(
            Event(
                id=501,
                sport_id=1,
                external_id="EVT-501",
                home_team_name="Celtics",
                away_team_name="Knicks",
                commence_time=now - timedelta(hours=2),
                status="live",
            )
        )
        # 20 linked game legs (`event_id=501`) with larger moves (0.90..0.71).
        for idx in range(10):
            mid = 5000 + idx
            chg = Decimal(f"{0.90 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"G-{mid}",
                    name=f"Linked Game Market {idx}",
                    status="open",
                    event_id=501,
                    max_movement_24h=chg,
                    created_at=now - timedelta(hours=6),
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [float(Decimal('0.95') - chg), stamp_iso]}},
                )
            )
            for leg in range(2):
                oid = mid * 100 + leg + 1
                s.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=mid,
                        external_id=f"GO-{oid}",
                        name=f"Leg {leg}",
                        current_probability=0.95 - 0.05 * leg,
                        probability_change_24h=chg if leg == 0 else -chg,
                    )
                )

        # 20 unlinked name-detected game legs (`event_id=None`) with moves (0.65..0.56).
        for idx in range(10):
            mid = 6000 + idx
            chg = Decimal(f"{0.65 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"UG-{mid}",
                    name=f"Grizzlies vs. Pistons Prop {idx}",
                    status="open",
                    sport_id=1,
                    llm_sport_category="basketball",
                    event_id=None,
                    max_movement_24h=chg,
                    created_at=now - timedelta(days=1),
                    commence_time=now - timedelta(hours=3),
                    resolution_date=now - timedelta(hours=1),
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.10, stamp_iso]}},
                )
            )
            for leg in range(2):
                oid = mid * 100 + leg + 1
                s.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=mid,
                        external_id=f"UGO-{oid}",
                        name=f"Prop Leg {leg}",
                        current_probability=0.50,
                        probability_change_24h=chg if leg == 0 else -chg,
                    )
                )

        # 10 valid long-running futures movers ranked below the 40 game legs (0.40..0.31).
        for idx in range(10):
            mid = 7000 + idx
            chg = Decimal(f"{0.40 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"LR-{mid}",
                    name=f"Long-Running Championship {idx}",
                    status="open",
                    created_at=now - timedelta(days=30),
                    max_movement_24h=chg,
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.20, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"LRO-{mid}",
                    name="Contender",
                    current_probability=float(Decimal("0.20") + chg),
                    probability_change_24h=chg,
                )
            )
        s.commit()

        # Force small candidate batches so unlinked games in batch 1 don't starve batch 2+ long-runners.
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_FACTOR", 1)
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_MIN", 10)
        monkeypatch.setattr(futures_routes, "_MOVERS_POOL_MIN", 50)
        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            db = _SyncAsyncDB(s)
            res = await build_and_cache_movers(24, 10, db, None)
            assert [r["market_id"] for r in res["movers"]] == list(range(7000, 7010))
            assert db.calls == 2  # Batch 1 hit 10 unlinked games, batch 2 filled all 10 long-runners


@pytest.mark.asyncio
async def test_call111_thirty_leg_market_takes_one_slot_and_quiet_day_unchanged(monkeypatch):
    """#14183 Call 111: one 30-leg market takes 1 SQL slot; no-games list is unchanged in 1 query."""
    from sqlalchemy.orm import Session
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.routes import futures as futures_routes

    eng = _build_call111_sqlite_engine()
    now = datetime.now(timezone.utc)
    stamp_iso = (now - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess
            self.calls = 0

        async def execute(self, query):
            self.calls += 1
            return self._sess.execute(query)

    with Session(eng) as s:
        # One 30-leg allowed market with huge moves (0.85..0.56).
        s.add(
            FuturesMarket(
                id=8000,
                source="kalshi",
                external_id="BIG-30",
                name="2028 Election Winner",
                status="open",
                created_at=now - timedelta(days=60),
                max_movement_24h=Decimal("0.85"),
                market_metadata={
                    DATED_BASIS_METADATA_KEY: {
                        f"8000{i:02d}": [0.10, stamp_iso] for i in range(30)
                    }
                },
            )
        )
        for i in range(30):
            chg = Decimal(f"{0.85 - 0.01 * i:.2f}")
            s.add(
                FuturesOutcome(
                    id=800000 + i,
                    market_id=8000,
                    external_id=f"B30-{i}",
                    name=f"Candidate {i}",
                    current_probability=float(Decimal("0.10") + chg),
                    probability_change_24h=chg,
                )
            )
        # 10 other non-game markets ranked after BIG-30 (0.45..0.36).
        for idx in range(10):
            mid = 8100 + idx
            chg = Decimal(f"{0.45 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"NG-{mid}",
                    name=f"Long-Running Policy {idx}",
                    status="open",
                    created_at=now - timedelta(days=45),
                    max_movement_24h=chg,
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.20, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"NGO-{mid}",
                    name="Yes",
                    current_probability=float(Decimal("0.20") + chg),
                    probability_change_24h=chg,
                )
            )
        s.commit()

        # Even with batch size 11 (`_MOVERS_CANDIDATE_MIN = 11`), BIG-30 uses only 1 slot so all 11 return in 1 query.
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_FACTOR", 1)
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_MIN", 11)
        monkeypatch.setattr(futures_routes, "_MOVERS_POOL_MIN", 50)
        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            db = _SyncAsyncDB(s)
            res = await build_and_cache_movers(24, 11, db, None)
            assert [r["market_id"] for r in res["movers"]] == [8000] + list(range(8100, 8110))
            assert res["movers"][0]["outcome_id"] == 800000
            assert db.calls == 1


def test_one_row_per_group_id_collapses_group_and_preserves_shared_canonical_key():
    """#14183 LIVE 122 item 1: collapse same group_id only; preserve distinct group_ids sharing canonical_market_key."""
    # Collapse direction: same group_id across distinct markets (weekly ladder + single-rung + magnitude tie).
    spacex_ladder = _attach_outcomes(
        mid=9101,
        market_name="What will SpaceX hit Week of Dec 7?",
        source="polymarket",
        group_id="polymarket:spacex-week",
        specs=[(910101, "Yes", 0.68, 0.18, 0.50)],
    )
    spacex_down_rung = _attach_outcomes(
        mid=9102,
        market_name="Will SpaceX hit (LOW) $135?",
        source="polymarket",
        group_id="polymarket:spacex-week",
        specs=[(910201, "Yes", 0.28, -0.42, 0.70)],
    )
    spacex_up_tie = _attach_outcomes(
        mid=9103,
        market_name="Will SpaceX hit (HIGH) $195?",
        source="polymarket",
        group_id="polymarket:spacex-week",
        specs=[(910301, "Yes", 0.72, 0.42, 0.30)],
    )

    # Keep direction (a): unrelated non-game markets with distinct group_ids sharing one canonical_market_key BOTH stay.
    futures_a = _attach_outcomes(
        mid=9201,
        market_name="2027 World Series: Dodgers vs Yankees",
        source="kalshi",
        group_id="kalshi:KXWS-27",
        canonical_market_key="baseball:MLB:futures:2027",
        specs=[(920101, "Dodgers", 0.62, 0.35, 0.27)],
    )
    futures_b = _attach_outcomes(
        mid=9202,
        market_name="2027 ALCS Champion",
        source="polymarket",
        group_id="polymarket:9901",
        canonical_market_key="baseball:MLB:futures:2027",
        specs=[(920201, "Yankees", 0.25, -0.22, 0.47)],
    )

    # Keep direction (b): distinct group_id + unkeyed/blank group_id markets are all preserved.
    silver = _attach_outcomes(
        mid=9301,
        market_name="Will Silver hit $38?",
        source="kalshi",
        group_id="kalshi:KXSLV",
        canonical_market_key="commodities:SILVER:price:2026",
        specs=[(930101, "Yes", 0.55, 0.28, 0.27)],
    )
    unkeyed_a = _attach_outcomes(
        mid=9401,
        market_name="Unkeyed Politics Market A",
        source="kalshi",
        group_id=None,
        canonical_market_key="politics::prediction:2026",
        specs=[(940101, "Yes", 0.51, 0.15, 0.36)],
    )
    unkeyed_b = _attach_outcomes(
        mid=9402,
        market_name="Unkeyed Politics Market B",
        source="polymarket",
        group_id="   ",
        canonical_market_key="politics::prediction:2026",
        specs=[(940201, "Yes", 0.49, -0.12, 0.61)],
    )

    payload = _movers_payload(
        spacex_ladder
        + spacex_down_rung
        + spacex_up_tie
        + futures_a
        + futures_b
        + silver
        + unkeyed_a
        + unkeyed_b,
        24,
    )
    # 9103 (+42pp beats -42pp tie inside polymarket:spacex-week);
    # 9201 (+35pp), 9301 (+28pp), 9202 (-22pp), 9401 (+15pp), and 9402 (-12pp) all stay.
    assert [row["market_id"] for row in payload["movers"]] == [9103, 9201, 9301, 9202, 9401, 9402]
    assert [row["probability_change_24h"] for row in payload["movers"]] == pytest.approx(
        [0.42, 0.35, 0.28, -0.22, 0.15, -0.12]
    )


@pytest.mark.asyncio
async def test_build_and_cache_movers_refills_when_underlying_dedup_collapses_batch(monkeypatch):
    """If one underlying fills batch 1, build_and_cache_movers fetches batch 2 to reach limit."""
    from sqlalchemy.orm import Session
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.routes import futures as futures_routes

    eng = _build_call111_sqlite_engine()
    now = datetime.now(timezone.utc)
    stamp_iso = (now - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess
            self.calls = 0

        async def execute(self, query):
            self.calls += 1
            return self._sess.execute(query)

    with Session(eng) as s:
        # Three markets in batch 1 sharing the same group_id (0.70, 0.65, 0.60).
        for idx, chg in enumerate((Decimal("0.70"), Decimal("-0.65"), Decimal("0.60"))):
            mid = 9700 + idx
            s.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"SPX-{idx}",
                    name=f"SpaceX rung {idx}",
                    status="open",
                    group_id="polymarket:spacex-shared",
                    created_at=now - timedelta(days=30),
                    max_movement_24h=abs(chg),
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.50, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"SPXO-{idx}",
                    name="Yes",
                    current_probability=float(Decimal("0.50") + chg if chg > 0 else Decimal("0.80") + chg),
                    probability_change_24h=chg,
                )
            )
            if chg < 0:
                s.get(FuturesMarket, mid).market_metadata = {
                    DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.80, stamp_iso]}
                }

        # Distinct follow-up markets ranked after batch 1 (0.45, 0.40).
        for idx, (mid, gid, chg) in enumerate(
            (
                (9710, "kalshi:KXNVDA", Decimal("0.45")),
                (9711, "kalshi:KXAAPL", Decimal("0.40")),
            )
        ):
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"STK-{idx}",
                    name=f"Distinct Stock {idx}",
                    status="open",
                    group_id=gid,
                    canonical_market_key=f"finance:STK{idx}:price:2026",
                    created_at=now - timedelta(days=30),
                    max_movement_24h=chg,
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.20, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"STKO-{idx}",
                    name="Yes",
                    current_probability=float(Decimal("0.20") + chg),
                    probability_change_24h=chg,
                )
            )
        s.commit()

        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_FACTOR", 1)
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_MIN", 3)
        monkeypatch.setattr(futures_routes, "_MOVERS_POOL_MIN", 50)
        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            db = _SyncAsyncDB(s)
            res = await build_and_cache_movers(24, 3, db, None)
            assert [r["market_id"] for r in res["movers"]] == [9700, 9710, 9711]
            assert db.calls == 2
