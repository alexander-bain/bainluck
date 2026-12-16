"""840: D (b) — Real-Postgres savepoint isolation when a search completions stage times out."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.routes.events as events_route

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL or TEST_DATABASE_URL for real-Postgres test",
    ),
]


@pytest.fixture
async def pg_maker():
    import app.models.models  # noqa: F401
    from app.models.models import Event, FuturesMarket, Sport, Team, Venue
    from app.services.database import Base

    tables = [
        Sport.__table__,
        Venue.__table__,
        Team.__table__,
        Event.__table__,
        FuturesMarket.__table__,
    ]
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables, checkfirst=True)
        )

    uid = uuid4().hex[:8]
    now = datetime.now(timezone.utc)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        sport = Sport(key=f"soccer_comp_{uid}", name="English Premier League", group="Soccer")
        db.add(sport)
        await db.flush()

        team = Team(
            sport_id=sport.id,
            name="Tavora Athletic",
            slug=f"tavora-athletic-{uid}",
        )
        futures_row = FuturesMarket(
            source="polymarket",
            external_id=f"pg-comp-futures-{uid}",
            name="Tavora Cup winner",
            status="open",
            resolution_date=now + timedelta(days=10),
        )
        event_row = Event(
            sport_id=sport.id,
            external_id=f"pg-comp-event-{uid}",
            home_team_name="Harbor Rovers",
            away_team_name="Tavora FC",
            commence_time=now + timedelta(days=1),
            status="scheduled",
        )
        db.add_all([team, futures_row, event_row])
        await db.commit()
        sport_id, team_id, futures_id, event_id = (
            sport.id,
            team.id,
            futures_row.id,
            event_row.id,
        )

    yield maker

    async with maker() as db:
        await db.execute(delete(Event).where(Event.id == event_id))
        await db.execute(delete(FuturesMarket).where(FuturesMarket.id == futures_id))
        await db.execute(delete(Team).where(Team.id == team_id))
        await db.execute(delete(Sport).where(Sport.id == sport_id))
        await db.commit()
    await engine.dispose()


async def test_team_stage_timeout_rolls_back_savepoint_and_returns_later_stages_pg(pg_maker):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db

    real_timeout_helper = events_route._apply_search_statement_timeout
    calls = 0

    async def tight_first_timeout(db, deadline=None, bound_ms=None):
        nonlocal calls
        calls += 1
        # Force a 10 ms budget only on the team stage so pg_sleep(0.05) triggers SQLSTATE 57014
        # without risking flaky timeouts on the healthy futures and events stages.
        stage_bound = 10 if calls == 1 else (bound_ms or 1200)
        return await real_timeout_helper(db, deadline, bound_ms=stage_bound)

    async def override_get_db():
        async with pg_maker() as session:
            real_execute = session.execute

            async def wrapped_execute(stmt, *args, **kwargs):
                sql_str = str(stmt)
                if "FROM teams" in sql_str:
                    # Trigger a real Postgres statement_timeout cancellation inside the active transaction.
                    await real_execute(text("SELECT pg_sleep(0.05)"))
                return await real_execute(stmt, *args, **kwargs)

            session.execute = wrapped_execute  # type: ignore[method-assign]
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        with patch.object(events_route, "_apply_search_statement_timeout", side_effect=tight_first_timeout):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.get("/api/events/search/completions", params={"q": "Ta"})
                assert resp.status_code == 200, resp.text
                texts = [row["text"] for row in resp.json()["completions"]]
                assert "Tavora Cup winner" in texts
                assert "Tavora FC at Harbor Rovers" in texts
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_optional_user, None)


async def test_slow_stages_cap_to_remaining_deadline_and_shed_pg(pg_maker):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db

    real_timeout_helper = events_route._apply_search_statement_timeout
    applied_bounds: list[int] = []

    async def recording_timeout(db, deadline=None, bound_ms=None):
        applied_bounds.append(int(bound_ms))
        return await real_timeout_helper(db, deadline, bound_ms=bound_ms)

    async def override_get_db():
        async with pg_maker() as session:
            real_execute = session.execute

            async def wrapped_execute(stmt, *args, **kwargs):
                sql_str = str(stmt)
                if "SET LOCAL" not in sql_str and ("FROM teams" in sql_str or "FROM futures_markets" in sql_str or "FROM events" in sql_str):
                    await real_execute(text("SELECT pg_sleep(1.3)"))
                return await real_execute(stmt, *args, **kwargs)

            session.execute = wrapped_execute  # type: ignore[method-assign]
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        t0 = time.monotonic()
        with patch.object(events_route, "_apply_search_statement_timeout", side_effect=recording_timeout):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.get("/api/events/search/completions", params={"q": "Ta"})
        elapsed = time.monotonic() - t0
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"query": "Ta", "completions": []}
        assert elapsed < 2.0, f"expected request near 1.5s deadline, took {elapsed:.2f}s"
        assert len(applied_bounds) == 2, f"expected 3rd stage shed, got bounds {applied_bounds}"
        assert applied_bounds[0] == 1200
        assert 50 <= applied_bounds[1] <= 400
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_optional_user, None)
