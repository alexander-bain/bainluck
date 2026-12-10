"""Cincinnati Search finds the reviewed relationships, with real local SQL."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Entity, FuturesMarket, FuturesOutcome, MarketEntity
from app.utils.city_entity_ties import CITY_TIE_KEY, reviewed_cincinnati_ties
from tests.integration import test_search_recall_contract as recall

search = recall.search
seeded_db = recall.seeded_db

pytestmark = [
    pytest.mark.skipif(
        not recall.DB_URL, reason="requires the real-Postgres search fixture"
    ),
    pytest.mark.asyncio,
]

SUBJECTS = (
    "Mara Quill",
    "Port City 88ers",
    "Lake Bluff Pines",
    "Kit Nacre",
    "Drew Ash",
    "Piper Lake",
    "Sage Finch",
    "Linden Rowe",
    "Nico Dune",
)


async def _market(
    db: AsyncSession,
    entity: Entity,
    title: str,
    *,
    status: str = "open",
    volume: int = 10_000,
) -> int:
    market = FuturesMarket(
        source="kalshi",
        external_id=f"CU-TEST-{title}",
        name=title,
        market_type="claim",
        status=status,
        volume=volume,
    )
    db.add_all([entity, market])
    await db.flush()
    for name, probability in (("Yes", 0.48), ("No", 0.52)):
        db.add(
            FuturesOutcome(
                market_id=market.id,
                name=name,
                external_id=f"{market.external_id}-{name}",
                current_probability=probability,
            )
        )
    db.add(
        MarketEntity(
            market_id=market.id,
            entity_id=entity.id,
            rule="fixture_review",
            confidence=0.95,
        )
    )
    return market.id


@pytest.fixture
async def city_markets(seeded_db):
    _engine, maker = seeded_db
    expected = {}
    reviewed = reviewed_cincinnati_ties()
    async with maker() as db:
        for (qid, record), subject in zip(reviewed.items(), SUBJECTS, strict=True):
            entity = Entity(
                kind=record["kind"],
                canonical_name=subject,
                wikidata_id=qid,
                entity_metadata={CITY_TIE_KEY: record[CITY_TIE_KEY]},
            )
            mid = await _market(db, entity, f"{subject} on the river")
            expected[mid] = {
                **record[CITY_TIE_KEY],
                "wikidata_id": qid,
                "entity": subject,
            }
            if subject == SUBJECTS[0]:
                dominant = entity
        outsider = Entity(
            kind="person",
            canonical_name="Cincinnati Mara Quill",
            wikidata_id="Q900000000",
            entity_metadata=dominant.entity_metadata,
        )
        namesake_id = await _market(db, outsider, "The river namesake wins")
        closed_id = await _market(db, dominant, "The expired award", status="resolved")
        for hour in range(12):
            mid = await _market(
                db, dominant, f"Port City arrival after hour {hour}", volume=100_000
            )
            expected[mid] = {
                **dominant.entity_metadata[CITY_TIE_KEY],
                "wikidata_id": dominant.wikidata_id,
                "entity": dominant.canonical_name,
            }
        await db.commit()
    return expected, namesake_id, closed_id


async def test_cincinnati_brings_in_every_reviewed_identity_with_its_source_and_date(
    city_markets, search
):
    expected, _namesake_id, _closed_id = city_markets
    response = await search("  Cincinnati  ", debug_timing=True)
    found = {
        row["id"]: row["city_connections"]
        for row in response["futures"]
        if row.get("city_connections")
    }
    assert {tie["wikidata_id"] for ties in found.values() for tie in ties} == set(
        reviewed_cincinnati_ties()
    )
    assert found == {mid: [expected[mid]] for mid in found}


async def test_city_ties_exclude_namesakes_and_closed_markets_and_scope_to_city_search(
    city_markets, search
):
    _expected, namesake_id, closed_id = city_markets
    city = await search("Cincinnati", debug_timing=True)
    assert {namesake_id, closed_id}.isdisjoint(row["id"] for row in city["futures"])

    normal = await search("Mara Quill", debug_timing=True)
    assert normal["futures"]
    assert all("city_connections" not in row for row in normal["futures"])
