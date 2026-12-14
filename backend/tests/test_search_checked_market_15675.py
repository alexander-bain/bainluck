"""The ordinary search is the fallback whenever CU cannot prove one match."""

import os
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.utils.search_checked_market import CheckedMarket, checked_market

MATCH = CheckedMarket(11, "Solstice Observatory first light")
OTHER = CheckedMarket(12, "Skywatch debut attendance")
UNPRICED = CheckedMarket(14, "Beacon signal")


def test_no_guess_on_missing_broken_or_ambiguous_index(caplog):
    app = FastAPI()
    request = Request({"type": "http", "app": app})
    query = "fictional private input"
    assert checked_market(request, query) is None
    for value in (
        [],
        [MATCH, OTHER],
        [None],
        [CheckedMarket(0, "x")],
        [CheckedMarket(1, "")],
        [CheckedMarket(1, "a" * 301)],
        [CheckedMarket(True, "Title")],
    ):
        app.state.checked_market_lookup = lambda _: value
        assert checked_market(request, query) is None

    def broken(q):
        raise ValueError(q)

    app.state.checked_market_lookup = broken
    assert checked_market(request, query) is None
    assert query not in caplog.text
    app.state.checked_market_lookup = lambda _: [MATCH]
    assert checked_market(request, query) == MATCH
    assert checked_market(request, "a" * 4097) is None


def test_stable_first_no_resurrection_and_separate_cache():
    rows = [SimpleNamespace(id=i, name=str(i)) for i in (2, 4, 8)]
    assert MATCH.lead(rows) is rows
    stale = CheckedMarket(11, "Superseded")
    rows.append(SimpleNamespace(id=MATCH.market_id, name=MATCH.title))
    assert stale.lead(rows) is rows
    assert [m.id for m in MATCH.lead(rows)] == [11, 2, 4, 8]
    assert [m.id for m in rows] == [2, 4, 8, 11]
    assert MATCH.cache_suffix != stale.cache_suffix != OTHER.cache_suffix


@pytest.mark.skipif(
    not os.getenv("SEARCH_TEST_DATABASE_URL"), reason="Search PostgreSQL fixture"
)
@pytest.mark.asyncio
async def test_real_route_missing_market_can_lead_and_abstention_preserves_bytes(
    monkeypatch,
):
    from app.dependencies.auth import get_optional_user
    from app.models import FuturesMarket, FuturesOutcome
    from app.routes import events
    from app.services import database

    engine = create_async_engine(os.environ["SEARCH_TEST_DATABASE_URL"])
    app = FastAPI()
    app.include_router(events.router, prefix="/api/events")
    schema = "checked_" + uuid4().hex
    monkeypatch.setattr(events, "search_response_cache_enabled", lambda: False)
    monkeypatch.setattr(events, "_record_search_query", lambda *a, **kw: None)
    monkeypatch.setattr(events, "search_parallel_stages_enabled", lambda: False)
    try:
        async with engine.connect() as conn:
            # Roll back the private schema and its seed on exit.
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.execute(text(f"SET LOCAL search_path TO {schema}, public"))
            await conn.run_sync(database.Base.metadata.create_all, checkfirst=False)
            maker = async_sessionmaker(conn, expire_on_commit=False)
            async with maker() as session:
                for m, status in [
                    (MATCH, "open"),
                    (OTHER, "open"),
                    (UNPRICED, "open"),
                    (CheckedMarket(13, "Harbor lights"), "closed"),
                ]:
                    session.add(
                        FuturesMarket(
                            id=m.market_id,
                            external_id=str(m.market_id),
                            source="kalshi",
                            name=m.title,
                            status=status,
                            volume=1000,
                            llm_sport_category="science",
                        )
                    )
                    await session.flush()
                    session.add(
                        FuturesOutcome(
                            market_id=m.market_id,
                            name="Yes",
                            external_id=f"fiction-{m.market_id}",
                            current_probability=None if m == UNPRICED else 0.63,
                        )
                    )
                await session.commit()

            async def bind():
                async with maker() as session:
                    yield session

            app.dependency_overrides[database.get_db] = bind
            app.dependency_overrides[database.get_db_rw] = bind
            app.dependency_overrides[get_optional_user] = lambda: None
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:

                async def search():
                    response = await client.get(
                        "/api/events/search", params={"q": "skywatch debut"}
                    )
                    assert response.status_code == 200
                    return response

                original = await search()
                assert [m["id"] for m in original.json()["futures"]] == [12]
                app.state.checked_market_lookup = lambda q: [MATCH]
                promoted = (await search()).json()["futures"]
                assert [m["id"] for m in promoted] == [11, 12]
                assert promoted[1] == original.json()["futures"][0]
                for matches in (
                    [],
                    [MATCH, OTHER],
                    [UNPRICED],
                    [CheckedMarket(13, "Harbor lights")],
                    [CheckedMarket(11, "Old title")],
                ):
                    app.state.checked_market_lookup = lambda q: matches
                    assert (await search()).content == original.content
    finally:
        await engine.dispose()
