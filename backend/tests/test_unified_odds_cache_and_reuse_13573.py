"""Regression and caching guards for #13573 PR D: unified non-live odds cache & card reuse."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models.models import OddsSnapshot
from app.utils import card_projected_pair as cpp
from app.utils import unified_game_read as ugr
from app.utils.personalization import PersonalizationContext

_T0 = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)


def _sport(sid: int = 10, key: str = "basketball_nba") -> SimpleNamespace:
    return SimpleNamespace(id=sid, key=key, name="NBA")


def _event(
    eid: int,
    *,
    status: str = "completed",
    commence_time: datetime = _T0 - timedelta(hours=4),
    betting_updated_at: str = "2026-03-02T11:30:00+00:00",
    betting_value: float = 0.62,
    book_count: int = 6,
    sport_key: str = "basketball_nba",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=eid,
        sport_id=10,
        sport=_sport(10, sport_key),
        home_team_name=f"Home {eid}",
        away_team_name=f"Away {eid}",
        commence_time=commence_time,
        status=status,
        home_score=101 if status == "completed" else None,
        away_score=95 if status == "completed" else None,
        completed_at=(_T0 - timedelta(minutes=30)) if status == "completed" else None,
        win_probability_sources={
            "betting": {"value": betting_value, "updated_at": betting_updated_at},
            "betting_book_count": book_count,
        },
        opening_home_probability=0.58,
        opening_away_probability=0.42,
        espn_id=f"espn-{eid}",
        external_id=f"ext-{eid}",
        statpal_fixture_id=None,
        event_tags=[],
    )


def _orm_snap(
    snap_id: int,
    eid: int,
    bookmaker: str = "fanduel",
    *,
    home_prob: float = 0.62,
    away_prob: float = 0.38,
    spread: float = -4.5,
    total: float = 218.5,
    proj_home: float = 111.5,
    proj_away: float = 107.0,
    captured_at: datetime = _T0 - timedelta(minutes=20),
) -> OddsSnapshot:
    return OddsSnapshot(
        id=snap_id,
        event_id=eid,
        captured_at=captured_at,
        bookmaker=bookmaker,
        home_moneyline=-165,
        away_moneyline=140,
        home_spread=Decimal(str(spread)),
        home_spread_odds=-110,
        away_spread_odds=-110,
        over_under=Decimal(str(total)),
        over_odds=-110,
        under_odds=-110,
        home_win_probability=Decimal(str(home_prob)),
        away_win_probability=Decimal(str(away_prob)),
        projected_home_score=Decimal(str(proj_home)),
        projected_away_score=Decimal(str(proj_away)),
        reading_count=2,
        valid_until=captured_at + timedelta(minutes=1),
    )


class _SavepointRecorder:
    def __init__(self, should_fail: bool = False):
        self.entered = 0
        self.exited = 0
        self.rolled_back = 0
        self._should_fail = should_fail

    async def __aenter__(self):
        self.entered += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.exited += 1
        if exc_type is not None:
            self.rolled_back += 1
        return False


def _make_pg_session(
    monkeypatch,
    snapshots: list[OddsSnapshot],
    *,
    raise_on_odds: bool | Callable[[], bool] = False,
):
    engine = create_async_engine("postgresql+asyncpg://postgres:postgres@localhost:5432/unused")
    session = AsyncSession(engine, expire_on_commit=False)
    savepoints: list[_SavepointRecorder] = []
    odds_query_calls: list[list[int]] = []

    def _begin_nested():
        sp = _SavepointRecorder()
        savepoints.append(sp)
        return sp

    monkeypatch.setattr(session, "begin_nested", _begin_nested)

    def _res(rows):
        r = MagicMock()
        r.all.return_value = list(rows)
        r.scalars.return_value.all.return_value = list(rows)
        r.scalar.return_value = None
        return r

    async def _execute(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        try:
            params = stmt.compile().params
        except Exception:
            params = {}

        if "odds_snapshots" in sql or "odds_bookmakers" in sql:
            should_fail = raise_on_odds() if callable(raise_on_odds) else raise_on_odds
            if should_fail:
                raise RuntimeError("simulated odds query timeout")
            id_set: set[int] = set()
            for key, v in params.items():
                if not key.startswith("id_") and "event_id" not in key:
                    continue
                if isinstance(v, (list, tuple, set)):
                    for item in v:
                        if isinstance(item, int) and not isinstance(item, bool):
                            id_set.add(item)
                elif isinstance(v, int) and not isinstance(v, bool):
                    id_set.add(v)
            odds_query_calls.append(sorted(id_set))
            return _res([s for s in snapshots if s.event_id in id_set])

        if "from sports" in sql:
            return _res([])
        if "from events" in sql:
            return _res([])
        return _res([])

    monkeypatch.setattr(session, "execute", _execute)
    return session, engine, odds_query_calls, savepoints


@pytest.fixture(autouse=True)
def _clean_ugr_cache():
    ugr.clear_unified_odds_snapshot_cache()
    yield
    ugr.clear_unified_odds_snapshot_cache()


async def test_nonlive_events_cache_in_l1_and_l2_while_live_soon_and_single_bypass(
    monkeypatch,
):
    completed_ev = _event(101, status="completed", commence_time=_T0 - timedelta(hours=5))
    sched_far_ev = _event(102, status="scheduled", commence_time=_T0 + timedelta(hours=4))
    sched_soon_ev = _event(103, status="scheduled", commence_time=_T0 + timedelta(seconds=90))
    live_ev = _event(104, status="live", commence_time=_T0 - timedelta(minutes=25))

    snaps = [
        _orm_snap(1, 101, "fanduel"),
        _orm_snap(2, 102, "draftkings"),
        _orm_snap(3, 103, "betmgm"),
        _orm_snap(4, 104, "caesars"),
    ]
    fake_store: dict[str, str] = {}

    class _FakeRedis:
        def mget(self, keys):
            return [fake_store.get(k) for k in keys]

        def pipeline(self, transaction=False):
            outer = self

            class _Pipe:
                def __init__(self):
                    self.ops = []

                def set(self, k, v, ex=None):
                    self.ops.append((k, v))

                def execute(self):
                    for k, v in self.ops:
                        outer.store_write(k, v)

            return _Pipe()

        def store_write(self, k, v):
            fake_store[k] = v

    monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "1")
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **kw: _FakeRedis())

    session, engine, calls, _ = _make_pg_session(monkeypatch, snaps)
    try:
        events = [completed_ev, sched_far_ev, sched_soon_ev, live_ev]

        # 1st batch: all 4 event IDs hit Postgres
        b1 = await ugr.load_unified_game_reads(
            session, events, collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert b1.odds_resolved is True
        assert b1.odds_complete is True
        assert calls == [[101, 102, 103, 104]]
        assert len(fake_store) == 2  # only 101 and 102 cached in L2

        # 2nd batch on same engine: L1 hits 101 + 102; only 103 + 104 re-query Postgres
        b2 = await ugr.load_unified_game_reads(
            session, events, collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls == [[101, 102, 103, 104], [103, 104]]
        assert b2.by_id[101].bookmaker_count == 1
        assert b2.by_id[102].bookmaker_count == 1

        # Cross-worker fresh engine + cleared L1: L2 Redis serves 101 + 102
        ugr.clear_unified_odds_snapshot_cache()
        session2, engine2, calls2, _ = _make_pg_session(monkeypatch, snaps)
        try:
            b3 = await ugr.load_unified_game_reads(
                session2, events, collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
            )
            assert calls2 == [[103, 104]]
            assert b3.by_id[101].latest_raw_snapshots[0].bookmaker == "fanduel"
            assert float(b3.by_id[102].latest_raw_snapshots[0].projected_home_score) == 111.5
        finally:
            await session2.close()
            await engine2.dispose()

        # Single-event detail call ALWAYS bypasses cache (len(ev_list) == 1)
        calls.clear()
        monkeypatch.setattr(
            ugr._serve_fold_mod,
            "serve_fold_absorbed_rows_with_completeness",
            AsyncMock(return_value=([], True)),
        )
        await ugr.load_unified_game_reads(
            session, [completed_ev], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls == [[101]]
    finally:
        await session.close()
        await engine.dispose()


async def test_signature_change_or_kill_switch_invalidates_nonlive_odds_cache(monkeypatch):
    ev = _event(201, status="scheduled", commence_time=_T0 + timedelta(hours=3))
    other = _event(202, status="completed")
    snaps = [_orm_snap(10, 201), _orm_snap(11, 202)]
    session, engine, calls, _ = _make_pg_session(monkeypatch, snaps)
    try:
        monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "0")
        await ugr.load_unified_game_reads(
            session, [ev, other], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls == [[201, 202]]

        # Poll bumps ONLY win_probability_sources["betting"]["updated_at"] -> 201 misses, 202 hits L1
        ev.win_probability_sources = {
            "betting": {"value": 0.62, "updated_at": "2026-03-02T11:35:00+00:00"},
            "betting_book_count": 6,
        }
        await ugr.load_unified_game_reads(
            session, [ev, other], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls == [[201, 202], [201]]

        # Kill switch disables cache completely
        monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "0")
        await ugr.load_unified_game_reads(
            session, [ev, other], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls == [[201, 202], [201], [201, 202]]
    finally:
        await session.close()
        await engine.dispose()


async def test_fault_tolerant_odds_uses_savepoint_and_does_not_cache_empty_failure(monkeypatch):
    ev1 = _event(301, status="completed")
    ev2 = _event(302, status="completed")
    snaps = [_orm_snap(20, 301, "fanduel"), _orm_snap(21, 302, "draftkings")]
    state = {"fail": True}
    session, engine, calls, savepoints = _make_pg_session(
        monkeypatch, snaps, raise_on_odds=lambda: state["fail"]
    )
    try:
        monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "0")
        batch1 = await ugr.load_unified_game_reads(
            session,
            [ev1, ev2],
            collapse_in_page=False,
            fold_card_fn=AsyncMock(return_value={}),
            fault_tolerant_odds=True,
            fault_tolerant_external=True,
            now=_T0,
        )
        assert batch1.odds_complete is False
        assert batch1.odds_resolved is False
        assert any(sp.rolled_back == 1 for sp in savepoints)
        assert calls == []

        # Second call after DB recovers must read Postgres (failure was NOT cached empty)
        state["fail"] = False
        batch2 = await ugr.load_unified_game_reads(
            session,
            [ev1, ev2],
            collapse_in_page=False,
            fold_card_fn=AsyncMock(return_value={}),
            fault_tolerant_odds=True,
            fault_tolerant_external=True,
            now=_T0,
        )
        assert batch2.odds_complete is True
        assert batch2.odds_resolved is True
        assert calls == [[301, 302]]
        assert batch2.by_id[301].bookmaker_count == 1
        assert batch2.by_id[302].bookmaker_count == 1
    finally:
        await session.close()
        await engine.dispose()


async def test_card_projected_pair_reuses_preloaded_snapshots_without_querying_missing_db(
    monkeypatch,
):
    snaps_301 = [
        _orm_snap(100, 301, "fanduel", captured_at=_T0 - timedelta(minutes=5)),
        _orm_snap(
            101,
            301,
            "draftkings",
            spread=-2.5,
            total=218.5,
            proj_home=110.5,
            proj_away=108.0,
            captured_at=_T0 - timedelta(minutes=4),
        ),
    ]
    snaps_302 = [
        _orm_snap(
            102,
            302,
            "betmgm",
            spread=-4.0,
            total=206.0,
            proj_home=105.0,
            proj_away=101.0,
            captured_at=_T0 - timedelta(minutes=3),
        )
    ]

    db = AsyncMock(spec=AsyncSession)
    db.begin_nested = MagicMock(side_effect=AssertionError("pure preloaded live batch should not open savepoint"))
    db.execute = AsyncMock(side_effect=AssertionError("preloaded live snapshots must not query DB"))

    cards = [
        {
            "id": 301,
            "stored_status": "live",
            "served_status": "live",
            "sport_key": "basketball_nba",
            "commence_time": _T0 - timedelta(minutes=30),
            "period": "Q2",
            "live_boundary_at": _T0 - timedelta(minutes=30),
            "state_changed_at": _T0 - timedelta(minutes=10),
        },
        {
            "id": 302,
            "stored_status": "live",
            "served_status": "live",
            "sport_key": "basketball_nba",
            "commence_time": _T0 - timedelta(minutes=30),
            "period": "Q2",
            "live_boundary_at": _T0 - timedelta(minutes=30),
            "state_changed_at": _T0 - timedelta(minutes=10),
        },
    ]

    pairs = await cpp.read_card_projected_pairs_bounded(
        db,
        cards,
        timeout_ms=1500,
        preloaded_snapshots_by_event={301: snaps_301, 302: snaps_302},
    )
    assert set(pairs) == {301, 302}
    assert pairs[301][cpp.LIVE_PROJECTION_KEY]["bookmaker_count"] == 2
    assert pairs[302][cpp.LIVE_PROJECTION_KEY]["projected_home_score"] == 105.0

    # Partial preloaded map queries ONLY the missing ID (302)
    queried_ids: list[int] = []

    def _fake_query(ids):
        queried_ids.extend(ids)
        return SimpleNamespace(ids=ids)

    exec_res = MagicMock()
    exec_res.scalars.return_value.all.return_value = snaps_302
    db2 = AsyncMock(spec=AsyncSession)
    db2.execute = AsyncMock(return_value=exec_res)
    with patch("app.routes.events.latest_odds_per_bookmaker_query", side_effect=_fake_query):
        wanted = {301: cards[0], 302: cards[1]}
        uncached_pairs, errored = await cpp._read_card_projected_pairs_uncached(
            db2, wanted, preloaded_snapshots_by_event={301: snaps_301}
        )
    assert errored == set()
    assert queried_ids == [302]
    assert set(uncached_pairs) == {301, 302}


async def test_score_events_records_unified_read_stage_and_passes_preloaded_snapshots(
    monkeypatch,
):
    from app.routes import feed as feed_route

    ev = _event(401, status="live", commence_time=_T0 - timedelta(minutes=25))
    snap = _orm_snap(200, 401, "fanduel", captured_at=_T0 - timedelta(minutes=2))
    twin_snap = _orm_snap(201, 999401, "pinnacle", captured_at=_T0 - timedelta(minutes=2))

    async def _fake_load_unified(db, events, **kwargs):
        return ugr.UnifiedGameReadBatch(
            events=list(events),
            by_id={
                401: ugr.UnifiedGameRead(
                    event=ev,
                    folded_sources=ev.win_probability_sources,
                    folded_opening=(0.58, 0.42),
                    blend_view=ev,
                    latest_raw_snapshots=[snap, twin_snap],
                    latest_snapshots=[snap],
                    odds_data={"snapshots": [snap], "all_snapshots": [snap], "aggregated": {"bookmaker_count": 1}},
                    bookmaker_count=1,
                )
            },
            fold_result=ugr._empty_fold_result(events),
            folded_card_map={},
            odds_map={},
            complete=True,
            odds_complete=True,
            odds_resolved=True,
        )

    captured_preloaded: list[dict | None] = []

    async def _fake_attach_pairs(db, items, events, *, remaining_s=None, preloaded_snapshots_by_event=None):
        captured_preloaded.append(preloaded_snapshots_by_event)

    db = AsyncMock(spec=AsyncSession)
    ev_res = MagicMock()
    ev_res.scalars.return_value.all.return_value = [ev]
    db.execute = AsyncMock(return_value=ev_res)

    monkeypatch.setattr(ugr, "load_unified_game_reads", _fake_load_unified)
    monkeypatch.setattr(feed_route, "_get_championship_probabilities", AsyncMock(return_value={}))
    monkeypatch.setattr(feed_route, "_attach_card_projected_pairs", _fake_attach_pairs)
    monkeypatch.setattr(feed_route, "_attach_pregame_projections", AsyncMock())
    monkeypatch.setattr("app.utils.prematch_reading.read_prematch_priors", AsyncMock(return_value={}))

    timings: list[dict] = []
    await feed_route._score_events(
        db,
        _T0,
        None,
        PersonalizationContext(),
        sports_mode=True,
        share_scored_events=False,
        timing_records=timings,
        timing_started_at=0.0,
    )
    assert any(t.get("stage") == "events.unified_read" for t in timings)
    assert len(captured_preloaded) == 1
    assert captured_preloaded[0] is not None
    # Twin snapshot (event_id 999401 != 401) is filtered out before card_projected_pair
    assert [s.id for s in captured_preloaded[0][401]] == [200]


async def test_score_events_does_not_reuse_incomplete_odds_batch(monkeypatch):
    from app.routes import feed as feed_route

    ev = _event(402, status="live", commence_time=_T0 - timedelta(minutes=25))
    snap = _orm_snap(202, 402, "fanduel", captured_at=_T0 - timedelta(minutes=2))

    async def _fake_incomplete_unified(db, events, **kwargs):
        return ugr.UnifiedGameReadBatch(
            events=list(events),
            by_id={
                402: ugr.UnifiedGameRead(
                    event=ev,
                    folded_sources=ev.win_probability_sources,
                    folded_opening=(0.58, 0.42),
                    blend_view=ev,
                    latest_raw_snapshots=[snap],
                    latest_snapshots=[snap],
                    odds_data={"snapshots": [snap], "all_snapshots": [snap], "aggregated": {"bookmaker_count": 1}},
                    bookmaker_count=1,
                )
            },
            fold_result=ugr._empty_fold_result(events),
            folded_card_map={},
            odds_map={},
            complete=True,
            odds_complete=False,
            odds_resolved=True,
        )

    captured_preloaded: list[dict | None] = []

    async def _fake_attach_pairs(db, items, events, *, remaining_s=None, preloaded_snapshots_by_event=None):
        captured_preloaded.append(preloaded_snapshots_by_event)

    db = AsyncMock(spec=AsyncSession)
    ev_res = MagicMock()
    ev_res.scalars.return_value.all.return_value = [ev]
    db.execute = AsyncMock(return_value=ev_res)

    monkeypatch.setattr(ugr, "load_unified_game_reads", _fake_incomplete_unified)
    monkeypatch.setattr(feed_route, "_get_championship_probabilities", AsyncMock(return_value={}))
    monkeypatch.setattr(feed_route, "_attach_card_projected_pairs", _fake_attach_pairs)
    monkeypatch.setattr(feed_route, "_attach_pregame_projections", AsyncMock())
    monkeypatch.setattr("app.utils.prematch_reading.read_prematch_priors", AsyncMock(return_value={}))

    await feed_route._score_events(
        db,
        _T0,
        None,
        PersonalizationContext(),
        sports_mode=True,
        share_scored_events=False,
    )
    assert captured_preloaded == [None]


async def test_l1_and_l2_shared_hit_respect_exact_expiry_bound(monkeypatch):
    clock = {"mono": 1000.0, "wall": 1_700_000_000.0}
    monkeypatch.setattr(ugr.time, "monotonic", lambda: clock["mono"])
    monkeypatch.setattr(ugr.time, "time", lambda: clock["wall"])

    ev_sched = _event(501, status="scheduled", commence_time=_T0 + timedelta(hours=4))  # TTL 120s
    ev_done = _event(502, status="completed", commence_time=_T0 - timedelta(hours=4))  # TTL 6h
    snaps = [_orm_snap(30, 501, "fanduel"), _orm_snap(31, 502, "draftkings")]

    # Part A: L1 expiry respects exact TTL (120s scheduled, 6h completed)
    monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "0")
    s1, e1, calls1, _ = _make_pg_session(monkeypatch, snaps)
    try:
        await ugr.load_unified_game_reads(
            s1, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls1 == [[501, 502]]

        clock["mono"] += 119.0
        clock["wall"] += 119.0
        await ugr.load_unified_game_reads(
            s1, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls1 == [[501, 502]]  # both hit L1 at t=119s

        clock["mono"] += 2.0
        clock["wall"] += 2.0
        await ugr.load_unified_game_reads(
            s1, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls1 == [[501, 502], [501]]  # 501 expired at t=121s; 502 still L1 hit
    finally:
        await s1.close()
        await e1.dispose()

    # Part B: Shared L2 hit carries remaining lifetime (never re-arms full 120s / 6h)
    ugr.clear_unified_odds_snapshot_cache()
    clock["mono"] = 2000.0
    clock["wall"] = 1_700_001_000.0
    fake_store: dict[str, tuple[str, float]] = {}

    class _ClockRedis:
        def mget(self, keys):
            now_w = clock["wall"]
            out = []
            for k in keys:
                entry = fake_store.get(k)
                if entry is None or now_w >= entry[1]:
                    out.append(None)
                else:
                    out.append(entry[0])
            return out

        def pipeline(self, transaction=False):
            class _Pipe:
                def __init__(self):
                    self.ops = []

                def set(self, k, v, ex=None):
                    self.ops.append((k, v, clock["wall"] + float(ex or 0)))

                def execute(self):
                    for k, v, exp in self.ops:
                        fake_store[k] = (v, exp)

            return _Pipe()

    monkeypatch.setenv(ugr.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "1")
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **kw: _ClockRedis())

    sa, ea, calls_a, _ = _make_pg_session(monkeypatch, snaps)
    try:
        # Worker A writes at t=0
        await ugr.load_unified_game_reads(
            sa, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls_a == [[501, 502]]
    finally:
        await sa.close()
        await ea.dispose()

    # Worker B starts fresh at t=119s: L2 serves both, seeding L1 with 1.0s left on 501
    ugr.clear_unified_odds_snapshot_cache()
    clock["mono"] += 119.0
    clock["wall"] += 119.0
    sb, eb, calls_b, _ = _make_pg_session(monkeypatch, snaps)
    try:
        await ugr.load_unified_game_reads(
            sb, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls_b == []

        # At t=121s (+2s), Worker B's L1 + L2 for 501 must have expired (no 238s double-TTL)
        clock["mono"] += 2.0
        clock["wall"] += 2.0
        await ugr.load_unified_game_reads(
            sb, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls_b == [[501]]

        # Advance past finished TTL total (t=finished_ttl+1s): 502 must expire too despite being re-armed at t=119s
        advance_s = float(ugr.UNIFIED_ODDS_CACHE_TTL_FINISHED_SECONDS - 120)
        clock["mono"] += advance_s
        clock["wall"] += advance_s
        await ugr.load_unified_game_reads(
            sb, [ev_sched, ev_done], collapse_in_page=False, fold_card_fn=AsyncMock(return_value={}), now=_T0
        )
        assert calls_b == [[501], [501, 502]]
    finally:
        await sb.close()
        await eb.dispose()
