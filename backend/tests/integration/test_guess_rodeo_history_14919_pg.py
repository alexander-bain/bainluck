"""#14919 (Decision 673) — real-Postgres verification for ``guess_rodeo_history``.

Proves against real PostgreSQL:
  1. Empty ``outcome_ids`` runs zero SQL queries.
  2. Query count is bounded (<= 7 standalone, <= 5 with ``withheld_ids_by_market``)
     whether 1 outcome/1 market or 24 outcomes/12 markets are requested.
  3. 30-day (25-35d) window selection picks closest to ``now - 30d`` with
     earlier-timestamp tiebreak, and refuses points outside 25-35d while
     still populating ``chart_points`` inside ``chart_days``.
  4. Whole-percent calculation matches the market page's exact pipeline:
     per-book de-vig + #23 squeeze + largest-remainder allocation summing to
     100 on mutually-exclusive fields, and half-up rounding on non-exclusive
     boards (e.g. ``0.565 -> 57``, never banker's ``round()`` ``56``).
  5. Pre-window straddling folded keeper rows (``reading_count > 1``,
     ``valid_until >= window_start``) complete the 30-day field, and
     empty-book midpoints (``0.01 / 0.96 -> 0.485``) are refused.
  6. Reveal chart points compact cleanly via ``compact_series`` (no smoothing),
     preserve endpoints and the 30-day anchor, and feed
     ``guess_rodeo_card_kinds.compute_then_and_now`` directly with identical
     percent and timestamp.
  7. Boards with a leg refused by a DB-reading arm (``withheld_price_outcome_ids_for_markets``)
     agree identically between ``load_rodeo_outcome_history`` (both ``then_percent``
     and ``chart_points[-1]``) and ``_market_route_outcome_percents`` (``omit_over_sum_cap``
     + un-squeezed ``field_complete=False`` parity).
  8. Loading a ``FuturesMarket`` into ``db`` beforehand never mutates the
     caller's loaded ``market.outcomes`` list.
  9. If ``withheld_price_outcome_ids_for_markets`` raises for one market, that
     market gets no history (``then_percent is None``, ``chart_points == []``)
     plus a warning naming its ``market_id``, while healthy sibling markets stay
     intact.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run #14919 real-Postgres rodeo history "
            "verification (CI job: database-integration / isolated)"
        ),
    ),
]

_TABLES = (
    "sports",
    "venues",
    "teams",
    "events",
    "futures_markets",
    "futures_outcomes",
    "futures_odds_snapshots",
)

_NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
_MID_BASE = 914_919_000


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    from app.utils import guess_rodeo_card_kinds as _rodeo_kinds_mod
    from app.utils import guess_rodeo_history as _history_mod

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return _NOW.astimezone(tz) if tz is not None else _NOW.replace(tzinfo=None)

    monkeypatch.setattr(_history_mod, "datetime", _FrozenDatetime)
    monkeypatch.setattr(_rodeo_kinds_mod, "datetime", _FrozenDatetime)


async def _ensure_schema(engine) -> None:
    import app.models.models  # noqa: F401
    from app.services.database import Base

    tables = [Base.metadata.tables[name] for name in _TABLES]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables, checkfirst=True)


async def _cleanup_markets(maker, market_ids: list[int]) -> None:
    if not market_ids:
        return
    async with maker() as db:
        await db.execute(
            text(
                """
                DELETE FROM futures_odds_snapshots
                WHERE outcome_id IN (
                    SELECT id FROM futures_outcomes WHERE market_id = ANY(:mids)
                )
                """
            ),
            {"mids": market_ids},
        )
        await db.execute(
            text("DELETE FROM futures_outcomes WHERE market_id = ANY(:mids)"),
            {"mids": market_ids},
        )
        await db.execute(
            text("DELETE FROM futures_markets WHERE id = ANY(:mids)"),
            {"mids": market_ids},
        )
        await db.commit()


def _attach_query_counter(engine) -> list[str]:
    sql_log: list[str] = []

    def _on_before(conn, cursor, statement, parameters, context, executemany):
        sql_log.append(statement.strip())

    event.listen(engine.sync_engine, "before_cursor_execute", _on_before)
    return sql_log


async def test_empty_outcome_list_runs_zero_queries():
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    sql_log = _attach_query_counter(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as db:
            sql_log.clear()
            out = await load_rodeo_outcome_history(db, [], now_utc=_NOW)
            assert out == {}
            assert sql_log == []
    finally:
        await engine.dispose()


async def test_bounded_query_count_independent_of_outcome_and_market_count():
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mids = [_MID_BASE + i for i in range(12)]
    await _cleanup_markets(maker, mids)

    requested_many: list[int] = []
    try:
        async with maker() as db:
            for i, mid in enumerate(mids):
                db.add(
                    FuturesMarket(
                        id=mid,
                        source="kalshi",
                        external_id=f"KXTEST-HIST-{mid}",
                        name=f"Bounded query test market {i}",
                        mutually_exclusive=True,
                        status="open",
                    )
                )
            await db.flush()

            for i, mid in enumerate(mids):
                o1 = FuturesOutcome(
                    id=_MID_BASE + 100 + i * 3 + 1,
                    market_id=mid,
                    external_id=f"KX-O-{mid}-1",
                    name=f"Alpha {i}",
                    current_probability=0.45,
                    current_yes_bid=0.44,
                    current_yes_ask=0.46,
                    last_updated=_NOW - timedelta(minutes=10),
                )
                o2 = FuturesOutcome(
                    id=_MID_BASE + 100 + i * 3 + 2,
                    market_id=mid,
                    external_id=f"KX-O-{mid}-2",
                    name=f"Beta {i}",
                    current_probability=0.35,
                    current_yes_bid=0.34,
                    current_yes_ask=0.36,
                    last_updated=_NOW - timedelta(minutes=10),
                )
                o3 = FuturesOutcome(
                    id=_MID_BASE + 100 + i * 3 + 3,
                    market_id=mid,
                    external_id=f"KX-O-{mid}-3",
                    name=f"Gamma {i}",
                    current_probability=0.20,
                    current_yes_bid=0.19,
                    current_yes_ask=0.21,
                    last_updated=_NOW - timedelta(minutes=10),
                )
                db.add_all([o1, o2, o3])
                requested_many.extend([o1.id, o2.id])
            await db.flush()

            for i, mid in enumerate(mids):
                for slot, probs in ((30, (0.30, 0.40, 0.30)), (1, (0.45, 0.35, 0.20))):
                    ts = _NOW - timedelta(days=slot)
                    for idx, prob in enumerate(probs, start=1):
                        db.add(
                            FuturesOddsSnapshot(
                                outcome_id=_MID_BASE + 100 + i * 3 + idx,
                                bookmaker="kalshi",
                                probability=prob,
                                yes_bid=round(prob - 0.01, 4),
                                yes_ask=round(prob + 0.01, 4),
                                last_price=prob,
                                captured_at=ts,
                            )
                        )
            await db.commit()

        sql_log = _attach_query_counter(engine)
        async with maker() as db:
            sql_log.clear()
            one_res = await load_rodeo_outcome_history(
                db, [requested_many[0]], now_utc=_NOW
            )
            assert requested_many[0] in one_res
            one_queries = len(sql_log)

            sql_log.clear()
            many_res = await load_rodeo_outcome_history(
                db, requested_many, now_utc=_NOW
            )
            many_queries = len(sql_log)

            sql_log.clear()
            precomputed_res = await load_rodeo_outcome_history(
                db,
                requested_many,
                now_utc=_NOW,
                withheld_ids_by_market={mid: () for mid in mids},
            )
            precomputed_queries = len(sql_log)

        assert 1 <= one_queries <= 7
        assert 1 <= many_queries <= 7
        assert many_queries == one_queries
        assert 1 <= precomputed_queries <= 5
        assert set(many_res.keys()) == set(requested_many)
        assert precomputed_res == many_res
        for oid in requested_many:
            assert many_res[oid]["then_percent"] in (30, 40)
            assert len(many_res[oid]["chart_points"]) == 2
    finally:
        await _cleanup_markets(maker, mids)
        await engine.dispose()


async def test_then_and_now_window_selection_tiebreak_and_refusal():
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid_closest = _MID_BASE + 20
    mid_tie = _MID_BASE + 21
    mid_out = _MID_BASE + 22
    mids = [mid_closest, mid_tie, mid_out]
    await _cleanup_markets(maker, mids)

    try:
        oid_closest = _MID_BASE + 2001
        oid_tie = _MID_BASE + 2002
        oid_out = _MID_BASE + 2003
        async with maker() as db:
            for mid, oid, name in (
                (mid_closest, oid_closest, "Closest in 25-35d"),
                (mid_tie, oid_tie, "Tiebreak 32d vs 28d"),
                (mid_out, oid_out, "Outside 25-35d window"),
            ):
                db.add(
                    FuturesMarket(
                        id=mid,
                        source="polymarket",
                        external_id=f"PM-WIN-{mid}",
                        name=name,
                        mutually_exclusive=False,
                        status="open",
                    )
                )
                await db.flush()
                db.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=mid,
                        external_id=f"PM-OUT-{oid}",
                        name="Yes",
                        current_probability=0.60,
                        last_updated=_NOW - timedelta(minutes=5),
                    )
                )
            await db.flush()

            # 1) Closest wins over 32d, 36d, 24d -> 29d (28%)
            for days_ago, prob in ((36, 0.11), (32, 0.22), (29, 0.28), (24, 0.50)):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid_closest,
                        bookmaker="polymarket",
                        probability=prob,
                        captured_at=_NOW - timedelta(days=days_ago),
                    )
                )

            # 2) Equal distance (+-2d from 30d: 32d vs 28d) tie-breaks to earlier (32d -> 19%)
            for days_ago, prob in ((32, 0.19), (28, 0.41), (1, 0.60)):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid_tie,
                        bookmaker="polymarket",
                        probability=prob,
                        captured_at=_NOW - timedelta(days=days_ago),
                    )
                )

            # 3) Only 36d (too old) and 24d (too recent) -> then_* None, 24d still charted
            for days_ago, prob in ((36, 0.15), (24, 0.52), (1, 0.60)):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid_out,
                        bookmaker="polymarket",
                        probability=prob,
                        captured_at=_NOW - timedelta(days=days_ago),
                    )
                )
            await db.commit()

        async with maker() as db:
            res = await load_rodeo_outcome_history(
                db, [oid_closest, oid_tie, oid_out], now_utc=_NOW
            )

        assert res[oid_closest]["then_percent"] == 28
        assert res[oid_closest]["then_at"] == (_NOW - timedelta(days=29)).isoformat()
        assert res[oid_tie]["then_percent"] == 19
        assert res[oid_tie]["then_at"] == (_NOW - timedelta(days=32)).isoformat()
        assert res[oid_out]["then_percent"] is None
        assert res[oid_out]["then_at"] is None
        assert res[oid_out]["then_probability"] is None
        chart_ts_out = [pt["timestamp"] for pt in res[oid_out]["chart_points"]]
        assert (_NOW - timedelta(days=24)).isoformat() in chart_ts_out
        assert (_NOW - timedelta(days=36)).isoformat() not in chart_ts_out
    finally:
        await _cleanup_markets(maker, mids)
        await engine.dispose()


async def test_market_page_whole_percent_parity_devig_squeeze_and_non_exclusive_half_up():
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.routes.futures import _format_market_detail
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid_me = _MID_BASE + 30
    mid_non_me = _MID_BASE + 31
    mids = [mid_me, mid_non_me]
    await _cleanup_markets(maker, mids)

    try:
        oids_me = [_MID_BASE + 3001, _MID_BASE + 3002, _MID_BASE + 3003]
        oid_non_me = _MID_BASE + 3010
        ts_30d = _NOW - timedelta(days=30)

        async with maker() as db:
            m_me = FuturesMarket(
                id=mid_me,
                source="odds_api",
                external_id=f"OA-ME-{mid_me}",
                name="3-way sportsbook winner board",
                mutually_exclusive=True,
                status="open",
            )
            db.add(m_me)
            db.add(
                FuturesMarket(
                    id=mid_non_me,
                    source="polymarket",
                    external_id=f"PM-NONME-{mid_non_me}",
                    name="Non-exclusive boundary market",
                    mutually_exclusive=False,
                    status="open",
                )
            )
            await db.flush()

            # Vigged 2-book quotes: draftkings (0.72, 0.36, 0.12 -> sum 1.20 -> 0.60, 0.30, 0.10)
            # fanduel (0.78, 0.26, 0.26 -> sum 1.30 -> 0.60, 0.20, 0.20)
            # De-vigged consensus mean = (0.60, 0.25, 0.15)
            # Non-uniform fractions: (0.455, 0.345, 0.200) total 1.000 ->
            # test largest remainder parity with _format_market_detail!
            # Use raw vigged DraftKings (0.546, 0.414, 0.240; sum=1.20 -> 0.455, 0.345, 0.200)
            me_outcomes = [
                FuturesOutcome(
                    id=oids_me[0],
                    market_id=mid_me,
                    external_id="OA-A",
                    name="Team Alpha",
                    current_probability=0.455,
                    last_updated=_NOW - timedelta(minutes=5),
                ),
                FuturesOutcome(
                    id=oids_me[1],
                    market_id=mid_me,
                    external_id="OA-B",
                    name="Team Beta",
                    current_probability=0.345,
                    last_updated=_NOW - timedelta(minutes=5),
                ),
                FuturesOutcome(
                    id=oids_me[2],
                    market_id=mid_me,
                    external_id="OA-C",
                    name="Team Gamma",
                    current_probability=0.200,
                    last_updated=_NOW - timedelta(minutes=5),
                ),
            ]
            db.add_all(me_outcomes)
            db.add(
                FuturesOutcome(
                    id=oid_non_me,
                    market_id=mid_non_me,
                    external_id="PM-HALF-1",
                    name="Yes",
                    current_probability=0.565,
                    last_updated=_NOW - timedelta(minutes=5),
                )
            )
            await db.flush()

            # Insert vigged DraftKings + FanDuel at ts_30d matching (0.455, 0.345, 0.200) after devig
            # DraftKings sum 1.20 -> (0.546, 0.414, 0.240) -> (0.455, 0.345, 0.200)
            # FanDuel sum 1.30 -> (0.5915, 0.4485, 0.2600) -> (0.455, 0.345, 0.200)
            for oid, dk_p, fd_p in zip(
                oids_me,
                (0.5460, 0.4140, 0.2400),
                (0.5915, 0.4485, 0.2600),
            ):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid,
                        bookmaker="draftkings",
                        probability=dk_p,
                        captured_at=ts_30d,
                    )
                )
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid,
                        bookmaker="fanduel",
                        probability=fd_p,
                        captured_at=ts_30d,
                    )
                )

            # Non-exclusive .565 half-up -> 57 (Python round(56.5) would give 56!)
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_non_me,
                    bookmaker="polymarket",
                    probability=0.565,
                    captured_at=ts_30d,
                )
            )
            await db.commit()

        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        # Verify against market page detail formatter
        async with maker() as db:
            loaded_me = await db.scalar(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes), selectinload(FuturesMarket.sport))
                .where(FuturesMarket.id == mid_me)
            )
            assert loaded_me is not None
            detail = _format_market_detail(loaded_me, fleet_newest_observation=_NOW)
        detail_rps = {
            int(row["id"]): int(row["rendered_percent"]) for row in detail["outcomes"]
        }

        async with maker() as db:
            # Query ONLY the first and third outcome — helper must still load Beta (oids_me[1])
            # so de-vig and largest-remainder allocation see the complete 3-way board!
            res = await load_rodeo_outcome_history(
                db, [oids_me[0], oids_me[2], oid_non_me], now_utc=_NOW
            )

        assert res[oids_me[0]]["then_percent"] == detail_rps[oids_me[0]]
        assert res[oids_me[2]]["then_percent"] == detail_rps[oids_me[2]]
        # Team Alpha (45.5) precedes Team Beta (34.5) alphabetically on tie -> Alpha 46, Gamma 20
        assert res[oids_me[0]]["then_percent"] == 46
        assert res[oids_me[2]]["then_percent"] == 20
        assert res[oid_non_me]["then_percent"] == 57
    finally:
        await _cleanup_markets(maker, mids)
        await engine.dispose()


async def test_straddling_folded_row_expansion_and_unsupported_midpoint_refusal():
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid_folded = _MID_BASE + 40
    mid_empty = _MID_BASE + 41
    mids = [mid_folded, mid_empty]
    await _cleanup_markets(maker, mids)

    try:
        oid_fold_a = _MID_BASE + 4001
        oid_fold_b = _MID_BASE + 4002
        oid_empty = _MID_BASE + 4010

        async with maker() as db:
            db.add(
                FuturesMarket(
                    id=mid_folded,
                    source="polymarket",
                    external_id=f"PM-FOLD-{mid_folded}",
                    name="Folded straddling board",
                    mutually_exclusive=True,
                    status="open",
                )
            )
            db.add(
                FuturesMarket(
                    id=mid_empty,
                    source="polymarket",
                    external_id=f"PM-EMPTY-{mid_empty}",
                    name="Empty book midpoint board",
                    mutually_exclusive=False,
                    status="open",
                )
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=oid_fold_a,
                        market_id=mid_folded,
                        external_id="PM-FA",
                        name="Contender A",
                        current_probability=0.65,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                    FuturesOutcome(
                        id=oid_fold_b,
                        market_id=mid_folded,
                        external_id="PM-FB",
                        name="Contender B",
                        current_probability=0.35,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                    FuturesOutcome(
                        id=oid_empty,
                        market_id=mid_empty,
                        external_id="PM-EB",
                        name="No bid Yes",
                        current_probability=0.485,
                        current_yes_bid=0.01,
                        current_yes_ask=0.96,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                ]
            )
            await db.flush()

            # Pre-window straddling folded keeper from now-45d to now-27d (30d is inside!)
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_fold_a,
                    bookmaker="polymarket",
                    probability=0.64,
                    captured_at=_NOW - timedelta(days=45),
                    valid_until=_NOW - timedelta(days=27),
                    reading_count=20,
                )
            )
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_fold_b,
                    bookmaker="polymarket",
                    probability=0.36,
                    captured_at=_NOW - timedelta(days=45),
                    valid_until=_NOW - timedelta(days=27),
                    reading_count=20,
                )
            )
            # Empty-book midpoint snapshot (0.01 / 0.96 -> 0.485) must be refused,
            # while real trade/tight snapshot at now-10d survives in chart_points.
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_empty,
                    bookmaker="polymarket",
                    probability=0.485,
                    yes_bid=0.01,
                    yes_ask=0.96,
                    last_price=None,
                    captured_at=_NOW - timedelta(days=30),
                )
            )
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_empty,
                    bookmaker="polymarket",
                    probability=0.21,
                    yes_bid=0.20,
                    yes_ask=0.22,
                    last_price=0.21,
                    captured_at=_NOW - timedelta(days=10),
                )
            )
            await db.commit()

        async with maker() as db:
            res = await load_rodeo_outcome_history(
                db, [oid_fold_a, oid_empty], now_utc=_NOW
            )

        assert res[oid_fold_a]["then_percent"] == 64
        assert res[oid_fold_a]["then_at"] is not None
        then_dt = datetime.fromisoformat(res[oid_fold_a]["then_at"])
        assert (_NOW - timedelta(days=35)) <= then_dt <= (_NOW - timedelta(days=25))

        assert res[oid_empty]["then_percent"] is None
        assert res[oid_empty]["then_at"] is None
        assert [pt["rendered_percent"] for pt in res[oid_empty]["chart_points"]] == [21]
    finally:
        await _cleanup_markets(maker, mids)
        await engine.dispose()


async def test_reveal_chart_compaction_preserves_then_point_and_feeds_compute_then_and_now():
    from types import SimpleNamespace

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.guess_rodeo_card_kinds import compute_then_and_now
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid_dense = _MID_BASE + 50
    mids = [mid_dense]
    await _cleanup_markets(maker, mids)

    try:
        oid_dense = _MID_BASE + 5001
        oid_dense_no = _MID_BASE + 5002
        async with maker() as db:
            db.add(
                FuturesMarket(
                    id=mid_dense,
                    source="polymarket",
                    external_id=f"PM-DENSE-{mid_dense}",
                    name="Dense reveal chart board",
                    mutually_exclusive=True,
                    status="open",
                )
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=oid_dense,
                        market_id=mid_dense,
                        external_id="PM-D-1",
                        name="Yes",
                        current_probability=0.72,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                    FuturesOutcome(
                        id=oid_dense_no,
                        market_id=mid_dense,
                        external_id="PM-D-2",
                        name="No",
                        current_probability=0.28,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                ]
            )
            await db.flush()

            # 140 6-hour buckets across 35 days with small oscillations; 30d sits flat at 0.29
            # between neighbors so compaction must explicitly keep the 30d anchor.
            for step in range(140):
                ts = _NOW - timedelta(days=35) + timedelta(hours=step * 6)
                days_ago = (_NOW - ts).total_seconds() / 86400.0
                if 29.0 <= days_ago <= 31.0:
                    prob = 0.29
                elif step == 139:
                    prob = 0.72
                else:
                    prob = round(0.25 + (step / 140.0) * 0.45 + ((step % 5) - 2) * 0.015, 4)
                db.add_all(
                    [
                        FuturesOddsSnapshot(
                            outcome_id=oid_dense,
                            bookmaker="polymarket",
                            probability=prob,
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_dense_no,
                            bookmaker="polymarket",
                            probability=round(1.0 - prob, 4),
                            captured_at=ts,
                        ),
                    ]
                )
            await db.commit()

        async with maker() as db:
            res = await load_rodeo_outcome_history(
                db, [oid_dense], now_utc=_NOW, chart_max_points=24
            )

        entry = res[oid_dense]
        chart = entry["chart_points"]
        assert 3 <= len(chart) <= 24
        assert entry["then_percent"] == 29
        assert entry["then_at"] is not None
        assert any(pt["timestamp"] == entry["then_at"] for pt in chart)
        # First and last points kept strictly in chronological order without smoothing
        timestamps = [datetime.fromisoformat(pt["timestamp"]) for pt in chart]
        assert timestamps == sorted(timestamps)
        assert chart[0]["timestamp"] == (_NOW - timedelta(days=35)).isoformat()
        assert chart[-1]["rendered_percent"] == 72

        # Direct compatibility with Atlas's compute_then_and_now
        fake_market = SimpleNamespace(
            status="open",
            mutually_exclusive=True,
            name="Dense reveal chart board",
            outcomes=[
                SimpleNamespace(id=oid_dense, name="Yes", rendered_percent=72, probability=0.72),
                SimpleNamespace(id=oid_dense_no, name="No", rendered_percent=28, probability=0.28),
            ],
        )
        now_rp, ctx_line, chosen_dt = compute_then_and_now(
            fake_market, oid_dense, chart, now=_NOW
        )
        assert now_rp == 72
        assert ctx_line == "It was 29% a month ago."
        assert chosen_dt.isoformat() == entry["then_at"]
    finally:
        await _cleanup_markets(maker, mids)
        await engine.dispose()


async def test_reading_arm_withheld_leg_matches_market_route_and_then_scale():
    """Fable #14958 Finding 1: a leg withheld by a DB-reading arm keeps both
    ``then_percent`` and ``chart_points[-1]`` on the market route's un-squeezed
    scale instead of inventing a false move (e.g. 31% then -> 40% now).
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.routes.futures import _format_market_detail
    from app.utils.futures_price_screen import (
        free_per_leg_withheld_outcome_ids,
        withheld_price_outcome_ids_for_markets,
    )
    from app.utils.graded_card import rendered_percent as whole_rendered_percent
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid = _MID_BASE + 60
    await _cleanup_markets(maker, [mid])

    try:
        oid_alpha = _MID_BASE + 6001
        oid_beta = _MID_BASE + 6002
        oid_refuted = _MID_BASE + 6003
        ts_30d = _NOW - timedelta(days=30)
        ts_now = _NOW - timedelta(minutes=10)

        async with maker() as db:
            db.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"PM-READARM-{mid}",
                    name="Board with midpoint refuted by latest trade",
                    mutually_exclusive=True,
                    status="open",
                )
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=oid_alpha,
                        market_id=mid,
                        external_id="PM-RA-A",
                        name="Alpha",
                        current_probability=0.40,
                        current_yes_bid=0.39,
                        current_yes_ask=0.41,
                        last_updated=ts_now,
                    ),
                    FuturesOutcome(
                        id=oid_beta,
                        market_id=mid,
                        external_id="PM-RA-B",
                        name="Beta",
                        current_probability=0.40,
                        current_yes_bid=0.39,
                        current_yes_ask=0.41,
                        last_updated=ts_now,
                    ),
                    # Spread 0.60 (< EMPTY_BOOK_MIN_SPREAD) passes free_per_leg checks,
                    # so ONLY the DB trade read (last_price=0.02 != 0.50) withholds it.
                    FuturesOutcome(
                        id=oid_refuted,
                        market_id=mid,
                        external_id="PM-RA-C",
                        name="Gamma",
                        current_probability=0.50,
                        current_yes_bid=0.20,
                        current_yes_ask=0.80,
                        last_updated=ts_now,
                    ),
                ]
            )
            await db.flush()

            # Same probabilities at ts_30d and ts_now (zero movement: 40% then, 40% now).
            # Note ts_30d carries a tight book for Gamma so per-row point filtering alone
            # would not withhold ts_30d — only the full page withheld set keeps ts_30d raw.
            for ts, gamma_bid, gamma_ask, gamma_trade in (
                (ts_30d, 0.49, 0.51, 0.50),
                (ts_now, 0.20, 0.80, 0.02),
            ):
                db.add_all(
                    [
                        FuturesOddsSnapshot(
                            outcome_id=oid_alpha,
                            bookmaker="polymarket",
                            probability=0.40,
                            yes_bid=0.39,
                            yes_ask=0.41,
                            last_price=0.40,
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_beta,
                            bookmaker="polymarket",
                            probability=0.40,
                            yes_bid=0.39,
                            yes_ask=0.41,
                            last_price=0.40,
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_refuted,
                            bookmaker="polymarket",
                            probability=0.50,
                            yes_bid=gamma_bid,
                            yes_ask=gamma_ask,
                            last_price=gamma_trade,
                            captured_at=ts,
                        ),
                    ]
                )
            await db.commit()

        async with maker() as db:
            loaded_market = await db.scalar(
                select(FuturesMarket)
                .options(
                    selectinload(FuturesMarket.outcomes),
                    selectinload(FuturesMarket.sport),
                )
                .where(FuturesMarket.id == mid)
            )
            assert loaded_market is not None
            # Confirm our fixture truly depends on the DB-reading arm, not free checks.
            assert oid_refuted not in free_per_leg_withheld_outcome_ids(loaded_market)
            page_withheld = (
                await withheld_price_outcome_ids_for_markets(db, [loaded_market])
            )[mid]
            assert oid_refuted in page_withheld

            detail = _format_market_detail(
                loaded_market,
                unsupported_price_outcome_ids=page_withheld,
                fleet_newest_observation=_NOW,
            )
            detail_by_id = {int(r["id"]): r for r in detail["outcomes"]}
            assert detail_by_id[oid_refuted]["probability"] is None
            page_prob = detail_by_id[oid_alpha]["probability"]
            assert page_prob is not None
            page_whole_pct = whole_rendered_percent(page_prob)
            assert page_whole_pct == 40

            hist = await load_rodeo_outcome_history(db, [oid_alpha], now_utc=_NOW)

        entry = hist[oid_alpha]
        assert entry["chart_points"][-1]["probability"] == round(float(page_prob), 6)
        assert entry["chart_points"][-1]["rendered_percent"] == page_whole_pct
        assert entry["then_percent"] == page_whole_pct
        assert entry["then_percent"] == 40
    finally:
        await _cleanup_markets(maker, [mid])
        await engine.dispose()


async def test_caller_loaded_market_outcomes_not_mutated_in_session():
    """Fable #14958 Finding 2: caller-held ``FuturesMarket.outcomes`` is preserved."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid = _MID_BASE + 70
    await _cleanup_markets(maker, [mid])

    try:
        oid_real = _MID_BASE + 7001
        oid_placeholder = _MID_BASE + 7002
        async with maker() as db:
            db.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"PM-NOMUT-{mid}",
                    name="Session immutability test board",
                    mutually_exclusive=True,
                    status="open",
                )
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=oid_real,
                        market_id=mid,
                        external_id="PM-NM-1",
                        name="Contender One",
                        current_probability=0.55,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                    FuturesOutcome(
                        id=oid_placeholder,
                        market_id=mid,
                        external_id="PM-NM-2",
                        name="Team C",
                        current_probability=0.45,
                        last_updated=_NOW - timedelta(minutes=5),
                    ),
                ]
            )
            await db.flush()
            db.add(
                FuturesOddsSnapshot(
                    outcome_id=oid_real,
                    bookmaker="polymarket",
                    probability=0.50,
                    captured_at=_NOW - timedelta(days=30),
                )
            )
            await db.commit()

        async with maker() as db:
            caller_market = await db.scalar(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id == mid)
            )
            assert caller_market is not None
            before_ids = [int(o.id) for o in caller_market.outcomes]
            assert before_ids == [oid_real, oid_placeholder]

            res = await load_rodeo_outcome_history(db, [oid_real], now_utc=_NOW)
            after_ids = [int(o.id) for o in caller_market.outcomes]

        assert res[oid_real]["then_percent"] == 50
        assert after_ids == before_ids
    finally:
        await _cleanup_markets(maker, [mid])
        await engine.dispose()


async def test_withheld_screen_error_omits_failed_market_history_and_warns(
    monkeypatch, caplog
):
    """If the withheld screen raises for one market, omit its history and warn."""
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils import futures_price_screen as _screen_mod
    from app.utils.guess_rodeo_history import load_rodeo_outcome_history

    engine = create_async_engine(DB_URL)
    await _ensure_schema(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    mid_good = _MID_BASE + 80
    mid_bad = _MID_BASE + 81
    await _cleanup_markets(maker, [mid_good, mid_bad])

    try:
        oid_good = _MID_BASE + 8001
        oid_good_other = _MID_BASE + 8002
        oid_bad = _MID_BASE + 8101
        oid_bad_other = _MID_BASE + 8102
        ts_30d = _NOW - timedelta(days=30)
        ts_now = _NOW - timedelta(minutes=10)

        async with maker() as db:
            db.add_all(
                [
                    FuturesMarket(
                        id=mid_good,
                        source="polymarket",
                        external_id=f"PM-GOOD-{mid_good}",
                        name="Healthy withheld-screen market",
                        mutually_exclusive=True,
                        status="open",
                    ),
                    FuturesMarket(
                        id=mid_bad,
                        source="polymarket",
                        external_id=f"PM-BAD-{mid_bad}",
                        name="Broken withheld-screen market",
                        mutually_exclusive=True,
                        status="open",
                    ),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=oid_good,
                        market_id=mid_good,
                        external_id="PM-G-1",
                        name="Good A",
                        current_probability=0.60,
                        last_updated=ts_now,
                    ),
                    FuturesOutcome(
                        id=oid_good_other,
                        market_id=mid_good,
                        external_id="PM-G-2",
                        name="Good B",
                        current_probability=0.40,
                        last_updated=ts_now,
                    ),
                    FuturesOutcome(
                        id=oid_bad,
                        market_id=mid_bad,
                        external_id="PM-B-1",
                        name="Bad A",
                        current_probability=0.55,
                        last_updated=ts_now,
                    ),
                    FuturesOutcome(
                        id=oid_bad_other,
                        market_id=mid_bad,
                        external_id="PM-B-2",
                        name="Bad B",
                        current_probability=0.45,
                        last_updated=ts_now,
                    ),
                ]
            )
            await db.flush()
            for ts, p_good, p_bad in ((ts_30d, 0.35, 0.30), (ts_now, 0.60, 0.55)):
                db.add_all(
                    [
                        FuturesOddsSnapshot(
                            outcome_id=oid_good,
                            bookmaker="polymarket",
                            probability=p_good,
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_good_other,
                            bookmaker="polymarket",
                            probability=round(1.0 - p_good, 4),
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_bad,
                            bookmaker="polymarket",
                            probability=p_bad,
                            captured_at=ts,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=oid_bad_other,
                            bookmaker="polymarket",
                            probability=round(1.0 - p_bad, 4),
                            captured_at=ts,
                        ),
                    ]
                )
            await db.commit()

        real_unlocated = _screen_mod._unlocated_in_broken_field_outcome_ids

        def _boom_on_bad(market, ids):
            if int(market.id) == mid_bad:
                raise RuntimeError("boom on broken screen")
            return real_unlocated(market, ids)

        monkeypatch.setattr(
            _screen_mod, "_unlocated_in_broken_field_outcome_ids", _boom_on_bad
        )

        with caplog.at_level(logging.WARNING, logger="app.utils.guess_rodeo_history"):
            async with maker() as db:
                res = await load_rodeo_outcome_history(
                    db, [oid_good, oid_bad], now_utc=_NOW
                )

        assert res[oid_good]["then_percent"] == 35
        assert len(res[oid_good]["chart_points"]) >= 2

        assert res[oid_bad]["then_percent"] is None
        assert res[oid_bad]["then_at"] is None
        assert res[oid_bad]["then_probability"] is None
        assert res[oid_bad]["chart_points"] == []

        history_warnings = [
            rec.getMessage()
            for rec in caplog.records
            if rec.name == "app.utils.guess_rodeo_history"
            and rec.levelno == logging.WARNING
        ]
        assert len(history_warnings) == 1
        assert str(mid_bad) in history_warnings[0]
        assert str(mid_good) not in history_warnings[0]
    finally:
        await _cleanup_markets(maker, [mid_good, mid_bad])
        await engine.dispose()
