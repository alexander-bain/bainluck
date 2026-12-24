"""The job that keeps season charts ready finishes every run (#14002).

It used to compare up to 400 stored charts with the live readings before any time budget was
looked at, so for a week every run was stopped with nothing built. These tests hold the order of
work and the budgets with a fake clock; nothing here waits.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select, update

from app.models.models import (
    FuturesChartCache,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
)
from app.services import futures_chart_cache as fcc
from tests.test_futures_chart_cache_14002 import _sqlite_session_maker

UTC = timezone.utc
NOW = datetime(2020, 5, 1, 12, 0, tzinfo=UTC)
TASK_STOPPED_AT_SECONDS = 240.0


class _OutOfTime(Exception):
    """What PostgreSQL raises when a statement passes its limit."""

    sqlstate = "57014"


class _Clock:
    def __init__(self) -> None:
        self.started = self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now

    @property
    def elapsed(self) -> float:
        return self.now - self.started


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, **_kw):
        self.store[key] = value
        return True

    def hgetall(self, _key):
        return {}


@pytest.fixture
def redis(monkeypatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: fake)
    monkeypatch.delenv(fcc.CHART_CACHE_ENABLED_ENV, raising=False)
    return fake


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(fcc, "time", SimpleNamespace(monotonic=fake.monotonic))
    return fake


def _ready_chart(market_id: int, *, last_read_at: datetime = NOW) -> FuturesChartCache:
    return FuturesChartCache(
        market_id=market_id,
        scope_key="market:h4320",
        schema_version=fcc.CHART_CACHE_SCHEMA_VERSION,
        market_fingerprint="made-up",
        window_cutoff=NOW - timedelta(hours=4320),
        fill_status="ready",
        fill_cursor_at=NOW,
        watermark_captured_at=NOW,
        tail_from=NOW,
        rows_zlib=fcc.encode_cached_rows_payload([], fold_sig=(1, 0, 1, 0, 0)),
        fold_sig_text="1,0,1,0,0",
        built_at=NOW,
        last_read_at=last_read_at,
        dirty=False,
    )


async def _seed_market(session, market_id: int) -> None:
    session.add_all(
        [
            FuturesMarket(
                id=market_id,
                source="kalshi",
                external_id=f"m-{market_id}",
                name="Made-up Cup winner",
                status="open",
                mutually_exclusive=True,
                volume=1000,
            ),
            FuturesOutcome(
                id=market_id * 10,
                market_id=market_id,
                external_id=f"o-{market_id}",
                name="Harbor City",
                current_probability=0.5,
                last_updated=NOW,
            ),
            *(
                FuturesOddsSnapshot(
                    id=market_id * 100 + step,
                    outcome_id=market_id * 10,
                    bookmaker="kalshi",
                    probability=0.4 + step / 100,
                    captured_at=NOW - timedelta(days=9 - step),
                    reading_count=1,
                )
                for step in range(4)
            ),
        ]
    )
    await session.commit()


def _record_work(monkeypatch, clock, *, build_s: float, compare_s: float) -> list[str]:
    """Twenty charts to build, and a comparison that uses up its limit every time."""
    log: list[str] = []

    async def _build(_db, _mid, _skey, **_kw):
        log.append("build")
        clock.now += build_s
        return {
            "terminal": "complete",
            "slices_completed": 1,
            "db_statement_seconds": 1.0,
        }

    async def _compare(_db, **_kw):
        log.append("compare")
        clock.now += compare_s
        raise _OutOfTime("canceling statement due to statement timeout")

    monkeypatch.setattr(fcc, "fill_futures_chart_cache_scope_async", _build)
    monkeypatch.setattr(fcc, "_compute_prefix_fold_signature", _compare)
    monkeypatch.setattr(
        fcc,
        "select_futures_chart_cache_candidates",
        AsyncMock(return_value=[(9_000 + n, "market:h720") for n in range(20)]),
    )
    return log


@pytest.mark.asyncio
async def test_four_hundred_slow_comparisons_never_cost_a_run_its_charts(
    monkeypatch, redis, clock
):
    log = _record_work(monkeypatch, clock, build_s=5.0, compare_s=5.0)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            s.add_all([_ready_chart(n) for n in range(1, 401)])
            await s.commit()
        async with Session() as s:
            summary = await fcc.maintain_futures_chart_cache_async(s, now=NOW)

    assert log == ["build"] * 20 + ["compare"] * 12  # 60 seconds of 5-second limits
    assert summary["fills_finished"] == 20
    assert summary["terminal"] == "complete"
    assert (
        summary["fold_check"] == "out_of_time"
    )  # said out loud, never "nothing is out of step"
    assert summary["charts_too_slow_to_compare"] == 12
    assert summary["charts_not_reached"] == 388
    assert clock.elapsed < TASK_STOPPED_AT_SECONDS


@pytest.mark.asyncio
async def test_the_comparison_gives_way_when_the_builds_ran_long(
    monkeypatch, redis, clock
):
    log = _record_work(monkeypatch, clock, build_s=192.0, compare_s=5.0)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            s.add_all([_ready_chart(n) for n in range(1, 41)])
            await s.commit()
        async with Session() as s:
            late = await fcc.maintain_futures_chart_cache_async(s, now=NOW)
        assert log == ["build"] + ["compare"] * 4  # 18 seconds were left before 210
        assert late["fold_check"] == "out_of_time"
        assert clock.elapsed <= fcc.BEAT_LAST_WORK_SECONDS + 5.0

        # With no room for even one comparison the day's turn is kept for the next run.
        redis.store.clear()
        clock.started = clock.now
        log.clear()
        _ = _record_work(monkeypatch, clock, build_s=206.0, compare_s=5.0)
        async with Session() as s:
            full = await fcc.maintain_futures_chart_cache_async(s, now=NOW)
        assert full["fold_check"] == "no_time_left"
        assert fcc._LAST_FOLD_CHECK_REDIS_KEY not in redis.store


@pytest.mark.asyncio
async def test_the_comparison_runs_once_a_day_and_waits_when_redis_is_away(
    monkeypatch, redis, clock
):
    monkeypatch.setattr(
        fcc, "select_futures_chart_cache_candidates", AsyncMock(return_value=[])
    )
    live = AsyncMock(return_value=(1, 0, 1, 0, 0))
    monkeypatch.setattr(fcc, "_compute_prefix_fold_signature", live)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            s.add(_ready_chart(1))
            await s.commit()

        async def _state_at(when: datetime) -> str:
            async with Session() as s:
                return (await fcc.maintain_futures_chart_cache_async(s, now=when))[
                    "fold_check"
                ]

        assert await _state_at(NOW) == "finished"
        assert await _state_at(NOW + timedelta(minutes=30)) == "not_due"
        assert await _state_at(NOW + timedelta(hours=23, minutes=30)) == "not_due"
        assert live.await_count == 1
        assert await _state_at(NOW + timedelta(hours=24)) == "finished"
        assert live.await_count == 2

        def _away(**_kw):
            raise ConnectionError("redis is away")

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", _away)
        assert await _state_at(NOW + timedelta(days=3)) == "not_due"
        assert live.await_count == 2


@pytest.mark.asyncio
async def test_a_chart_too_long_to_sign_is_stored_ready_by_both_build_paths(
    monkeypatch, redis, clock
):
    tries: list[int] = []

    async def _never_in_time(_db, **_kw):
        tries.append(1)
        raise _OutOfTime("canceling statement due to statement timeout")

    monkeypatch.setattr(fcc, "_compute_prefix_fold_signature", _never_in_time)

    async def _stored(s) -> FuturesChartCache:
        return (
            await s.execute(
                select(FuturesChartCache).where(FuturesChartCache.market_id == 77)
            )
        ).scalar_one()

    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            await _seed_market(s, 77)
        async with Session() as s:
            first = await fcc.fill_futures_chart_cache_scope_async(
                s, 77, "market:h720", now=NOW
            )
            assert first["terminal"] == "complete"
            row = await _stored(s)
            assert (row.fill_status, row.dirty, row.row_count) == ("ready", False, 4)
            assert row.fold_sig_text == fcc.FOLD_SIG_TOO_SLOW
            assert fcc._cache_row_is_usable(
                row,
                fingerprint=row.market_fingerprint,
                market=SimpleNamespace(status="open", settled_at=None),
                request_cutoff=NOW - timedelta(hours=720),
                now_utc=NOW,
            ) == (True, "hit")
        assert len(tries) == 1

        # The other path: nothing new to read, the chart is only stored again. It is not signed
        # again either, because a chart that was too long has only grown.
        async with Session() as s:
            again = await fcc.fill_futures_chart_cache_scope_async(
                s, 77, "market:h720", now=NOW
            )
            assert (again["terminal"], again["slices_completed"]) == ("complete", 0)
            row = await _stored(s)
            assert (row.fill_status, row.fold_sig_text) == (
                "ready",
                fcc.FOLD_SIG_TOO_SLOW,
            )
        assert len(tries) == 1

        # A chart that nobody has tried to sign goes down the same path, and survives it.
        async with Session() as s:
            await s.execute(update(FuturesChartCache).values(fold_sig_text=None))
            await s.commit()
            tried = await fcc.fill_futures_chart_cache_scope_async(
                s, 77, "market:h720", now=NOW
            )
            assert tried["terminal"] == "complete"
            row = await _stored(s)
            assert (row.fill_status, row.fold_sig_text) == (
                "ready",
                fcc.FOLD_SIG_TOO_SLOW,
            )
        assert len(tries) == 2

        # And the daily comparison passes it over.
        async with Session() as s:
            tally: dict[str, list] = {}
            assert await fcc._select_out_of_step_cache_scopes(s, tally=tally) == []
            assert tally == {"compared": [], "too_slow": [], "not_reached": []}
        assert len(tries) == 2


@pytest.mark.asyncio
async def test_a_refresh_signs_its_new_readings_only_and_hides_nothing(
    monkeypatch, redis, clock
):
    """Signing the whole history again cost every refresh a full read of it, and covered up any
    change under the rows the refresh had kept."""
    real = fcc._compute_prefix_fold_signature
    ranges: list[tuple[datetime | None, datetime, bool]] = []

    async def _spy(db, *, outcome_ids, prefix_start, prefix_end, straddling=True):
        ranges.append((prefix_start, prefix_end, straddling))
        return await real(
            db,
            outcome_ids=outcome_ids,
            prefix_start=prefix_start,
            prefix_end=prefix_end,
            straddling=straddling,
        )

    monkeypatch.setattr(fcc, "_compute_prefix_fold_signature", _spy)
    window_start = NOW - timedelta(hours=720 + fcc.WINDOW_LEFT_CUSHION_HOURS)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            await _seed_market(s, 79)
            await fcc.fill_futures_chart_cache_scope_async(
                s, 79, "market:h720", now=NOW
            )
        assert ranges == [(window_start, NOW, True)]

        later = NOW + timedelta(hours=7)
        async with Session() as s:
            s.add_all(
                FuturesOddsSnapshot(
                    id=79_100 + hour,
                    outcome_id=790,
                    bookmaker="kalshi",
                    probability=0.6,
                    captured_at=NOW + timedelta(hours=hour),
                    reading_count=1,
                )
                for hour in (1, 2)
            )
            await s.commit()
            ranges.clear()
            await fcc.fill_futures_chart_cache_scope_async(
                s, 79, "market:h720", now=later
            )
            assert ranges == [(NOW, later, False)]
            row = (await s.execute(select(FuturesChartCache))).scalar_one()
            assert (row.row_count, row.window_cutoff.replace(tzinfo=UTC)) == (
                6,
                window_start + timedelta(hours=7),
            )
            whole = await real(
                s, outcome_ids=[790], prefix_start=window_start, prefix_end=later
            )
            assert fcc._parse_fold_sig(row.fold_sig_text) == whole == (6, 0, 6, 0, 0)
            assert await fcc._select_out_of_step_cache_scopes(s) == []

        # Two old readings are folded into one without a word, and the chart is refreshed again.
        async with Session() as s:
            await s.execute(
                delete(FuturesOddsSnapshot).where(FuturesOddsSnapshot.id == 7_901)
            )
            await s.execute(
                update(FuturesOddsSnapshot)
                .where(FuturesOddsSnapshot.id == 7_900)
                .values(reading_count=2, valid_until=NOW - timedelta(days=8))
            )
            await s.commit()
            await fcc.fill_futures_chart_cache_scope_async(
                s, 79, "market:h720", now=later + timedelta(hours=7)
            )
            assert await fcc._select_out_of_step_cache_scopes(s) == [
                (79, "market:h720")
            ]


@pytest.mark.asyncio
async def test_only_running_out_of_time_is_forgiven(monkeypatch, redis, clock):
    monkeypatch.setattr(
        fcc,
        "_compute_prefix_fold_signature",
        AsyncMock(side_effect=RuntimeError("disk")),
    )
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            await _seed_market(s, 78)
            with pytest.raises(RuntimeError, match="disk"):
                await fcc.fill_futures_chart_cache_scope_async(
                    s, 78, "market:h720", now=NOW
                )


@pytest.mark.asyncio
async def test_marked_charts_follow_the_refreshes_and_one_bad_chart_never_ends_a_run(
    monkeypatch, redis, clock
):
    monkeypatch.setattr(
        fcc,
        "select_futures_chart_cache_candidates",
        AsyncMock(return_value=[(9_000 + n, "market:h720") for n in range(20)]),
    )
    built: list[tuple[int, bool]] = []

    async def _build(_db, mid, _skey, *, force_full_rebuild, **_kw):
        built.append((mid, force_full_rebuild))
        if mid == 9_000:
            raise RuntimeError("this one chart is broken")
        return {
            "terminal": "complete",
            "slices_completed": 1,
            "db_statement_seconds": 1.0,
        }

    monkeypatch.setattr(fcc, "fill_futures_chart_cache_scope_async", _build)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            for n in range(1, 16):
                chart = _ready_chart(n, last_read_at=NOW - timedelta(minutes=n))
                chart.last_fill_error = fcc.OUT_OF_STEP_MARK
                s.add(chart)
            await s.commit()
        async with Session() as s:
            summary = await fcc.maintain_futures_chart_cache_async(s, now=NOW)

    assert built == [(9_000 + n, False) for n in range(10)] + [
        (n, True) for n in range(1, 11)
    ]
    assert summary["fills_started"] == 20
    assert summary["fills_finished"] == 19
    assert summary["fills_errored"] == 1
    assert summary["charts_brought_back_in_step"] == 10
    assert summary["terminal"] == "partial"


def test_the_budgets_of_one_run_fit_inside_the_tasks_own_limit():
    from app.tasks import maintain_futures_chart_cache

    one_statement = fcc.SIGNATURE_STATEMENT_TIMEOUT_MS / 1000.0
    assert maintain_futures_chart_cache.soft_time_limit == TASK_STOPPED_AT_SECONDS
    assert (
        fcc.BEAT_SOFT_DEADLINE_SECONDS + fcc.FOLD_CHECK_MAX_SECONDS
        <= fcc.BEAT_LAST_WORK_SECONDS
    )
    assert fcc.BEAT_LAST_WORK_SECONDS + one_statement < TASK_STOPPED_AT_SECONDS
