"""Real PostgreSQL 17 integration tests for #14164 chronological day-walk snapshot collapse."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
)
from app.tasks import redis_state, retention

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def set(self, key: str, value: str, **_kwargs) -> bool:
        self.store[key] = value
        return True


class _QueryCanceledError(Exception):
    def __init__(self, msg: str = "canceling statement due to statement timeout") -> None:
        super().__init__(msg)
        self.sqlstate = "57014"


def _make_pg_session_ctx(session_factory):
    @asynccontextmanager
    async def _pg_session(statement_timeout_ms: int | None = None):
        async with session_factory() as session:
            try:
                if statement_timeout_ms:
                    await session.execute(
                        retention.text(
                            f"SET LOCAL statement_timeout = {int(statement_timeout_ms)}"
                        )
                    )
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _pg_session


async def _setup_schema() -> tuple:
    engine = create_async_engine(DB_URL, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, session_factory


@pytest.mark.asyncio
@pytest.mark.skipif(not DB_URL, reason="requires SEARCH_TEST_DATABASE_URL (PostgreSQL 17)")
async def test_day_walk_folds_aged_runs_chronologically_and_is_idempotent(monkeypatch):
    engine, session_factory = await _setup_schema()
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(retention, "get_task_session", _make_pg_session_ctx(session_factory))

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    cutoff = now - timedelta(hours=48)
    day1_t0 = cutoff - timedelta(days=2)
    day1_t1 = day1_t0 + timedelta(minutes=10)
    day1_t2 = day1_t0 + timedelta(minutes=20)
    day1_t3 = day1_t0 + timedelta(minutes=30)
    day1_t4 = day1_t0 + timedelta(minutes=40)
    day2_t0 = cutoff - timedelta(hours=18)
    day2_t1 = day2_t0 + timedelta(minutes=15)
    fresh_t0 = cutoff + timedelta(hours=1)
    fresh_t1 = cutoff + timedelta(hours=2)

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-DAYWALK-14164",
                name="Day walk integration test",
            )
            seed.add(market)
            await seed.flush()

            outcome_a = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-A",
                name="Outcome A",
            )
            outcome_b = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-B",
                name="Outcome B",
            )
            seed.add_all([outcome_a, outcome_b])
            await seed.flush()

            # Insert out-of-order IDs vs captured_at on Outcome A so keeper must be earliest
            # captured_at (day1_t0), NOT smallest id.
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t2,
                        reading_count=2,
                        valid_until=day1_t2 + timedelta(minutes=5),
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t0,
                        reading_count=1,
                        valid_until=None,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t1,
                        reading_count=3,
                        valid_until=None,
                    ),
                    # Distinct value breaks the run.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=day1_t3,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=day1_t4,
                        reading_count=1,
                    ),
                    # Separate bookmaker stays independent on the same outcome.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="polymarket",
                        probability=0.400000,
                        captured_at=day1_t0,
                        reading_count=1,
                    ),
                    # Day 2 aged run on Outcome B.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_b.id,
                        bookmaker="kalshi",
                        probability=0.600000,
                        captured_at=day2_t0,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_b.id,
                        bookmaker="kalshi",
                        probability=0.600000,
                        captured_at=day2_t1,
                        reading_count=2,
                    ),
                    # Fresh rows >= cutoff must remain untouched even though identical.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=fresh_t0,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=fresh_t1,
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        # Pass 1: drain first 24 hours (`max_days=1.0`), leaving Day 2 untouched.
        out_day1 = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            max_days=1.0,
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_day1["terminal"] == "complete"
        assert out_day1["caught_up"] is False
        assert out_day1["rows_deleted"] == 3
        assert out_day1["keepers_updated"] == 2

        async with session_factory() as verify1:
            day2_rows = (
                await verify1.execute(
                    select(FuturesOddsSnapshot).where(
                        FuturesOddsSnapshot.outcome_id == outcome_b.id
                    )
                )
            ).scalars().all()
            assert len(day2_rows) == 2

        # Pass 2: resume from Redis cursor and drain through cutoff.
        out_day2 = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_day2["terminal"] == "complete"
        assert out_day2["resumed_from"] == "redis"
        assert out_day2["caught_up"] is True
        assert out_day2["rows_deleted"] == 1
        assert out_day2["keepers_updated"] == 1

        async with session_factory() as verify2:
            rows_a = (
                await verify2.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome_a.id)
                    .order_by(FuturesOddsSnapshot.bookmaker, FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            kalshi_a = [r for r in rows_a if r.bookmaker == "kalshi"]
            poly_a = [r for r in rows_a if r.bookmaker == "polymarket"]

            assert [float(r.probability) for r in kalshi_a] == [0.4, 0.45, 0.45, 0.45]
            assert kalshi_a[0].captured_at == day1_t0
            assert kalshi_a[0].reading_count == 6
            assert kalshi_a[0].valid_until == day1_t2 + timedelta(minutes=5)
            assert kalshi_a[1].captured_at == day1_t3
            assert kalshi_a[1].reading_count == 2
            assert kalshi_a[1].valid_until == day1_t4
            assert [r.captured_at for r in kalshi_a[2:]] == [fresh_t0, fresh_t1]

            assert len(poly_a) == 1
            assert poly_a[0].captured_at == day1_t0

            rows_b = (
                await verify2.execute(
                    select(FuturesOddsSnapshot).where(
                        FuturesOddsSnapshot.outcome_id == outcome_b.id
                    )
                )
            ).scalars().all()
            assert len(rows_b) == 1
            assert rows_b[0].captured_at == day2_t0
            assert rows_b[0].reading_count == 3
            assert rows_b[0].valid_until == day2_t1

        # Pass 3: second run over the same window is a strict no-op.
        out_noop = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_noop["terminal"] == "complete"
        assert out_noop["caught_up"] is True
        assert out_noop["rows_deleted"] == 0
        assert out_noop["keepers_updated"] == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.skipif(not DB_URL, reason="requires SEARCH_TEST_DATABASE_URL (PostgreSQL 17)")
async def test_day_walk_statement_timeout_rolls_back_bisects_and_commits_sub_slices(
    monkeypatch,
):
    engine, session_factory = await _setup_schema()
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(retention, "get_task_session", _make_pg_session_ctx(session_factory))

    win_start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    cutoff = win_start + timedelta(hours=1)

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = cutoff + timedelta(hours=48)
            return fixed if tz is None else fixed.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)

    real_collapse_window = retention._collapse_window_sql
    attempts: list[tuple[datetime, datetime]] = []

    async def _timeout_then_real(session, cfg, w_start, w_end):
        attempts.append((w_start, w_end))
        if (w_end - w_start) > timedelta(minutes=30):
            # Mutate within the transaction and then fail with 57014 so rollback must undo it.
            await session.execute(
                retention.text("DELETE FROM futures_odds_snapshots WHERE probability = 0.3")
            )
            raise _QueryCanceledError()
        return await real_collapse_window(session, cfg, w_start, w_end)

    monkeypatch.setattr(retention, "_collapse_window_sql", _timeout_then_real)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-TIMEOUT-14164",
                name="Day walk timeout rollback test",
            )
            seed.add(market)
            await seed.flush()
            outcome = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-T",
                name="Outcome T",
            )
            seed.add(outcome)
            await seed.flush()
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=5),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=15),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.500000,
                        captured_at=win_start + timedelta(minutes=35),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.500000,
                        captured_at=win_start + timedelta(minutes=45),
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        out = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=1.0,
            time_budget_seconds=60.0,
        )
        assert out["terminal"] == "complete"
        assert out["caught_up"] is True
        assert out["slices_bisected"] == 1
        assert out["slices_processed"] == 2
        assert out["rows_deleted"] == 2
        assert out["keepers_updated"] == 2
        assert attempts == [
            (win_start, cutoff),
            (win_start, win_start + timedelta(minutes=30)),
            (win_start + timedelta(minutes=30), cutoff),
        ]

        async with session_factory() as verify:
            rows = (
                await verify.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome.id)
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            assert [float(r.probability) for r in rows] == [0.3, 0.5]
            assert [r.reading_count for r in rows] == [2, 2]
            assert rows[0].valid_until == win_start + timedelta(minutes=15)
            assert rows[1].valid_until == win_start + timedelta(minutes=45)
    finally:
        await engine.dispose()
