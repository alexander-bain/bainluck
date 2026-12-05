"""#14819: Non-fatal feed stages roll back `db` on failure so downstream stages
never inherit an invalidated transaction (`Can't reconnect until invalid
transaction is rolled back`).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import InvalidRequestError

from app.dependencies.auth import get_optional_user
from app.routes import feed as feed_route
from app.services.database import get_db, get_db_rw
from app.utils import card_projected_pair as cpp
from app.utils import pregame_projection as pp
from app.utils import request_cache as rc
from tests.test_feed_degraded_publication import _seeded_session
from tests.test_feed_review_stage_budget_10530 import _Redis, _card


class _PoisonableSavepoint:
    """Models SQLAlchemy's AsyncSessionTransaction / _AsyncSessionContextManager:
    supports both ``await db.begin_nested()`` and ``async with db.begin_nested()``.
    """

    def __init__(
        self,
        outer: "_PoisonableSession",
        *,
        fail_begin: bool = False,
        fail_rollback: bool = False,
    ):
        self._outer = outer
        self._fail_begin = fail_begin
        self._fail_rollback = fail_rollback

    def __await__(self):
        async def _enter():
            if self._fail_begin:
                self._outer.poison()
                raise RuntimeError("begin_nested transport error")
            self._outer.log.append("savepoint_enter")
            return self

        return _enter().__await__()

    async def __aenter__(self):
        return await self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            await self.rollback()
        return False

    async def rollback(self):
        self._outer.log.append("savepoint_rollback")
        if self._fail_rollback:
            raise RuntimeError("savepoint rollback failed after transport drop")


class _PoisonableSession:
    """Session double that behaves like SQLAlchemy after a failed SQL call.

    Calling `poison()` simulates an aborted transaction / lost SSL connection:
    every subsequent `execute()` raises `InvalidRequestError("Can't reconnect
    until invalid transaction is rolled back")` until `await rollback()` clears it.
    """

    def __init__(
        self,
        *,
        fail_begin_nested: bool = False,
        fail_savepoint_rollback: bool = False,
    ):
        self._base = _seeded_session([])
        self.is_active = True
        self.poisoned = False
        self.rollback_calls = 0
        self.log: list[str] = []
        self._fail_begin_nested = fail_begin_nested
        self._fail_savepoint_rollback = fail_savepoint_rollback

        self.bind = self._base.bind
        self.get_bind = self._base.get_bind
        self.info = {}
        base_execute = self._base.execute

        async def execute(stmt, *args, **kwargs):
            self.log.append("execute")
            if self.poisoned:
                raise InvalidRequestError(
                    "Can't reconnect until invalid transaction is rolled back"
                )
            return await base_execute(stmt, *args, **kwargs)

        async def rollback():
            self.rollback_calls += 1
            self.poisoned = False
            self.is_active = True
            self.log.append("rollback")

        self.execute = AsyncMock(side_effect=execute)
        self.rollback = AsyncMock(side_effect=rollback)
        self.invalidate = AsyncMock()

    def begin_nested(self):
        return _PoisonableSavepoint(
            self,
            fail_begin=self._fail_begin_nested,
            fail_rollback=self._fail_savepoint_rollback,
        )

    def poison(self, *, keep_is_active: bool = False) -> None:
        self.poisoned = True
        self.is_active = keep_is_active

    def __getattr__(self, name):
        return getattr(self._base, name)


def _future_card(mid: int) -> dict:
    return {
        "type": "futures",
        "score": 80.0,
        "reason": "Market moved",
        "headline": "Title race",
        "data": {
            "id": mid,
            "name": f"Champion {mid}",
            "category": "sports",
            "status": "open",
            "outcomes": [{"id": mid * 10 + 1, "name": "Yes", "probability": 0.62}],
        },
    }


def _patch_common_feed_seams(monkeypatch, db: _PoisonableSession, fake_redis: _Redis):
    rc._reset_last_good_for_tests()
    rc._reset_inflight_for_tests()
    monkeypatch.setattr("app.main.init_db", AsyncMock())
    monkeypatch.setattr(rc, "get_shared_async_redis", AsyncMock(return_value=fake_redis))
    monkeypatch.setattr(rc, "schedule_background", lambda coro: asyncio.ensure_future(coro))
    monkeypatch.setattr(
        feed_route, "_load_discover_runtime_config", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        feed_route,
        "_read_shared_feed_cache",
        AsyncMock(return_value=(None, None)),
    )
    monkeypatch.setattr(
        feed_route,
        "annotate_game_signals",
        AsyncMock(return_value=None),
    )

    from app.main import app

    async def override_db():
        yield db

    async def override_user():
        return None

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_db_rw] = override_db
    app.dependency_overrides[get_optional_user] = override_user
    return app


async def _cleanup_app_overrides(app) -> None:
    app.dependency_overrides.clear()
    rc._reset_last_good_for_tests()
    rc._reset_inflight_for_tests()


@pytest.mark.asyncio
async def test_personalization_failure_rolls_back_before_downstream_futures(monkeypatch):
    db = _PoisonableSession()
    fake_redis = _Redis()
    app = _patch_common_feed_seams(monkeypatch, db, fake_redis)

    async def broken_personalization(session, *a, **kw):
        session.poison()
        raise RuntimeError("personalization statement timeout")

    async def healthy_events(session, *a, **kw):
        await session.execute("SELECT 1 /* events */")
        return [_card(1)]

    futures_seen = {"clean": False}

    async def healthy_futures(session, *a, **kw):
        await session.execute("SELECT 1 /* futures */")
        futures_seen["clean"] = True
        return [_future_card(10)]

    monkeypatch.setattr(feed_route, "_load_personalization_context", broken_personalization)
    monkeypatch.setattr(feed_route, "_score_events", AsyncMock(side_effect=healthy_events))
    monkeypatch.setattr(feed_route, "enrich_event_team_data", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_score_golf_tournaments", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_event_concepts", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_futures", AsyncMock(side_effect=healthy_futures))
    monkeypatch.setattr(feed_route, "_score_sports_mode_futures", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        feed_route, "apply_discover_display_chain", lambda items, **kw: (items, {})
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get("/api/feed?event_pct=0.25")
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("build_quality") != "degraded"
        assert body.get("degraded_reason") is None
        assert futures_seen["clean"] is True
        assert db.rollback_calls >= 1
        assert db.poisoned is False
    finally:
        await _cleanup_app_overrides(app)


@pytest.mark.asyncio
@pytest.mark.parametrize("failing_stage", ["events", "golf", "concepts"])
async def test_pre_futures_stage_failure_rolls_back_so_futures_succeeds(
    monkeypatch, failing_stage: str
):
    db = _PoisonableSession()
    fake_redis = _Redis()
    app = _patch_common_feed_seams(monkeypatch, db, fake_redis)

    async def run_events(session, *a, **kw):
        if failing_stage == "events":
            session.poison()
            raise RuntimeError("events DB failure")
        return [_card(2)]

    async def run_golf(*a, **kw):
        if failing_stage == "golf":
            db.poison()
            raise RuntimeError("golf DB failure")
        return []

    async def run_concepts(session, *a, **kw):
        if failing_stage == "concepts":
            session.poison()
            raise RuntimeError("concepts DB failure")
        return []

    futures_seen = {"clean": False}

    async def healthy_futures(session, *a, **kw):
        await session.execute("SELECT 1 /* futures */")
        futures_seen["clean"] = True
        return [_future_card(22)]

    monkeypatch.setattr(
        feed_route,
        "_load_personalization_context",
        AsyncMock(return_value=feed_route.PersonalizationContext()),
    )
    monkeypatch.setattr(feed_route, "_score_events", AsyncMock(side_effect=run_events))
    monkeypatch.setattr(feed_route, "enrich_event_team_data", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_score_golf_tournaments", AsyncMock(side_effect=run_golf))
    monkeypatch.setattr(feed_route, "_score_event_concepts", AsyncMock(side_effect=run_concepts))
    monkeypatch.setattr(feed_route, "_score_futures", AsyncMock(side_effect=healthy_futures))
    monkeypatch.setattr(feed_route, "_score_sports_mode_futures", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        feed_route, "apply_discover_display_chain", lambda items, **kw: (items, {})
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get("/api/feed?event_pct=0.25")
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("build_quality") != "degraded"
        assert body.get("degraded_reason") is None
        assert futures_seen["clean"] is True
        assert db.rollback_calls >= 1
        assert db.poisoned is False
    finally:
        await _cleanup_app_overrides(app)


@pytest.mark.asyncio
async def test_golf_base_and_concept_champion_inner_catches_roll_back_session(
    monkeypatch,
):
    db = _PoisonableSession()
    now = datetime.now(timezone.utc)

    async def poisoned_golf_base(session, *_a, **_kw):
        session.poison()
        raise RuntimeError("golf base DB timeout")

    monkeypatch.setitem(
        sys.modules,
        "app.utils.golf_base",
        types.SimpleNamespace(get_golf_base=poisoned_golf_base),
    )
    sink: dict = {}
    items = await feed_route._score_golf_tournaments(
        db, now, None, feed_route.PersonalizationContext(), provenance_sink=sink
    )
    assert items == []
    assert sink["golf"] == "unavailable"
    assert db.rollback_calls == 1
    await db.execute("SELECT 1 /* post golf_base */")

    async def poisoned_build_event(slug, session):
        session.poison()
        raise RuntimeError("concept champion query failed")

    fake_adapter = types.SimpleNamespace(build_event=poisoned_build_event)
    fake_concept_mod = types.SimpleNamespace(
        get_adapter=lambda domain: fake_adapter,
        parse_event_key=lambda key: ("ufc", "test-card"),
    )
    monkeypatch.setitem(sys.modules, "app.utils.event_concept", fake_concept_mod)
    monkeypatch.setattr(
        feed_route, "_read_cached_concept_envelope", AsyncMock(return_value=None)
    )
    champ = await feed_route._resolve_concept_champion(db, "event:ufc:test-card")
    assert champ is None
    assert db.rollback_calls == 2
    await db.execute("SELECT 1 /* post concept_champion */")


@pytest.mark.asyncio
async def test_futures_failure_rolls_back_before_mandatory_human_review(monkeypatch):
    db = _PoisonableSession()
    fake_redis = _Redis()
    app = _patch_common_feed_seams(monkeypatch, db, fake_redis)

    async def broken_futures(session, *a, **kw):
        session.poison()
        raise RuntimeError("futures query exploded")

    review_called = {"ran": False}

    async def checking_review(session, items, **kw):
        await session.execute("SELECT 1 /* discover_review_decisions */")
        review_called["ran"] = True

    monkeypatch.setattr(
        feed_route,
        "_load_personalization_context",
        AsyncMock(return_value=feed_route.PersonalizationContext()),
    )
    monkeypatch.setattr(feed_route, "_score_events", AsyncMock(return_value=[_card(5)]))
    monkeypatch.setattr(feed_route, "enrich_event_team_data", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_score_golf_tournaments", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_event_concepts", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_futures", AsyncMock(side_effect=broken_futures))
    monkeypatch.setattr(
        feed_route, "_score_sports_mode_futures", AsyncMock(side_effect=broken_futures)
    )
    monkeypatch.setattr(
        feed_route, "_apply_manual_review_decisions", AsyncMock(side_effect=checking_review)
    )
    monkeypatch.setattr(
        feed_route, "apply_discover_display_chain", lambda items, **kw: (items, {})
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get("/api/feed?mode=sports")
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("build_quality") == "degraded"
        assert body.get("degraded_reason") == "futures_error"
        assert review_called["ran"] is True
        assert db.rollback_calls >= 1
    finally:
        await _cleanup_app_overrides(app)


@pytest.mark.asyncio
async def test_game_signals_and_projected_pairs_wrapper_failures_roll_back(monkeypatch):
    db = _PoisonableSession()
    fake_redis = _Redis()
    app = _patch_common_feed_seams(monkeypatch, db, fake_redis)

    async def broken_signals(session, items, now):
        session.poison()
        raise RuntimeError("signals read failed")

    monkeypatch.setattr(feed_route, "needs_game_signals", lambda: True)
    monkeypatch.setattr(feed_route, "annotate_game_signals", AsyncMock(side_effect=broken_signals))
    monkeypatch.setattr(
        feed_route,
        "_load_personalization_context",
        AsyncMock(return_value=feed_route.PersonalizationContext()),
    )
    monkeypatch.setattr(feed_route, "_score_events", AsyncMock(return_value=[_card(7)]))
    monkeypatch.setattr(feed_route, "enrich_event_team_data", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_score_golf_tournaments", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_event_concepts", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        feed_route, "_score_futures", AsyncMock(return_value=[_future_card(77)])
    )
    monkeypatch.setattr(feed_route, "_score_sports_mode_futures", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        feed_route, "apply_discover_display_chain", lambda items, **kw: (items, {})
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get("/api/feed?event_pct=0.25")
        assert resp.status_code == 200
        assert db.rollback_calls >= 1
        await db.execute("SELECT 1 /* after game_signals */")
    finally:
        await _cleanup_app_overrides(app)

    # Test _attach_card_projected_pairs wrapper when bounded reader raises
    async def raising_bounded(session, cards, **kw):
        session.poison()
        raise RuntimeError("pair wrapper exploded")

    monkeypatch.setattr(cpp, "read_card_projected_pairs_bounded", raising_bounded)
    ev = SimpleNamespace(
        id=9,
        status="scheduled",
        commence_time=None,
        sport=SimpleNamespace(key="basketball_nba"),
        sport_key="basketball_nba",
    )
    item = {
        "type": "event",
        "data": {
            "id": 9,
            "status": "scheduled",
            "sport": "basketball_nba",
            "current_odds": {},
        },
    }
    await feed_route._attach_card_projected_pairs(db, [item], [ev])
    await db.execute("SELECT 1 /* after _attach_card_projected_pairs */")


@pytest.mark.asyncio
async def test_savepoint_aborts_in_card_projected_pair_pregame_and_size_lookup_roll_back(
    monkeypatch,
):
    # 1) read_card_projected_pairs_bounded: poisoned session on aborted batch
    db_cpp = _PoisonableSession()
    monkeypatch.setattr(cpp, "card_projection_cache_enabled", lambda: False)

    async def aborting_uncached(session, wanted, **kw):
        session.poison()
        raise RuntimeError("SSL drop mid-batch")

    monkeypatch.setattr(cpp, "_read_card_projected_pairs_uncached", aborting_uncached)
    pairs = await cpp.read_card_projected_pairs_bounded(
        db_cpp,
        [{"id": 101, "served_status": "scheduled", "sport_key": "basketball_nba"}],
        timeout_ms=500,
    )
    assert pairs == {}
    assert db_cpp.rollback_calls == 1
    await db_cpp.execute("SELECT 1 /* after card_projected_pair abort */")

    # 2) read_pregame_projections: savepoint rollback failure leaves session dead unless unwound
    db_pp = _PoisonableSession(fail_savepoint_rollback=True)

    async def fail_on_sql(stmt, *a, **kw):
        if "odds_snapshots" in str(stmt).lower():
            db_pp.poison()
            raise RuntimeError("connection lost during pregame query")
        return MagicMock()

    db_pp.execute = AsyncMock(side_effect=fail_on_sql)
    now = datetime.now(timezone.utc)
    ev = SimpleNamespace(
        id=202,
        status="completed",
        sport=SimpleNamespace(key="americanfootball_nfl"),
        sport_key="americanfootball_nfl",
        commence_time=now,
        commence_time_source="odds_api",
        event_tags=[],
        period="Final",
        winning_team="Home",
    )
    answers = await pp.read_pregame_projections(
        db_pp, [ev], lambda e: "americanfootball_nfl", timeout_ms=500
    )
    assert answers[202][pp.UNAVAILABLE_KEY] == pp.REASON_READ_FAILED
    assert db_pp.rollback_calls == 1
    assert db_pp.poisoned is False

    # 3) sports_live_size_lookup: savepoint begin failure poisons session unless unwound
    db_sz = _PoisonableSession(fail_begin_nested=True)
    scores = await feed_route._load_live_sports_size_scores(
        db_sz, [_card(303)], timeout_ms=500
    )
    assert scores == {}
    assert db_sz.rollback_calls == 1
    await db_sz.execute("SELECT 1 /* after sports_live_size_lookup abort */")


@pytest.mark.asyncio
async def test_rollback_helper_skips_non_db_errors_but_rolls_back_db_errors_and_invalid_sessions():
    # Plain non-DB Python error on a healthy session -> zero rollback SQL (#10534/#10574)
    healthy_db = SimpleNamespace(is_active=True, rollback=AsyncMock())
    await feed_route._rollback_feed_session_after_stage_error(
        healthy_db, stage="events", exc=RuntimeError("scoring bug")
    )
    healthy_db.rollback.assert_not_awaited()

    # SQLAlchemyError on an otherwise active-looking session -> still rolls back
    sa_err_db = SimpleNamespace(is_active=True, rollback=AsyncMock())
    await feed_route._rollback_feed_session_after_stage_error(
        sa_err_db,
        stage="events",
        exc=InvalidRequestError("Can't reconnect until invalid transaction is rolled back"),
    )
    sa_err_db.rollback.assert_awaited_once()

    # Invalidated session (`is_active == False`) -> always rolls back regardless of exc type
    invalid_db = SimpleNamespace(is_active=False, rollback=AsyncMock())
    await feed_route._rollback_feed_session_after_stage_error(
        invalid_db, stage="events", exc=RuntimeError("wrapped error")
    )
    invalid_db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_rollback_helper_propagates_cancellation_and_tolerates_sync_mock():
    cancelling_db = SimpleNamespace(
        rollback=AsyncMock(side_effect=asyncio.CancelledError())
    )
    with pytest.raises(asyncio.CancelledError):
        await feed_route._rollback_feed_session_after_stage_error(
            cancelling_db, stage="events"
        )

    sync_mock_db = MagicMock()
    sync_mock_db.rollback.return_value = None
    await feed_route._rollback_feed_session_after_stage_error(
        sync_mock_db, stage="events"
    )
    sync_mock_db.rollback.assert_called_once()


@pytest.mark.asyncio
async def test_fingerprint_timeout_with_is_active_true_rolls_back_so_same_build_returns_futures(
    monkeypatch,
):
    """#14819 Ask 3: fingerprint timeout leaves AsyncSession.is_active=True yet poisoned;
    feed_collections_cache_fingerprint must still roll back so the same build returns futures.
    """
    from app.utils import feed_collections as fc
    from app.utils import pregame_projection as pp

    fc._reset_fingerprint_cache_for_tests()
    db = _PoisonableSession()
    fake_redis = _Redis()
    app = _patch_common_feed_seams(monkeypatch, db, fake_redis)

    base_execute = db.execute.side_effect

    async def timeout_on_fingerprint(stmt, *args, **kwargs):
        if "FROM containers" in str(stmt):
            db.poison(keep_is_active=True)
            await asyncio.sleep(1.0)
        return await base_execute(stmt, *args, **kwargs)

    db.execute = AsyncMock(side_effect=timeout_on_fingerprint)
    monkeypatch.setattr(fc, "FINGERPRINT_READ_BUDGET_SECONDS", 0.05)
    monkeypatch.setattr(fc, "feed_collections_enabled", lambda **kw: True)
    monkeypatch.setattr(
        "app.utils.theme_collection_ref.theme_collection_refs_enabled",
        lambda **kw: False,
    )
    monkeypatch.setattr(
        "app.utils.theme_collection_ref.read_published_themes",
        AsyncMock(return_value=SimpleNamespace(fingerprint=lambda: None)),
    )

    futures_seen = {"clean": False}

    async def healthy_events(session, *a, **kw):
        await session.execute("SELECT 1 /* events after fp timeout */")
        return [_card(10)]

    async def healthy_futures(session, *a, **kw):
        await session.execute("SELECT 1 /* futures after fp timeout */")
        futures_seen["clean"] = True
        return [_future_card(42)]

    monkeypatch.setattr(feed_route, "_load_personalization_context", AsyncMock(return_value=feed_route.PersonalizationContext()))
    monkeypatch.setattr(feed_route, "_score_events", AsyncMock(side_effect=healthy_events))
    monkeypatch.setattr(feed_route, "enrich_event_team_data", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_score_golf_tournaments", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_event_concepts", AsyncMock(return_value=[]))
    monkeypatch.setattr(feed_route, "_score_futures", AsyncMock(side_effect=healthy_futures))
    monkeypatch.setattr(feed_route, "_score_sports_mode_futures", AsyncMock(return_value=[]))
    monkeypatch.setattr(fc, "add_feed_collections", AsyncMock(side_effect=lambda _db, items, **kw: items))
    monkeypatch.setattr(pp, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(
        feed_route, "apply_discover_display_chain", lambda items, **kw: (items, {})
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get("/api/feed?event_pct=0.25")
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("build_quality") != "degraded"
        assert body.get("degraded_reason") is None
        assert futures_seen["clean"] is True
        assert any(item.get("type") == "futures" for item in body.get("items", []))
        assert db.rollback_calls >= 1
        assert db.poisoned is False
    finally:
        fc._reset_fingerprint_cache_for_tests()
        await _cleanup_app_overrides(app)


@pytest.mark.asyncio
async def test_score_events_expunges_orm_rows_before_projected_pairs_rollback(
    monkeypatch,
):
    """#14819 Ask 4 audit: _expunge_feed_orm_rows detaches events before
    _attach_card_projected_pairs so an outer rollback there cannot expire e.id
    before _attach_pregame_projections reads it.
    """
    call_order: list[str] = []
    monkeypatch.setattr(
        feed_route,
        "_expunge_feed_orm_rows",
        lambda _db, _rows: call_order.append("expunge"),
    )
    monkeypatch.setattr(
        feed_route,
        "_attach_card_projected_pairs",
        AsyncMock(side_effect=lambda *_a, **_kw: call_order.append("pairs")),
    )
    monkeypatch.setattr(
        feed_route,
        "_attach_pregame_projections",
        AsyncMock(side_effect=lambda *_a, **_kw: call_order.append("pregame")),
    )

    # Verify ordering directly in feed_route._score_events source block as a fast guard.
    import inspect

    src = inspect.getsource(feed_route._score_events)
    idx_expunge = src.index("_expunge_feed_orm_rows(db, events)")
    idx_pairs = src.index("await _attach_card_projected_pairs(")
    idx_pregame = src.index("await _attach_pregame_projections(")
    assert idx_expunge < idx_pairs < idx_pregame
    assert call_order == []
