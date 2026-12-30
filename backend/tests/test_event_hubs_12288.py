"""Deterministic worker → discovery → detail replay. No network or hosted services."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models.models import Entity, FuturesMarket, FuturesOutcome, RankingJudgment
from app.routes.containers import get_container
from app.tasks import container_proposer as task
from app.utils import event_hubs as hubs
from app.utils import event_relations, feed_collections, search_collections, theme_collection_ref
from app.utils.container_proposer import normalize_market_record
from app.utils.event_relations import enrich_event_relations

NOW = datetime(2032, 1, 8, 20, tzinfo=UTC)
CLEAN = (frozenset(), {}, True, True)
FIELD = [("North", 0.4), ("East", 0.32), ("West", 0.28)]
LADDER = [("Under 5", 0.2), ("5-9", 0.36), ("10+", 0.44)]
PAIR = [("North", 0.56), ("East", 0.44)]
CLAIM = [("No", 0.61), ("Yes", 0.39)]


def fixtures():
    """Two unrelated editions, one linked via series, the other via CU subjects."""
    playoffs = [
        ("Super Bowl champion", [("South", 0.2), ("West", 0.23), ("East", 0.26), ("North", 0.31)]),
        ("First round leader", FIELD),
        ("Semifinal leader", FIELD),
        ("Winning margin", LADDER),
        ("First round matchup", PAIR),
        ("Semifinal matchup", [("South", 0.42), ("West", 0.58)]),
        ("Will North go unbeaten?", CLAIM),
    ]
    awards = [
        ("Best picture", [("Nightingale", 0.3), ("Ember", 0.28), ("Snow", 0.24), ("Blue", 0.18)]),
        ("Best director", [("Ada", 0.36), ("Kim", 0.33), ("Lou", 0.31)]),
        ("Best score", [("Ember", 0.31), ("Blue", 0.29), ("Snow", 0.40)]),
        ("Total awards", LADDER),
        ("Head to head", [("Blue", 0.51), ("Ember", 0.49)]),
        ("Will Ada win twice?", CLAIM),
    ]
    for i, (name, options) in enumerate(playoffs + awards, 1):
        sport = i <= len(playoffs)
        meta = {
            "discover_llm": {
                "schema_version": 2,
                "frame": {
                    "window_date": "2032",
                    "measure": "ranking",
                    "horizon_kind": "annual",
                },
            }
        }
        if sport:
            meta.update(series_id="series-a", series_title="Super Bowl playoffs", season="2032")
            if len(options) == 2 and options != CLAIM:
                meta["venue_game_start"] = (NOW + timedelta(days=i)).isoformat()
        else:
            meta["cu_entity_links"] = {"batch": "test", "title": [1], "options": []}
            if name == "Best director":
                meta["cu_entity_links"]["options"] = [2]
            elif options == CLAIM:
                meta["cu_entity_links"]["title"].append(2)
        yield {
            "id": i,
            "external_id": str(i),
            "status": "open",
            "source": "kalshi",
            "category": "sports" if sport else "awards",
            "name": name,
            "market_metadata": meta,
            "resolution_date": NOW + timedelta(days=30),
            "mutually_exclusive": True,
            "volume_24h": 29000 + i,
            "image_url": "https://example.invalid/stock.jpg",
            "outcomes": [
                {
                    "id": 10 * i + j,
                    "market_id": i,
                    "external_id": str(j),
                    "name": option,
                    "current_probability": prob,
                    "last_updated": NOW - timedelta(minutes=4),
                }
                for j, (option, prob) in enumerate(options)
            ],
        }


class Store(dict):
    def set(self, key, value, *, ex):
        assert ex > 0
        self[key] = value


@pytest.fixture
async def replay(monkeypatch):
    # Use the API's real reader binding, including reads outside a request.
    from app.main import app

    assert app.routes and event_relations.hub_reader is hubs
    # Real ORM reads, in-memory SQLite storage. Only the unrelated coverage graph,
    # wall clock, external licence registry and Redis transport are substituted.
    engine = create_engine("sqlite://")
    with Session(engine) as sql:
        for model in (Entity, FuturesMarket, FuturesOutcome, RankingJudgment):
            table = model.__table__
            names = ", ".join(f'"{c.name}"' for c in table.columns)
            sql.connection().exec_driver_sql(f'CREATE TABLE "{table.name}" ({names})')
        sql.execute(
            insert(Entity),
            [
                {"id": 1, "kind": "event_concept", "canonical_name": "Oscars"},
                {"id": 2, "kind": "person", "canonical_name": "Ada"},
            ],
        )
        for row in fixtures():
            legs = row.pop("outcomes")
            sql.execute(insert(FuturesMarket), row)
            sql.execute(insert(FuturesOutcome), legs)
        db = SimpleNamespace(
            bind=engine,
            execute=AsyncMock(side_effect=sql.execute),
            close=AsyncMock(),
            rollback=AsyncMock(),
        )
        store = Store()
        client = SimpleNamespace(get=AsyncMock(side_effect=store.get))
        monkeypatch.setattr(
            hubs.request_cache, "get_shared_async_redis", AsyncMock(return_value=client)
        )
        monkeypatch.setattr(theme_collection_ref, "_default_session_factory", lambda: db)
        monkeypatch.setattr(task, "load_covered_market_ids", AsyncMock(return_value=set()))
        monkeypatch.setattr(task, "load_covered_public_set_names", AsyncMock(return_value=set()))
        monkeypatch.setattr(hubs, "_now", lambda: NOW)
        licence = {"status": "PASS", "exam_receipt": "test-only"}
        monkeypatch.setattr(
            hubs.grouping_licence_registry,
            "load_grouping_licences",
            lambda **kwargs: {"kinds": {"series_hub": licence}},
        )
        for flag in (
            "CONTAINERS_READ_ENABLED",
            "CONTAINER_DISCOVERY_ENABLED",
            "AUTO_EVENT_HUBS_ENABLED",
        ):
            monkeypatch.setenv(flag, "true")
        default_released = hubs.OWNER_RELEASED_EVENT_HUB_SLUGS
        hub_markets = list(fixtures())
        await hubs.enrich_event_relations(db, hub_markets)
        fixture_pages = propose(hub_markets)
        fixture_slugs = frozenset(p["slug"] for p in fixture_pages)
        assert len(fixture_slugs) == 2
        monkeypatch.setattr(hubs, "OWNER_RELEASED_EVENT_HUB_SLUGS", fixture_slugs)

        async def run():
            return await task.run_nightly_container_proposer(
                session=db, now=NOW, redis_client=store
            )

        yield SimpleNamespace(
            db=db,
            sql=sql,
            store=store,
            run=run,
            licence=licence,
            default_released=default_released,
            fixture_slugs=fixture_slugs,
            fixture_pages=fixture_pages,
        )
    engine.dispose()


async def test_worker_to_both_surfaces_and_detail(replay, monkeypatch):
    monkeypatch.delenv("AUTO_EVENT_HUBS_ENABLED")
    before = await replay.run()
    assert before["event_hubs_staged"] == 2
    assert before["event_hubs_published"] == before["live_collections_count"] == 0
    assert not await hubs.published_hubs()
    monkeypatch.setenv("AUTO_EVENT_HUBS_ENABLED", "true")
    assert not await hubs.published_hubs()  # Enabling alone never releases a deck.
    after = await replay.run()
    assert after["status"] == "complete"
    assert after["event_hubs_published"] == 2
    assert before["deck_id"] == after["deck_id"]
    pages = await hubs.published_hubs()
    assert {p["title"]: p["market_count"] for p in pages} == {"Super Bowl playoffs": 7, "Oscars": 6}
    assert "probability" not in replay.store[hubs.INDEX_KEY]
    monkeypatch.setattr(
        feed_collections, "_stored_collections_fingerprint", AsyncMock(return_value="base")
    )
    for page in pages:
        slug = page["slug"]
        assert hubs.SLUG.fullmatch(slug)
        assert [s["level"] for s in page["sections"]] == [
            "headline",
            "fields",
            "comparisons",
            "schedule",
            "related",
        ]
        assert "stock.jpg" not in json.dumps(page)
        assert page["state"] == "published"
        ids = page["covered_market_ids"]
        assert len(ids) == len(set(ids)) == len(page["members"])
        for link in page["members"]:
            assert replay.sql.get(FuturesMarket, link["id"]) is not None
            assert link["href"] == f"/futures/{link['id']}"
        fingerprint = await feed_collections.feed_collections_cache_fingerprint(replay.db)
        assert fingerprint.startswith("base:events:")
        anchor = {"type": "futures", "score": 7, "data": {"id": ids[0]}}
        deck = await feed_collections.add_feed_collections(
            replay.db, [anchor], rank_key=lambda x: x["score"]
        )
        assert len(deck) == 2 and deck[1] == anchor
        card = deck[0]["data"]
        assert card["slug"] == slug and card["question_count"] == len(ids)
        assert card["destination"]["web"] == f"/containers/{slug}"
        for instant in (True, False):
            hit = await search_collections.attach_search_collections(
                replay.db,
                {"query": page["title"][:4]},
                titles_only=instant,
            )
            assert hit["collections"] == [hubs.summary(page)]
            assert hit["collections"][0]["destination"] == card["destination"]
        assert await get_container(slug=slug, db=replay.db) == page


@pytest.mark.parametrize("status,receipt", [("HELD", "x"), ("SUSPENDED", "x"), ("PASS", "")])
async def test_licence_loss_blocks_cached_and_direct_reads(replay, status, receipt):
    await replay.run()
    old = (await hubs.published_hubs())[0]
    replay.licence.update(status=status, exam_receipt=receipt)
    assert not await hubs.published_hubs()
    with pytest.raises(HTTPException) as error:
        await get_container(slug=old["slug"], db=replay.db)
    assert error.value.status_code == 404
    after = await replay.run()
    assert after["event_hubs_published"] == 0
    assert after["event_hubs_staged"] == 2


async def _assert_playoff_publications(replay, pages, visible):
    """Use the same two feed anchors and common search term even after withdrawal."""
    anchors = [
        {"type": "futures", "score": 7, "data": {"id": p["covered_market_ids"][0]}}
        for p in pages
    ]
    deck = await feed_collections.add_feed_collections(
        replay.db, anchors, rank_key=lambda item: item["score"]
    )
    assert [item["data"] for item in deck if item["type"] == "collection"] == [
        {**hubs.summary(p), "matched_market_ids": p["covered_market_ids"]} for p in visible
    ]
    for instant in (True, False):
        results = await search_collections.attach_search_collections(
            replay.db, {"query": "playoffs"}, titles_only=instant
        )
        assert results.get("collections", []) == [hubs.summary(p) for p in visible]
    assert await hubs.published_hubs() == visible
    for page in pages:
        if page in visible:
            assert await get_container(slug=page["slug"], db=replay.db) == page
        else:
            with pytest.raises(HTTPException) as error:
                await get_container(slug=page["slug"], db=replay.db)
            assert error.value.status_code == 404


@pytest.mark.parametrize("fault", ["settlement", "delete", "price", "stale", "veto", "reassigned"])
async def test_a_member_change_withdraws_only_its_own_publication(replay, fault, monkeypatch):
    from sqlalchemy import delete, update

    if fault == "reassigned":
        # Give B a distinct series and season. One query should find both editions.
        series_b = {"series_id": "series-b", "series_title": "Studio playoffs", "season": "2033"}
        replay.sql.execute(
            update(FuturesMarket)
            .where(FuturesMarket.category == "awards")
            .values(market_metadata=series_b)
        )
        reassigned_rows = [
            {**row, "market_metadata": series_b} if row["category"] == "awards" else row
            for row in fixtures()
        ]
        monkeypatch.setattr(
            hubs,
            "OWNER_RELEASED_EVENT_HUB_SLUGS",
            replay.fixture_slugs | {p["slug"] for p in propose(reassigned_rows)},
        )
        await replay.run()
        pages = await hubs.published_hubs()
        original, other = sorted(pages, key=lambda page: -page["market_count"])
        assert original["covered_market_ids"] == list(range(1, 8))
        assert other["covered_market_ids"] == list(range(8, 14))
        indexed = replay.store[hubs.INDEX_KEY]
        mid = original["covered_market_ids"][0]
        market = update(FuturesMarket).where(FuturesMarket.id == mid)
        saved = replay.sql.get(FuturesMarket, mid).market_metadata
        await _assert_playoff_publications(replay, pages, pages)
        for metadata, visible in (
            ({}, [other]),
            ({**saved, **series_b}, [other]),
            (saved, pages),
        ):
            replay.sql.execute(market.values(market_metadata=metadata))
            await _assert_playoff_publications(replay, pages, visible)
            assert replay.store[hubs.INDEX_KEY] == indexed
        return

    await replay.run()
    original, other = await hubs.published_hubs()
    mid = original["covered_market_ids"][0]
    market = update(FuturesMarket).where(FuturesMarket.id == mid)
    leg = update(FuturesOutcome).where(FuturesOutcome.market_id == mid)
    if fault == "settlement":
        replay.sql.execute(leg.values(is_winner=True))  # parent still says open
    elif fault == "delete":
        replay.sql.execute(delete(FuturesMarket).where(FuturesMarket.id == mid))
    elif fault == "price":
        replay.sql.execute(leg.values(current_probability=None))
    elif fault == "stale":
        replay.sql.execute(leg.values(last_updated=NOW - timedelta(days=2)))
    elif fault == "veto":
        replay.sql.connection().exec_driver_sql(
            "INSERT INTO ranking_judgments (id, surface, market_name, label, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                1,
                "machinery_proposal",
                "roundup:machinery-" + original["slug"],
                "kill",
                NOW.isoformat(),
            ),
        )
    assert await hubs.published_hubs() == [other]
    with pytest.raises(HTTPException) as error:
        await get_container(slug=original["slug"], db=replay.db)
    assert error.value.status_code == 404
    assert await get_container(slug=other["slug"], db=replay.db) == other


async def test_disabled_replay_partial_coverage_and_read_failure_are_never_authority(
    replay, monkeypatch
):
    await replay.run()
    index = replay.store[hubs.INDEX_KEY]
    partial = await task.run_nightly_container_proposer(
        markets=list(fixtures()),
        covered_ids=set(),
        answered_keys=(),
        kept_keys=(),
        now=NOW,
        redis_client=replay.store,
    )
    assert partial["event_hubs_published"] == 0
    assert replay.store[hubs.INDEX_KEY] == index

    async def incomplete(session, *, failed_reads):
        failed_reads.append("graph_sql")
        return set()

    monkeypatch.setattr(task, "load_covered_market_ids", incomplete)
    assert (await replay.run())["status"] == "partial_coverage"
    assert not await hubs.published_hubs()
    replay.store[hubs.INDEX_KEY] = index
    monkeypatch.setattr(
        hubs,
        "_query_killed_machinery_state",
        AsyncMock(return_value=(frozenset(), {}, False, True)),
    )
    assert not await hubs.published_hubs()
    assert (await replay.run())["event_hubs_published"] == 0


async def test_redis_expiration_invalid_or_unavailable_index_fails_closed(replay, monkeypatch):
    await replay.run()
    index = replay.store[hubs.INDEX_KEY]
    before = json.loads(index)
    for invalid in (
        "unreadable",
        "{}",
        json.dumps({**before, "at": (NOW - timedelta(hours=26)).isoformat()}),
        json.dumps({**before, "hubs": {"invalid": [1, 2, 3]}}),
    ):
        replay.store[hubs.INDEX_KEY] = invalid
        assert not await hubs.published_hubs()
    monkeypatch.setattr(hubs.request_cache, "get_shared_async_redis", AsyncMock(return_value=None))
    assert not await hubs.published_hubs()


def propose(rows, *, covered=(), feedback=CLEAN, excluded=()):
    return hubs.propose_event_hubs(
        rows, now=NOW, covered=set(covered), feedback=feedback, excluded=excluded
    )


async def test_rename_reorder_coverage_and_equal_topic_treatment(replay):
    rows = [normalize_market_record(m) for m in fixtures()]
    await enrich_event_relations(replay.db, rows)
    a, b = propose(rows)
    assert [a, b] == propose(reversed(rows))
    for row in rows:
        if row["category"] == "sports":
            row["market_metadata"]["series_title"] = "Annual finals"
        for entity in row.get("market_entities", []):
            if entity["kind"] == "event_concept":
                entity["canonical_name"] = "Annual gala"
        row["category"] = "awards" if row["category"] == "sports" else "sports"
    renamed = propose(rows)
    assert {p["title"] for p in renamed} == {"Annual finals", "Annual gala"}
    assert [(p["slug"], p["variants"], p["interest_score"]) for p in renamed] == [
        (p["slug"], p["variants"], p["interest_score"]) for p in [a, b]
    ]
    assert propose(rows, covered=a["covered_market_ids"]) == [renamed[1]]
    assert propose(rows, excluded=[a["family_fingerprint"]]) == [renamed[1]]
    assert propose(
        rows,
        feedback=(frozenset(), {"another": frozenset(a["covered_market_ids"][:4])}, True, True),
    ) == [renamed[1]]


@pytest.mark.parametrize(
    "patch",
    [
        {"id": False},
        {"id": -1},
        {"name": " "},
        {"current_probability": None},
        {"current_probability": float("nan")},
        {"current_probability": float("inf")},
        {"current_probability": True},
        {"current_probability": -1},
        {"current_probability": 0},
        {"current_probability": 1},
        {"last_updated": None},
        {"last_updated": NOW + timedelta(seconds=1)},
        {"resolution_source": "graded"},
    ],
)
def test_invalid_quote_even_on_a_nonleader_cannot_be_shown(patch):
    rows = list(fixtures())[:3]
    rows[0]["outcomes"][0].update(patch)
    assert not propose(rows)


@pytest.mark.parametrize(
    "patch",
    [
        {"status": "closed"},
        {"settled_at": NOW},
        {"expiration_time": NOW},
        {"resolution_date": NOW},
        {"event_status": "completed"},
        {"name": ""},
        {"outcomes": [None]},
        {"id": True},
        {"id": 2},
    ],
)
def test_bad_member_cannot_publish_a_short_group(patch):
    rows = list(fixtures())[:3]
    rows[0].update(patch)
    assert not propose(rows)


def test_large_edition_is_bounded_and_preserves_secondary_shapes():
    rows = list(fixtures())[:7]
    rows.extend({**rows[1], "id": i, "name": f"Heat {i}"} for i in range(100, 148))
    (page,) = propose(rows)
    assert page["market_count"] == hubs.MAX_MEMBERS
    assert len(page["variants"]) == 5
    assert propose(reversed(rows)) == [page]


async def test_bundle_anchor_and_cache_withdrawal(replay, monkeypatch):
    await replay.run()
    page = (await hubs.published_hubs())[0]
    mid = page["covered_market_ids"][0]
    anchor = {
        "type": "bundle",
        "score": 9,
        "data": {"items": [{"type": "futures", "data": {"id": mid}}]},
    }
    other = {"type": "futures", "score": 8, "data": {"id": mid}}
    monkeypatch.setattr(
        feed_collections, "_stored_collections_fingerprint", AsyncMock(return_value="base")
    )
    assert "events" in await feed_collections.feed_collections_cache_fingerprint(replay.db)
    args = (replay.db, [other, anchor])
    result = await feed_collections.add_feed_collections(*args, rank_key=lambda x: x["score"])
    assert result[0] == other and result[1]["data"]["slug"] == page["slug"] and result[2] == anchor
    replay.licence["status"] = "SUSPENDED"
    assert await feed_collections.feed_collections_cache_fingerprint(replay.db) == "base"
    assert (
        await feed_collections.add_feed_collections(*args, rank_key=lambda x: x["score"]) == args[1]
    )


def test_explicit_reader_cannot_inherit_missing_operations():
    class IncompleteReader(event_relations.EventHubReader):
        """A reader must implement all three operations before use."""

    with pytest.raises(TypeError) as error:
        IncompleteReader()
    for operation in ("enabled", "published_hubs", "summary"):
        assert operation in str(error.value)


async def test_unbound_reader_cannot_advertise_or_serve_a_hub(replay, monkeypatch):
    await replay.run()
    page = (await hubs.published_hubs())[0]
    monkeypatch.setattr(event_relations, "hub_reader", None)
    assert await feed_collections._event_cards_for_feed(0.25) == ()
    for instant in (False, True):
        results = await search_collections.attach_search_collections(
            replay.db, {"query": page["title"][:4]}, titles_only=instant
        )
        assert hubs.summary(page) not in results.get("collections", [])
    with pytest.raises(HTTPException) as exc:
        await get_container(slug=page["slug"], db=replay.db)
    assert exc.value.status_code == 404


def test_shared_cache_cannot_replay_withdrawn_hubs(replay):
    from app.utils.http_cache_policy import cache_control_for

    for path in [
        "/api/events/search",
        "/api/events/typeahead",
        "/api/containers/event-" + "1" * 20,
    ]:
        assert (
            cache_control_for(
                method="GET",
                status_code=200,
                path=path,
                identity_bearing=False,
                route_directive=None,
            )
            == "private, no-store"
        )


def test_owner_released_event_hub_slugs_defaults_empty():
    assert hubs.OWNER_RELEASED_EVENT_HUB_SLUGS == frozenset()


async def test_single_edition_approval_publishes_only_approved_hub(replay, monkeypatch):
    """#12288 / Call 594: approving 1 of 2 staged editions publishes only that 1 edition."""
    assert replay.default_released == frozenset()
    pages = replay.fixture_pages
    assert len(pages) == 2
    approved, pending = sorted(pages, key=lambda p: p["title"])
    monkeypatch.setattr(
        feed_collections, "_stored_collections_fingerprint", AsyncMock(return_value="base")
    )

    # 1. With switch + test licence ON and empty approval list, 0 editions publish.
    monkeypatch.setattr(hubs, "OWNER_RELEASED_EVENT_HUB_SLUGS", frozenset())
    empty_run = await replay.run()
    assert empty_run["event_hubs_staged"] == 2
    assert empty_run["event_hubs_published"] == 0
    assert json.loads(replay.store[hubs.INDEX_KEY])["hubs"] == {}
    assert await hubs.published_hubs() == []

    # 2. A nonexistent slug approves neither edition.
    monkeypatch.setattr(
        hubs, "OWNER_RELEASED_EVENT_HUB_SLUGS", frozenset({"event-" + "0" * 20})
    )
    wrong_run = await replay.run()
    assert wrong_run["event_hubs_staged"] == 2
    assert wrong_run["event_hubs_published"] == 0
    assert await hubs.published_hubs() == []

    # 3. Approving only 1 of the 2 staged editions publishes only that 1 edition
    #    to the index, published_hubs, and detail reader; the pending edition stays 404.
    monkeypatch.setattr(
        hubs, "OWNER_RELEASED_EVENT_HUB_SLUGS", frozenset({approved["slug"]})
    )
    one_run = await replay.run()
    assert one_run["event_hubs_staged"] == 2
    assert one_run["event_hubs_published"] == 1
    assert set(json.loads(replay.store[hubs.INDEX_KEY])["hubs"]) == {approved["slug"]}
    visible = await hubs.published_hubs()
    assert [p["slug"] for p in visible] == [approved["slug"]]
    assert visible[0]["title"] == approved["title"]
    assert (await get_container(slug=approved["slug"], db=replay.db))["slug"] == approved["slug"]
    with pytest.raises(HTTPException) as exc:
        await get_container(slug=pending["slug"], db=replay.db)
    assert exc.value.status_code == 404

    # 4. Feed and search expose only the approved edition.
    pending_anchor = {"type": "futures", "score": 7, "data": {"id": pending["covered_market_ids"][0]}}
    approved_anchor = {"type": "futures", "score": 7, "data": {"id": approved["covered_market_ids"][0]}}
    deck = await feed_collections.add_feed_collections(
        replay.db, [pending_anchor, approved_anchor], rank_key=lambda x: x["score"]
    )
    assert [item["data"]["slug"] for item in deck if item["type"] == "collection"] == [
        approved["slug"]
    ]
    pending_search = await search_collections.attach_search_collections(
        replay.db, {"query": pending["title"][:4]}, titles_only=False
    )
    assert pending_search.get("collections", []) == []

    # 5. Revoking the approval withdraws immediately on read before the next worker pass.
    monkeypatch.setattr(hubs, "OWNER_RELEASED_EVENT_HUB_SLUGS", frozenset())
    assert await hubs.published_hubs() == []
    with pytest.raises(HTTPException) as revoked_exc:
        await get_container(slug=approved["slug"], db=replay.db)
    assert revoked_exc.value.status_code == 404
