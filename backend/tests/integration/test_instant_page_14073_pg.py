"""Real /search and /typeahead over an isolated PostgreSQL schema."""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
CASES = {
    "niners": "San Francisco 49ers championship",
    "wolves": "Minnesota Timberwolves championship",
    "mahommes": "Patrick Mahomes MVP winner",
    "wemby": "Victor Wembanyama MVP winner",
    "gta 6": "Grand Theft Auto VI release",
    "fed cut": "Federal Reserve rate cut",
    "oscars": "Academy Awards best picture",
}


@pytest.mark.asyncio
@pytest.mark.skipif(not DB_URL, reason="requires SEARCH_TEST_DATABASE_URL")
async def test_alias_recall_and_headline_on_both_http_readers(monkeypatch):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base, get_db, get_db_rw

    engine = create_async_engine(DB_URL)
    schema = "instant_" + uuid4().hex
    now = datetime.now(UTC)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.execute(text(f"SET LOCAL search_path TO {schema},public"))
            await conn.run_sync(Base.metadata.create_all)
            async with AsyncSession(
                bind=conn,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as db:
                for i, title in enumerate(CASES.values()):
                    for j, (status, delta, tier) in enumerate(
                        [
                            ("open", 14, 1),
                            ("open", 14, 5),
                            ("closed", 14, 1),
                            ("open", -1, 1),
                        ]
                    ):
                        m = FuturesMarket(
                            source="polymarket",
                            external_id=f"sample-{i}-{j}",
                            name=title + ["", " prop", " settled", " expired"][j],
                            market_tier=tier,
                            volume=1000 * (j + 1),
                            status=status,
                            resolution_date=now + timedelta(days=delta),
                        )
                        db.add(m)
                        await db.flush()
                        for answer, p in [("Yes", 0.45), ("No", 0.55)]:
                            db.add(
                                FuturesOutcome(
                                    market_id=m.id,
                                    name=answer,
                                    current_probability=p,
                                    external_id=m.external_id + answer,
                                )
                            )
                await db.commit()

            async def override():
                async with AsyncSession(
                    bind=conn, join_transaction_mode="create_savepoint"
                ) as session:
                    yield session

            for dep in (get_db, get_db_rw):
                monkeypatch.setitem(app.dependency_overrides, dep, override)
            monkeypatch.setitem(
                app.dependency_overrides, get_optional_user, lambda: None
            )

            def no_cache():
                raise RuntimeError("Cold search")

            monkeypatch.setattr("app.tasks.redis_state.get_redis_client", no_cache)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                for query, expected in CASES.items():
                    for path in ("search", "typeahead"):
                        response = await http.get(
                            "/api/events/" + path, params={"q": query}
                        )
                        assert response.status_code == 200
                        data = response.json()
                        if path == "search":
                            assert data["pagination"]["page"] == 1
                            names = [r["name"] for r in data["futures"]]
                        else:
                            assert len(data["suggestions"]) <= 7
                            names = [
                                r["text"]
                                for r in data["suggestions"]
                                if r["type"] == "futures"
                            ]
                        assert names and names[0] == expected, (path, query, names)
                        assert not any(
                            n.endswith(("settled", "expired")) for n in names
                        )
    finally:
        await engine.dispose()
