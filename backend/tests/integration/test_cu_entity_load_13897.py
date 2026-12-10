"""Exercise the screened loader against a migrated, disposable Unix-socket database."""

import os
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models import Entity, FuturesMarket, MarketEntity
from app.utils.city_entity_ties import CITY_TIE_KEY
from scripts.load_cu_entity_seed import apply_seed, input_hashes

SOCKET = os.environ.get("CU_LOAD_TEST_SOCKET")
pytestmark = pytest.mark.skipif(not SOCKET, reason="requires local PostgreSQL fixture")
SPORT = "americanfootball_nfl"


@pytest.fixture
async def db():
    socket_path = Path(SOCKET)
    assert socket_path.is_absolute() and (socket_path / ".s.PGSQL.55463").is_socket()
    engine = create_async_engine(
        f"postgresql+asyncpg://bainluck_fixture@:55463/cu_loader_tests?host={socket_path}"
    )
    try:
        async with AsyncSession(engine) as session:
            try:
                yield session
            finally:
                await session.rollback()
    finally:
        await engine.dispose()


def _row(market, item, person):
    return {
        "market_id": market.id,
        "wikidata_id": item,
        "label": person,
        "kind": "person",
        "category": "football",
        "status": "sure",
        "surfaces": [person],
        "rules": ["fixture_match"],
    }


async def test_load_is_idempotent_prefers_item_id_and_holds_ambiguous_names(db):
    bound = Entity(
        kind="person",
        canonical_name="Marabel Quill",
        sport_key=SPORT,
        wikidata_id="Q900000001",
        entity_metadata={"fixture_key": "keep this"},
    )
    misleading = Entity(kind="person", canonical_name="Mara Quill", sport_key=SPORT)
    twins = [
        Entity(kind="person", canonical_name="Kit Nacre", sport_key=SPORT)
        for _ in range(2)
    ]
    markets = [
        FuturesMarket(
            source="kalshi", external_id=f"CU-FIXTURE-{i}", name=f"Port City market {i}"
        )
        for i in range(3)
    ]
    db.add_all([bound, misleading, *twins, *markets])
    await db.flush()
    seed = [
        _row(markets[0], "Q900000001", "Mara Quill"),
        _row(markets[1], "Q900000002", "Kit Nacre"),
        _row(markets[2], "Q900000003", "Drew Ash"),
    ]
    reviewed = {
        "Q900000001": {
            "kind": "person",
            CITY_TIE_KEY: {
                "city_id": "Q900000004",
                "city": "Port City",
                "connection": "Born in Port City",
                "source": "https://example.test/PortCity",
                "as_of": "2024-12-04",
            },
        }
    }
    digest = input_hashes(seed, [])["screened_seed"]

    first = await apply_seed(db, seed, digest, reviewed)
    assert first["counts"] == {"matched": 1, "new": 1, "ambiguous": 1, "linked": 2}
    assert first["rows_written"]["entities"] == 2
    assert first["rows_written"]["market_entities"] == 2
    assert first["ambiguous"] == [
        {
            "wikidata_id": "Q900000002",
            "reason": "multiple_registry_matches",
            "candidate_ids": sorted([entity.id for entity in twins]),
        }
    ]
    assert (
        await db.scalar(
            select(MarketEntity.entity_id).where(
                MarketEntity.market_id == markets[0].id
            )
        )
        == bound.id
    )
    assert (
        await db.scalar(
            select(MarketEntity.entity_id).where(
                MarketEntity.market_id == markets[1].id
            )
        )
        is None
    )
    assert (
        await db.scalar(select(Entity.wikidata_id).where(Entity.id == misleading.id))
        is None
    )
    assert await db.scalar(
        select(Entity.entity_metadata).where(Entity.id == bound.id)
    ) == {
        "fixture_key": "keep this",
        CITY_TIE_KEY: reviewed["Q900000001"][CITY_TIE_KEY],
    }

    second = await apply_seed(db, seed, digest, reviewed)
    assert second["rows_written"] == {
        "entities": 0,
        "entity_aliases": 0,
        "market_entities": 0,
    }
    assert (
        await db.scalar(
            select(func.count())
            .select_from(Entity)
            .where(Entity.wikidata_id == "Q900000003")
        )
        == 1
    )

    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(
                Entity(
                    kind="person", canonical_name="Other name", wikidata_id="Q900000003"
                )
            )
            await db.flush()
