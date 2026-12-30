"""Guard tests for #14074: SWR discovery mirrors, bookmaker-count cache, and active-sport warm."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import literal
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import events as events_route
from app.tasks import related_futures_warm as warmer
from app.utils import related_futures_cache as rfc
from app.utils import season_market_discovery as smd
from app.utils import withheld_trades_cache as wtc
from tests.test_season_market_discovery_lat_p144 import (
    _FakeRedis,
    _RecordingSession,
    _event,
    _tier_rows,
)

pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")


@pytest.fixture(autouse=True)
def _reset_caches():
    events_route._SERIES_SPORTS_CACHE.clear()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()
    wtc.clear_withheld_trades_cache()
    smd._L1_BY_CLIENT.clear()
    yield
    events_route._SERIES_SPORTS_CACHE.clear()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()
    wtc.clear_withheld_trades_cache()
    smd._L1_BY_CLIENT.clear()


@pytest.mark.asyncio
async def test_season_discovery_swr_serves_stale_mirror_with_zero_sync_db_calls():
    import time as _time

    rc = _FakeRedis()
    now_wall = _time.time()
    with (
        patch.object(smd, "_client", lambda: rc),
        patch.object(smd.time, "time", return_value=now_wall),
    ):
        smd.write("icehockey_nhl", True, [11, 12], rc=rc)
        assert rc.ttls[smd.stale_cache_key("icehockey_nhl", True)] == smd.STALE_FOUND_FINAL_TTL
        # Inside the 300s fresh window, read_stale does not shadow fresh/mutated reads.
        assert smd.read_stale("icehockey_nhl", True, rc=rc) is None

        # Simulate primary 300s key + L1 expiring past TTL_FOUND while the 1h stale mirror remains.
        rc.store.pop(smd.cache_key("icehockey_nhl", True), None)
        smd._L1_BY_CLIENT.clear()

        scheduled: list[str] = []

        def _fake_refresh(name: str, _rebuild) -> bool:
            scheduled.append(name)
            return True

        sess = _RecordingSession(_event("icehockey_nhl", status="completed"), _tier_rows())
        sess.event.commence_time = datetime.now(timezone.utc) - timedelta(days=2)
        with (
            patch.object(smd.time, "time", return_value=now_wall + smd.TTL_FOUND + 1),
            patch.object(events_route, "_serve_stale_and_refresh", side_effect=_fake_refresh),
        ):
            await events_route._build_related_futures(sess.event.id, sess, debug=False)

        assert sess.discovery_calls == 0
        assert scheduled == ["season_disc:icehockey_nhl:1"]

        # debug=True must bypass both primary and stale mirrors and schedule nothing.
        scheduled.clear()
        dbg = _RecordingSession(_event("icehockey_nhl", status="completed"), _tier_rows())
        dbg.event.commence_time = datetime.now(timezone.utc) - timedelta(days=2)
        with (
            patch.object(smd.time, "time", return_value=now_wall + smd.TTL_FOUND + 1),
            patch.object(events_route, "_serve_stale_and_refresh", side_effect=_fake_refresh),
        ):
            await events_route._build_related_futures(
                dbg.event.id, dbg, debug=True
            )
        assert dbg.discovery_calls == 1
        assert scheduled == []


@pytest.mark.asyncio
async def test_series_discovery_swr_serves_stale_mirror_and_triggers_refresh():
    rc = _FakeRedis()
    calls = 0

    class _SeriesSession:
        async def execute(self, _stmt):
            nonlocal calls
            calls += 1
            return SimpleNamespace(all=lambda: [])

    with patch.object(smd, "_client", lambda: rc):
        smd.write_series("icehockey_nhl", True, False, (7,), rc=rc)
        assert (
            rc.ttls[smd.stale_series_cache_key("icehockey_nhl", True, (7,))]
            == smd.STALE_SERIES_EMPTY_TTL
        )
        rc.store.pop(smd.series_cache_key("icehockey_nhl", True, (7,)), None)
        events_route._SERIES_SPORTS_CACHE.clear()

        scheduled: list[str] = []

        def _fake_refresh(name: str, _rebuild) -> bool:
            scheduled.append(name)
            return True

        with patch.object(events_route, "_serve_stale_and_refresh", side_effect=_fake_refresh):
            has_series = await events_route._sport_has_open_series_markets(
                _SeriesSession(),
                123,
                "icehockey_nhl",
                [7],
                True,
                literal(True),
                [literal(True)],
                [literal(True)],
                [],
            )

        assert has_series is False
        assert calls == 0
        assert scheduled == ["series_disc:icehockey_nhl:1:(7,)"]


class _FakeAsyncRedis:
    def __init__(self):
        self.store: dict[str, str] = {}
        self.mget_calls = 0

    async def mget(self, keys):
        self.mget_calls += 1
        return [self.store.get(k) for k in keys]

    def pipeline(self, transaction=False):
        return _FakeAsyncPipe(self)


class _FakeAsyncPipe:
    def __init__(self, rc: _FakeAsyncRedis):
        self._rc = rc
        self._ops: list[tuple[str, str]] = []

    def setex(self, key: str, _ttl: int, value: str):
        self._ops.append((key, value))
        return self

    async def execute(self):
        for k, v in self._ops:
            self._rc.store[k] = v


@pytest.mark.asyncio
async def test_bookmaker_counts_cache_reuses_l1_and_redis_l2_and_preserves_missing_omission():
    fake_rc = _FakeAsyncRedis()
    bind_obj = object()

    class _FakeDb(AsyncSession):
        def get_bind(self, *_a, **_kw):
            return bind_obj

    db = _FakeDb()
    db_calls: list[list[int]] = []

    async def _fake_count(_db, oids: list[int]) -> dict[int, int]:
        db_calls.append(list(oids))
        # Outcome 102 intentionally absent from snapshot table (0 -> omitted in dict).
        return {oid: 4 for oid in oids if oid == 101}

    with (
        patch.object(wtc, "_shared_redis", AsyncMock(return_value=fake_rc)),
        patch.object(events_route, "_count_bookmakers_per_outcome", side_effect=_fake_count),
    ):
        first = await events_route._cached_bookmakers_per_outcome(db, [101, 102], use_cache=True)
        assert first == {101: 4}
        assert 102 not in first
        assert db_calls == [[101, 102]]

        # Same worker hits L1 with 0 DB calls and 0 additional Redis mgets.
        mget_before = fake_rc.mget_calls
        second = await events_route._cached_bookmakers_per_outcome(db, [101, 102], use_cache=True)
        assert second == {101: 4}
        assert db_calls == [[101, 102]]
        assert fake_rc.mget_calls == mget_before

        # Simulate a second worker (empty L1): hits Redis L2 and skips DB.
        wtc.clear_withheld_trades_cache()
        third = await events_route._cached_bookmakers_per_outcome(db, [101, 102], use_cache=True)
        assert third == {101: 4}
        assert 102 not in third
        assert db_calls == [[101, 102]]
        assert fake_rc.mget_calls == mget_before + 1

        # debug path (use_cache=False) bypasses cache cleanly.
        fourth = await events_route._cached_bookmakers_per_outcome(db, [101, 102], use_cache=False)
        assert fourth == {101: 4}
        assert len(db_calls) == 2


@pytest.mark.asyncio
async def test_warm_related_futures_warms_active_sport_discovery_slots(monkeypatch):
    call_idx = 0

    class _Session:
        async def execute(self, *_a, **_kw):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: [SimpleNamespace(key="icehockey_nhl")])

    @asynccontextmanager
    async def _fake_session():
        yield _Session()

    warmed_pairs: list[tuple[str, bool]] = []

    async def _fake_warm_disc(_db, sport_key: str, is_finished: bool, rc=None) -> bool:
        warmed_pairs.append((sport_key, is_finished))
        return True

    pinned_now = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)

    class _PinnedWarmerDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return pinned_now.astimezone(tz) if tz is not None else pinned_now.replace(tzinfo=None)

    monkeypatch.setattr(warmer, "datetime", _PinnedWarmerDT)
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(events_route, "_warm_sport_discovery_slots", _fake_warm_disc)
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    with patch.object(rfc, "read", return_value=(None, "miss")):
        summary = await warmer._warm_related_futures(rc=object())

    assert summary["terminal"] == "complete"
    assert summary["discovery_warmed"] == 2
    assert warmed_pairs == [("icehockey_nhl", False), ("icehockey_nhl", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sport_key", "expected_compat_like"),
    [
        ("basketball_wnba", False),  # women's-specific
        ("basketball_nba", False),   # men's-specific
        ("soccer_epl", True),        # generic prefix
    ],
)
async def test_warm_slot_and_route_derive_identical_base_season_filters(
    sport_key: str,
    expected_compat_like: bool,
):
    from sqlalchemy.dialects import postgresql

    class _CompatCaptureSession(AsyncSession):
        def __init__(self, compat_ids: list[int], event_obj: object = None):
            self.compat_ids = compat_ids
            self.event_obj = event_obj
            self.executed_sql: list[str] = []

        def get_bind(self, *_a, **_kw):
            return object()

        async def execute(self, stmt, *_a, **_kw):
            compiled = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
            self.executed_sql.append(compiled)
            if "FROM events" in compiled:
                return SimpleNamespace(scalar_one_or_none=lambda: self.event_obj)
            if "FROM sports" in compiled:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=sid) for sid in self.compat_ids])
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

    captured_warm: list[list[str]] = []
    captured_route: list[list[str]] = []

    def _compile_filters(filters) -> list[str]:
        return [
            str(f.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
            for f in filters
        ]

    fake_rc = _FakeRedis()
    ev = _event(sport_key, status="scheduled")
    warm_db = _CompatCaptureSession([11, 12] if expected_compat_like else [7])
    route_db = _CompatCaptureSession([11, 12] if expected_compat_like else [7], event_obj=ev)

    async def _cap_warm(_session, filters):
        captured_warm.append(_compile_filters(filters))
        return []

    async def _cap_route(_session, filters):
        captured_route.append(_compile_filters(filters))
        return []

    with (
        patch.object(smd, "_client", return_value=fake_rc),
        patch.object(smd, "claim_or_await", AsyncMock(return_value=(None, SimpleNamespace()))),
        patch.object(smd, "claim_or_await_series", AsyncMock(return_value=(None, SimpleNamespace()))),
        patch.object(smd, "release_build"),
        patch.object(events_route, "_query_season_market_ids", side_effect=_cap_warm),
    ):
        await events_route._warm_sport_discovery_slots(warm_db, sport_key, False, rc=fake_rc)

    # Clear discovery cache so the route runs `_query_season_market_ids` fresh for the same sport.
    fake_rc = _FakeRedis()
    smd._L1_BY_CLIENT.clear()
    events_route._SERIES_SPORTS_CACHE.clear()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    with (
        patch.object(smd, "_client", return_value=fake_rc),
        patch.object(smd, "claim_or_await", AsyncMock(return_value=(None, SimpleNamespace()))),
        patch.object(smd, "claim_or_await_series", AsyncMock(return_value=(None, SimpleNamespace()))),
        patch.object(smd, "release_build"),
        patch.object(events_route, "_query_season_market_ids", side_effect=_cap_route),
    ):
        await events_route._build_related_futures(ev.id, route_db, debug=False)

    assert len(captured_warm) == 1
    assert len(captured_route) == 1
    assert captured_warm[0] == captured_route[0]
    warm_sport_sql = next(s for s in warm_db.executed_sql if "FROM sports" in s)
    route_sport_sql = next(s for s in route_db.executed_sql if "FROM sports" in s)
    assert warm_sport_sql == route_sport_sql
    assert ("LIKE" in warm_sport_sql) is expected_compat_like
