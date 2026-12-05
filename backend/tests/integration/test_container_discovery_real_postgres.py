"""#9653 — the discovery producer's ONE statement, on a real server.

SHIP: readers find the correct published NFL-week/MLB-playoff hub from
Search/Browse/Discover (#9653). Pillar: MATCHING / DISCOVER.

WHY THIS NEEDS A REAL DATABASE. The unit file grades the pure check against a
session double, and a double agrees with whatever statement the code built.
What only a server can say: that the eligibility filters in the SQL actually
exclude (so an ineligible row cannot consume the LIMIT), that a member whose
row is gone is not counted, that a withdrawn draw's members do not count, that
the matched-games aggregate and its ordering are what the docstring claims,
and that asyncpg binds the array parameters at all.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.services import container_discovery as discovery

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason=(
        "needs a real PostgreSQL: set SEARCH_TEST_DATABASE_URL (the "
        "search-recall CI job does)"
    ),
)


@pytest.fixture
async def pg_session(monkeypatch):
    """Real Postgres, real schema, #9651's migration applied from its own DDL."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base
    from app.utils.container_corrections import UPGRADE_STATEMENTS

    monkeypatch.setenv("CONTAINER_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        # The ledger references `containers`, so it goes first (as in the
        # assembly gate) or `drop_all` wedges on a crashed run's leftovers.
        await conn.execute(text("DROP TABLE IF EXISTS container_corrections"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        for statement in UPGRADE_STATEMENTS:
            await conn.execute(text(statement))

    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        yield session

    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS container_corrections"))
    await engine.dispose()


async def _seed(session):
    """A small world with one collection of every eligibility shape.

    Returns ``{name: id}`` for containers and ``{name: id}`` for events.
    """
    from app.models.models import Container, Event, EventEdge, FuturesMarket, Sport

    nfl = Sport(key="americanfootball_nfl", name="NFL", active=True)
    mlb = Sport(key="baseball_mlb", name="MLB", active=True)
    session.add_all([nfl, mlb])
    await session.flush()

    start = datetime(2026, 10, 4, 17, 0, tzinfo=timezone.utc)
    events = {}
    for name, sport in (
        ("wk5_a", nfl), ("wk5_b", nfl), ("wk6_a", nfl), ("wk4_a", nfl),
        ("unpub", nfl), ("withdrawn", nfl), ("wrong", nfl), ("nested", nfl),
        ("mlb_a", mlb), ("gone", nfl), ("draw_only", nfl),
    ):
        ev = Event(
            sport_id=sport.id,
            home_team_name=f"Home {name}",
            away_team_name=f"Away {name}",
            commence_time=start,
            status="scheduled",
        )
        session.add(ev)
        events[name] = ev
    await session.flush()

    market = FuturesMarket(
        source="kalshi", external_id="KXNFLGAME-9653", sport_id=nfl.id,
        name="Week 5 question", category="sports", status="open",
        commence_time=start, event_id=events["wk5_a"].id,
    )
    session.add(market)
    await session.flush()

    def container(slug, name, window_days, parent=None):
        return Container(
            kind="season", name=name, slug=slug, status="scheduled",
            window_start=start + timedelta(days=window_days),
            window_end=start + timedelta(days=window_days + 7),
            parent_container_id=parent,
        )

    hubs = {
        "wk5": container("nfl-2026-week-5", "NFL 2026 · Week 5", 0),
        "wk6": container("nfl-2026-week-6", "NFL 2026 · Week 6", 7),
        "wk4_empty": container("nfl-2026-week-4", "NFL 2026 · Week 4", -7),
        "unpub": container("nfl-2026-week-7", "NFL 2026 · Week 7", 14),
        "withdrawn": container("nfl-2026-week-8", "NFL 2026 · Week 8", 21),
        "wrong": container("nfl-2026-week-09", "wrong edition", 28),
        "season": container("nfl-2026", "NFL 2026", -30),
        "mlb": container("mlb-2026-postseason", "MLB 2026 · Postseason", 2),
        "mlb_2025": container("mlb-2025-postseason", "MLB 2025 · Postseason", -360),
        "gone_only": container("nfl-2026-week-10", "NFL 2026 · Week 10", 35),
    }
    session.add_all(hubs.values())
    await session.flush()
    # A published nested draw under week 5, and a withdrawn one under week 6.
    hubs["nested"] = container("nfl-2026-week-11", "nested", 0, parent=hubs["wk5"].id)
    hubs["wk6_draw"] = container("nfl-2026-week-12", "withdrawn draw", 7, parent=hubs["wk6"].id)
    session.add_all([hubs["nested"], hubs["wk6_draw"]])
    await session.flush()

    def edge(hub, child_type, child_id):
        return EventEdge(
            parent_type="container", parent_id=hubs[hub].id,
            child_type=child_type, child_id=child_id, kind="contains",
            edge_class="match_winner", source="register", confidence=1,
        )

    session.add_all([
        edge("wk5", "event", events["wk5_a"].id),
        edge("wk5", "event", events["wk5_b"].id),
        edge("wk5", "market", market.id),
        edge("nested", "event", events["nested"].id),
        edge("wk6", "event", events["wk6_a"].id),
        edge("wk6_draw", "event", events["draw_only"].id),
        edge("unpub", "event", events["unpub"].id),
        edge("withdrawn", "event", events["withdrawn"].id),
        edge("wrong", "event", events["wrong"].id),
        edge("season", "event", events["wk5_a"].id),
        edge("mlb", "event", events["mlb_a"].id),
        edge("mlb_2025", "event", events["mlb_a"].id),
        edge("gone_only", "event", events["gone"].id),
    ])
    await session.flush()

    states = {
        "wk5": ("published", 4), "wk6": ("published", 2), "wk4_empty": ("published", 1),
        "unpub": ("unpublished", 0), "withdrawn": ("withdrawn", 3), "wrong": ("published", 1),
        "season": ("published", 1), "mlb": ("published", 5), "mlb_2025": ("published", 9),
        "gone_only": ("published", 1), "nested": ("published", 1), "wk6_draw": ("withdrawn", 1),
    }
    for key, (state, rev) in states.items():
        await session.execute(
            text(
                "UPDATE containers SET publication_state = :s, membership_revision = :r "
                "WHERE id = :id"
            ),
            {"s": state, "r": rev, "id": hubs[key].id},
        )
    # A member whose row is gone: the edge stays, the event does not.
    gone_id = events["gone"].id
    await session.execute(text("DELETE FROM events WHERE id = :id"), {"id": gone_id})
    await session.commit()
    return {k: v.id for k, v in hubs.items()}, {k: v.id for k, v in events.items()}


class _Counting:
    """Counts statements on a real session without changing what runs."""

    def __init__(self, session):
        self._session = session
        self.count = 0

    async def execute(self, *args, **kwargs):
        self.count += 1
        return await self._session.execute(*args, **kwargs)


class TestOnlyEligibleCollections:
    async def test_browse_all_offers_exactly_the_eligible_roots(self, pg_session):
        hubs, _ = await _seed(pg_session)
        read = await discovery.discover_collections(pg_session)
        assert read.excluded == {}, "the SQL let an ineligible row through"
        # Most recent window first. Refused: empty, unpublished, withdrawn,
        # wrong-edition, season, nested, and the hub whose only member is gone.
        assert [c["id"] for c in read.collections] == [
            hubs["wk6"], hubs["mlb"], hubs["wk5"], hubs["mlb_2025"],
        ]

    async def test_counts_are_rows_we_hold_and_a_withdrawn_draw_adds_nothing(self, pg_session):
        hubs, _ = await _seed(pg_session)
        cards = {c["id"]: c for c in (await discovery.discover_collections(pg_session)).collections}
        # Week 5: two games + one question of its own, one game in its
        # published draw.
        assert (cards[hubs["wk5"]]["game_count"], cards[hubs["wk5"]]["question_count"]) == (3, 1)
        # Week 6: its withdrawn draw's game is not counted.
        assert cards[hubs["wk6"]]["game_count"] == 1
        assert cards[hubs["wk5"]]["revision"] == 4

    async def test_nfl_weeks_with_null_windows_sort_newest_first_after_backfill(self, pg_session):
        from app.models.models import Container, Event, EventEdge, Sport
        from app.tasks.container_assembly import _backfill_missing_nfl_week_windows

        nfl = Sport(key="americanfootball_nfl", name="NFL", active=True)
        pg_session.add(nfl)
        await pg_session.flush()

        ev4 = Event(
            sport_id=nfl.id,
            home_team_name="Home W4",
            away_team_name="Away W4",
            commence_time=datetime(2026, 9, 20, 17, 0, tzinfo=timezone.utc),
            status="completed",
        )
        ev12 = Event(
            sport_id=nfl.id,
            home_team_name="Home W12",
            away_team_name="Away W12",
            commence_time=datetime(2026, 10, 11, 17, 0, tzinfo=timezone.utc),
            status="scheduled",
        )
        pg_session.add_all([ev4, ev12])
        await pg_session.flush()

        wk4 = Container(kind="season", name="NFL 2026 · Week 4", slug="nfl-2026-week-4", status="scheduled", window_start=None, window_end=None)
        wk12 = Container(kind="season", name="NFL 2026 · Week 12", slug="nfl-2026-week-12", status="scheduled", window_start=None, window_end=None)
        pg_session.add_all([wk4, wk12])
        await pg_session.flush()

        pg_session.add_all([
            EventEdge(parent_type="container", parent_id=wk4.id, child_type="event", child_id=ev4.id, kind="contains", edge_class="match_winner", source="register", confidence=1),
            EventEdge(parent_type="container", parent_id=wk12.id, child_type="event", child_id=ev12.id, kind="contains", edge_class="match_winner", source="register", confidence=1),
        ])
        await pg_session.flush()
        await pg_session.execute(
            text("UPDATE containers SET publication_state='published', membership_revision=1 WHERE id IN (:a, :b)"),
            {"a": wk4.id, "b": wk12.id},
        )
        await pg_session.commit()

        before = await discovery.discover_collections(pg_session, league="nfl", season=2026)
        assert [c["slug"] for c in before.collections] == ["nfl-2026-week-4", "nfl-2026-week-12"]

        updated = await _backfill_missing_nfl_week_windows(pg_session)
        assert updated == 2
        await pg_session.commit()

        after = await discovery.discover_collections(pg_session, league="nfl", season=2026)
        assert [c["slug"] for c in after.collections] == ["nfl-2026-week-12", "nfl-2026-week-4"]
        assert after.collections[0]["window_start"] == "2026-10-11T17:00:00+00:00"
        assert after.collections[1]["window_start"] == "2026-09-20T17:00:00+00:00"


class TestRelevance:
    async def test_given_games_only_hubs_holding_them_come_back_most_matched_first(self, pg_session):
        hubs, ev = await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session, event_ids=[ev["wk5_a"], ev["wk5_b"], ev["wk6_a"], ev["unpub"], ev["wrong"]]
        )
        assert [c["id"] for c in read.collections] == [hubs["wk5"], hubs["wk6"]]
        assert read.collections[0]["matched_event_ids"] == sorted([ev["wk5_a"], ev["wk5_b"]])
        assert read.collections[1]["matched_event_ids"] == [ev["wk6_a"]]

    async def test_a_game_in_a_published_draw_finds_the_root(self, pg_session):
        hubs, ev = await _seed(pg_session)
        read = await discovery.discover_collections(pg_session, event_ids=[ev["nested"]])
        assert [c["id"] for c in read.collections] == [hubs["wk5"]]

    async def test_a_game_only_in_a_withdrawn_draw_finds_nothing(self, pg_session):
        _, ev = await _seed(pg_session)
        read = await discovery.discover_collections(pg_session, event_ids=[ev["draw_only"]])
        assert read.collections == []

    async def test_a_deleted_game_matches_nothing(self, pg_session):
        _, ev = await _seed(pg_session)
        read = await discovery.discover_collections(pg_session, event_ids=[ev["gone"]])
        assert read.collections == []


class TestFilters:
    async def test_league_and_season(self, pg_session):
        hubs, _ = await _seed(pg_session)
        mlb = await discovery.discover_collections(pg_session, league="mlb")
        assert [c["id"] for c in mlb.collections] == [hubs["mlb"], hubs["mlb_2025"]]
        mlb_2026 = await discovery.discover_collections(pg_session, league="mlb", season=2026)
        assert [c["id"] for c in mlb_2026.collections] == [hubs["mlb"]]
        assert mlb_2026.excluded == {}

    async def test_slugs_exact(self, pg_session):
        hubs, _ = await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session, slugs=["nfl-2026-week-5", "nfl-2026-week-7", "nfl-2026"]
        )
        assert [c["id"] for c in read.collections] == [hubs["wk5"]]

    async def test_the_limit_is_spent_on_eligible_rows_only(self, pg_session):
        hubs, _ = await _seed(pg_session)
        read = await discovery.discover_collections(pg_session, limit=1)
        assert [c["id"] for c in read.collections] == [hubs["wk6"]]


class TestBounded:
    async def test_two_statements_on_a_real_server(self, pg_session):
        _, ev = await _seed(pg_session)
        counting = _Counting(pg_session)
        await discovery.discover_collections(counting, event_ids=list(ev.values()))
        assert counting.count == 2


class TestFeedCacheFingerprint10003:
    """#10003: the publication fingerprint a cached Discover page is keyed on.

    What only a server can say: which rows the statement actually reads, that
    ``bump_revision``'s ancestor walk is what moves it for a change inside a
    draw, and that a failed read inside the SAVEPOINT leaves the request's
    transaction and its loaded rows usable.
    """

    async def _fp(self, session):
        from app.utils.feed_collections import feed_collections_cache_fingerprint

        return await feed_collections_cache_fingerprint(session)

    async def _set(self, session, hub_id, **cols):
        sets = ", ".join(f"{k} = :{k}" for k in cols)
        await session.execute(
            text(f"UPDATE containers SET {sets} WHERE id = :id"), {"id": hub_id, **cols}
        )

    async def test_moves_only_for_what_a_reader_of_a_published_root_would_see(
        self, pg_session
    ):
        from app.utils.container_corrections import bump_revision

        hubs, _ = await _seed(pg_session)
        base = await self._fp(pg_session)
        assert isinstance(base, str) and base

        # Rows no Discover reader is offered do not move it.
        await self._set(pg_session, hubs["unpub"], membership_revision=50)
        await self._set(pg_session, hubs["wrong"], membership_revision=50)
        await self._set(pg_session, hubs["season"], membership_revision=50)
        await self._set(pg_session, hubs["nested"], membership_revision=50)
        assert await self._fp(pg_session) == base

        # A change inside a published root's draw moves it — via the ancestor
        # bump, which is the only reason a child change is visible here.
        await bump_revision(pg_session, hubs["nested"])
        bumped = await self._fp(pg_session)
        assert bumped != base

        # Withdrawing a published root moves it; re-publishing at a NEW
        # revision moves it again and never returns to an old value.
        await self._set(pg_session, hubs["wk6"], publication_state="withdrawn")
        withdrawn = await self._fp(pg_session)
        assert withdrawn not in (base, bumped)
        await self._set(pg_session, hubs["wk6"], publication_state="published")
        await bump_revision(pg_session, hubs["wk6"])
        republished = await self._fp(pg_session)
        assert republished not in (base, bumped, withdrawn)

    async def test_a_failed_read_keeps_the_transaction_and_its_rows(self, pg_session):
        from app.models.models import Container

        hubs, _ = await _seed(pg_session)
        loaded = await pg_session.get(Container, hubs["wk5"])
        await pg_session.execute(text("ALTER TABLE containers RENAME COLUMN membership_revision TO mr_10003"))
        try:
            assert await self._fp(pg_session) is None
            # The transaction is not aborted ...
            assert (await pg_session.execute(text("SELECT 1"))).scalar() == 1
            # ... and the row loaded before the failure was not expired (an
            # expired attribute would lazy-load and raise under asyncio).
            assert loaded.slug == "nfl-2026-week-5"
        finally:
            await pg_session.execute(text("ALTER TABLE containers RENAME COLUMN mr_10003 TO membership_revision"))

    async def test_wait_for_timeout_with_active_session_rolls_back_for_next_query(
        self, pg_session, monkeypatch
    ):
        """#14819: Postgres statement_timeout ends slow queries inside the savepoint,
        and even when Python wait_for cancels asyncpg mid-flight leaving is_active=True
        with PendingRollbackError, feed_collections_cache_fingerprint rolls back so the
        next stage on the same session succeeds.
        """
        from app.models.models import Container
        from app.utils import feed_collections as fc

        hubs, _ = await _seed(pg_session)
        loaded = await pg_session.get(Container, hubs["wk5"])

        # 1) Real PG statement_timeout ends slow query before Python wait headroom;
        #    savepoint recovery leaves loaded rows intact.
        monkeypatch.setattr(
            fc,
            "_FINGERPRINT_SQL",
            "SELECT '' FROM pg_sleep(0.5) WHERE :slug_pattern IS NOT NULL",
        )
        assert (
            await fc.feed_collections_cache_fingerprint(pg_session, budget_seconds=0.05)
            is None
        )
        assert (await pg_session.execute(text("SELECT 1"))).scalar() == 1
        assert loaded.slug == "nfl-2026-week-5"

        # 2) Simulate Python wait_for cancelling _pg_run() before PG finishes, which
        #    leaves pg_session.is_active == True alongside PendingRollbackError.
        real_execute = pg_session.execute

        async def slow_without_pg_timeout(stmt, *args, **kwargs):
            if "FROM containers" in str(stmt):
                return await real_execute(text("SELECT pg_sleep(2.0)"))
            if "set_config('statement_timeout'" in str(stmt):
                return None
            return await real_execute(stmt, *args, **kwargs)

        with monkeypatch.context() as mp:
            mp.setattr(
                fc,
                "_FINGERPRINT_SQL",
                "SELECT COALESCE(string_agg(id::text, ','), '') FROM containers WHERE slug ~ :slug_pattern",
            )
            mp.setattr(pg_session, "execute", slow_without_pg_timeout)
            mp.setattr(fc.asyncio, "wait_for", _tight_wait_for(0.08))
            assert (
                await fc.feed_collections_cache_fingerprint(
                    pg_session, budget_seconds=0.05
                )
                is None
            )

        # Without the unconditional non-savepoint rollback, SELECT 1 raised PendingRollbackError.
        assert (await pg_session.execute(text("SELECT 1"))).scalar() == 1


def _tight_wait_for(limit_s: float):
    import asyncio

    orig_wait_for = asyncio.wait_for

    async def _bounded(aw, timeout=None):
        return await orig_wait_for(aw, timeout=min(limit_s, timeout or limit_s))

    return _bounded


class TestNflWeekAuthorityStatus11906:
    """#11906: a played NFL week whose authority games have finished never serves 'scheduled'."""

    async def test_played_week_serves_final_and_underway_week_serves_live(self, pg_session):
        hubs, ev = await _seed(pg_session)
        # All three member games of wk5 (wk5_a, wk5_b, nested) have finished,
        # while the container row itself still holds status = 'scheduled'.
        await pg_session.execute(
            text("UPDATE events SET status = 'completed' WHERE id = ANY(:ids)"),
            {"ids": [ev["wk5_a"], ev["wk5_b"], ev["nested"]]},
        )
        await pg_session.commit()

        read = await discovery.discover_collections(pg_session, slugs=["nfl-2026-week-5", "nfl-2026-week-6"])
        by_slug = {c["slug"]: c for c in read.collections}
        assert by_slug["nfl-2026-week-5"]["status"] == "final"
        assert by_slug["nfl-2026-week-5"]["status"] != "scheduled"
        assert by_slug["nfl-2026-week-6"]["status"] == "scheduled"

        # When a week has played games and remaining scheduled games, it serves 'live'.
        await pg_session.execute(
            text("UPDATE events SET status = 'scheduled' WHERE id = :id"),
            {"id": ev["wk5_b"]},
        )
        await pg_session.commit()
        read_underway = await discovery.discover_collections(pg_session, slugs=["nfl-2026-week-5"])
        assert read_underway.collections[0]["status"] == "live"


class TestCollectionTitleAndMembers12090:
    @pytest.mark.parametrize("query", ["Week 5", "Home nested"])
    async def test_search_counts_canonical_members_once_across_parts(self, pg_session, query):
        from app.models.models import EventEdge

        hubs, events = await _seed(pg_session)
        market_id = (
            await pg_session.execute(text("SELECT id FROM futures_markets"))
        ).scalar_one()
        for child_type, child_id in (
            ("event", events["wk5_a"]), ("market", market_id), ("market", -11),
        ):
            pg_session.add(EventEdge(
                parent_type="container", parent_id=hubs["nested"],
                child_type=child_type, child_id=child_id, kind="contains",
                edge_class="match_winner", source="register", confidence=1,
            ))
        await pg_session.commit()

        read = await discovery.discover_collections(
            pg_session, query=query, event_ids=[events["nested"]], market_ids=[market_id]
        )
        assert len(read.collections) == 1
        card = read.collections[0]
        assert card["slug"] == "nfl-2026-week-5"
        assert (card["game_count"], card["question_count"]) == (3, 1)
        assert card["matched_event_ids"] == [events["nested"]]

    async def test_an_incomplete_schedule_cannot_match_a_date_only_in_the_heading(
        self, pg_session
    ):
        _, events = await _seed(pg_session)
        await pg_session.execute(
            text("DELETE FROM events WHERE id=:id"),
            {"id": events["wk5_b"]},
        )
        await pg_session.commit()
        read = await discovery.discover_collections(
            pg_session, query="NFL 2026 Week 5 Oct 4", titles_only=True
        )
        assert not read.collections

    async def test_full_title_search_counts_only_its_selected_headings(self, pg_session):
        await _seed(pg_session)
        session = _Counting(pg_session)
        read = await discovery.discover_collections(session, query="Week", limit=2)
        assert [card["slug"] for card in read.collections] == [
            "nfl-2026-week-6", "nfl-2026-week-5"
        ]
        assert session.count == 3
        assert all("question_count" in card and "has_members" not in card for card in read.collections)

    @pytest.mark.parametrize("keep_market", [False, True])
    async def test_typeahead_heading_proves_a_live_member_without_full_counts(
        self, pg_session, keep_market
    ):
        await _seed(pg_session)
        await pg_session.execute(text("UPDATE futures_markets SET event_id = NULL"))
        await pg_session.execute(text("DELETE FROM events"))
        if not keep_market:
            await pg_session.execute(text("DELETE FROM futures_markets"))
        await pg_session.commit()
        read = await discovery.discover_collections(
            pg_session, query="Week 5", titles_only=True
        )
        assert bool(read.collections) == keep_market
        if keep_market:
            heading = read.collections[0]
            assert heading["has_members"] is True
            assert heading["name"] == "NFL 2026 · Week 5"
            assert "game_count" not in heading and "question_count" not in heading

    async def test_search_member_ids_scope_the_lookup_to_its_matched_markets(
        self, pg_session
    ):
        hubs, _ = await _seed(pg_session)
        market_id = (
            await pg_session.execute(
                text("SELECT id FROM futures_markets WHERE external_id = 'KXNFLGAME-9653'")
            )
        ).scalar_one()
        read = await discovery.discover_collections(
            pg_session, query="Kansas City", event_ids=[], market_ids=[market_id]
        )
        assert [card["slug"] for card in read.collections] == ["nfl-2026-week-5"]
        await pg_session.execute(
            text("UPDATE containers SET publication_state='withdrawn' WHERE id=:id"),
            {"id": hubs["wk5"]},
        )
        await pg_session.commit()
        assert not (
            await discovery.discover_collections(
                pg_session, query="Kansas City", event_ids=[], market_ids=[market_id]
            )
        ).collections

    async def test_dated_title_search_is_independent_of_ordinary_member_matches(
        self, pg_session
    ):
        await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session,
            query="NFL 2026 Week 5 Oct 4",
            event_ids=[],
            market_ids=[],
        )
        assert [card["slug"] for card in read.collections] == ["nfl-2026-week-5"]

    async def test_typeahead_title_read_skips_the_member_fallback(self, pg_session):
        _, events = await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session, query="Home wk6_a", event_ids=[events["wk6_a"]], titles_only=True
        )
        assert not read.collections
        assert (
            await discovery.discover_collections(
                pg_session, query="Home wk6_a", event_ids=[events["wk6_a"]]
            )
        ).collections

    @pytest.mark.parametrize(
        "sport_key,expected",
        [("americanfootball_nfl", True), ("basketball_nba", False)],
    )
    async def test_collection_search_honours_the_requested_sport(
        self, pg_session, sport_key, expected
    ):
        await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session, query="Week 5", sport_key=sport_key
        )
        assert bool(read.collections) == expected

    @pytest.mark.parametrize("query", ["Week5", "NFL 2026 Week 5 Oct 4"])
    async def test_title_query_without_games_and_with_empty_window_fields(
        self, pg_session, query
    ):
        hubs, _ = await _seed(pg_session)
        await pg_session.execute(
            text(
                "UPDATE containers SET window_start = NULL, window_end = NULL WHERE id = :id"
            ),
            {"id": hubs["wk5"]},
        )
        await pg_session.commit()
        read = await discovery.discover_collections(
            pg_session, query=query, event_ids=[], limit=1
        )
        assert [card["slug"] for card in read.collections] == ["nfl-2026-week-5"]
        assert read.collections[0]["name"] == "NFL 2026 · Week 5 · Oct 4"

    @pytest.mark.parametrize("query", ["Home wk6_a", "Week 5 question"])
    async def test_member_game_and_market_names_are_searchable(self, pg_session, query):
        _, events = await _seed(pg_session)
        market_id = (
            await pg_session.execute(
                text("SELECT id FROM futures_markets WHERE external_id='KXNFLGAME-9653'")
            )
        ).scalar_one()
        read = await discovery.discover_collections(
            pg_session,
            query=query,
            event_ids=[events["wk6_a"]] if "wk6" in query else [],
            market_ids=[market_id] if "question" in query else [],
        )
        assert read.collections
        expected = "nfl-2026-week-6" if "wk6" in query else "nfl-2026-week-5"
        assert read.collections[0]["slug"] == expected

    @pytest.mark.parametrize("query", ["Kansas City", "Kansas"])
    async def test_outcome_matched_market_ids_find_their_collection(self, pg_session, query):
        from app.models.models import FuturesOutcome

        await _seed(pg_session)
        market_id = (
            await pg_session.execute(
                text(
                    "SELECT id FROM futures_markets WHERE external_id = 'KXNFLGAME-9653'"
                )
            )
        ).scalar_one()
        pg_session.add(
            FuturesOutcome(
                market_id=market_id,
                external_id="CHIEFS-12090",
                name="Kansas City Chiefs",
            )
        )
        await pg_session.commit()
        matched_market_ids = (
            await pg_session.execute(
                text("SELECT market_id FROM futures_outcomes WHERE name ILIKE :name"),
                {"name": f"%{query}%"},
            )
        ).scalars().all()
        read = await discovery.discover_collections(
            pg_session, query=query, market_ids=matched_market_ids
        )
        assert [card["slug"] for card in read.collections] == ["nfl-2026-week-5"]

    async def test_explicit_title_precedes_a_game_membership_match(self, pg_session):
        _, events = await _seed(pg_session)
        read = await discovery.discover_collections(
            pg_session, query="Week 5", event_ids=[events["wk6_a"]], limit=1
        )
        assert read.collections[0]["slug"] == "nfl-2026-week-5"

    async def test_withdrawal_removes_a_title_match_on_the_next_serve(self, pg_session):
        hubs, _ = await _seed(pg_session)
        assert (
            await discovery.discover_collections(pg_session, query="Week 5")
        ).collections
        await pg_session.execute(
            text(
                "UPDATE containers SET publication_state = 'withdrawn' WHERE id = :id"
            ),
            {"id": hubs["wk5"]},
        )
        await pg_session.commit()
        assert not (
            await discovery.discover_collections(pg_session, query="Week 5")
        ).collections


class TestFeedCollectionsStatementTimeoutRealPostgres11931:
    """#11931: add_feed_collections enforces its budget via local statement_timeout
    inside a savepoint without leaking that timeout to later queries on the
    same transaction — verified against a real PostgreSQL server."""

    async def test_success_restores_statement_timeout_for_later_queries(self, pg_session):
        from app.routes.feed import _rank_key
        from app.utils.feed_collections import add_feed_collections

        _, events = await _seed(pg_session)
        await pg_session.execute(text("SET LOCAL statement_timeout = '12345ms'"))
        items = [
            {
                "type": "event",
                "score": 50,
                "_rank_score": 50,
                "_sort_time": 1,
                "data": {"id": events["wk5_a"]},
            }
        ]
        result = await add_feed_collections(
            pg_session, items, rank_key=_rank_key, budget_seconds=0.25
        )
        assert any(it.get("type") == "collection" for it in result)
        restored = (
            await pg_session.execute(text("SHOW statement_timeout"))
        ).scalar_one()
        assert restored == "12345ms"
        # A later query slower than the 250 ms collection budget must still complete.
        await pg_session.execute(text("SELECT pg_sleep(0.35)"))

    async def test_timeout_cancels_in_savepoint_and_restores_statement_timeout(
        self, pg_session, monkeypatch
    ):
        from app.routes.feed import _rank_key
        from app.utils.feed_collections import add_feed_collections

        _, events = await _seed(pg_session)
        await pg_session.execute(text("SET LOCAL statement_timeout = '12345ms'"))

        async def _slow_discover(db, **kwargs):
            await db.execute(text("SELECT pg_sleep(0.4)"))
            return discovery.CollectionDiscoveryResult(collections=[])

        monkeypatch.setattr(discovery, "discover_collections", _slow_discover)
        items = [
            {
                "type": "event",
                "score": 50,
                "_rank_score": 50,
                "_sort_time": 1,
                "data": {"id": events["wk5_a"]},
            }
        ]
        result = await add_feed_collections(
            pg_session, items, rank_key=_rank_key, budget_seconds=0.05
        )
        assert result is items
        restored = (
            await pg_session.execute(text("SHOW statement_timeout"))
        ).scalar_one()
        assert restored == "12345ms"
        assert (await pg_session.execute(text("SELECT 1"))).scalar_one() == 1


class TestSearchCollectionsAndDiscoveryRealPostgres13573:
    """#13573: real-PG parity for split title patterns, UNION member pre-filter,
    and savepoint-scoped statement_timeout inside attach_search_collections."""

    async def test_title_name_only_month_mixed_and_member_union_parity(self, pg_session):
        from app.models.models import FuturesOutcome

        _, events = await _seed(pg_session)
        market_id = (
            await pg_session.execute(
                text(
                    "SELECT id FROM futures_markets WHERE external_id = 'KXNFLGAME-9653'"
                )
            )
        ).scalar_one()
        pg_session.add(
            FuturesOutcome(
                market_id=market_id,
                external_id="CARDINALS-13573",
                name="Arizona Cardinals",
            )
        )
        await pg_session.commit()

        # Name-only title search skips schedule EXISTS safely while matching title
        r_name_only = await discovery.discover_collections(pg_session, query="Week 5")
        assert [c["slug"] for c in r_name_only.collections] == ["nfl-2026-week-5"]

        # Mixed name + month/day/year search still resolves schedule dates via schedule_part
        r_mixed = await discovery.discover_collections(pg_session, query="Week Oct 4")
        assert any(c["slug"] == "nfl-2026-week-5" for c in r_mixed.collections)

        # Pure non-existent token + name misses cleanly
        r_miss = await discovery.discover_collections(pg_session, query="Week Feb 2026")
        assert r_miss.collections == []

        # Combined event_ids + market_ids UNION path finds both event-linked and market-linked collections
        r_union = await discovery.discover_collections(
            pg_session,
            event_ids=[events["wk6_a"]],
            market_ids=[market_id],
        )
        slugs = {c["slug"] for c in r_union.collections}
        assert {"nfl-2026-week-6", "nfl-2026-week-5"}.issubset(slugs)

    async def test_attach_search_collections_timeout_restores_timeout_on_real_pg(
        self, pg_session, monkeypatch
    ):
        from app.utils import search_collections as sc

        monkeypatch.setattr(sc, "search_collections_enabled", lambda: True)
        monkeypatch.setattr(
            sc, "_attach_theme_family_refs", lambda p: sc.asyncio.sleep(0, result=p)
        )
        await _seed(pg_session)
        await pg_session.execute(text("SET LOCAL statement_timeout = '12345ms'"))

        async def _slow_discover(db, **kwargs):
            await db.execute(text("SELECT pg_sleep(0.4)"))
            return discovery.CollectionDiscoveryResult(collections=[])

        monkeypatch.setattr(discovery, "discover_collections", _slow_discover)
        payload = {"query": "Week 5", "results": []}
        res = await sc.attach_search_collections(pg_session, payload, budget_seconds=0.05)
        assert "collections" in res.get("degraded", [])
        restored = (
            await pg_session.execute(text("SHOW statement_timeout"))
        ).scalar_one()
        assert restored == "12345ms"
        assert (await pg_session.execute(text("SELECT 1"))).scalar_one() == 1

    async def test_brief_title_sql_excludes_withdrawn_child_from_membership_and_dates_14102(
        self, pg_session
    ):
        """#14102 / #14058: withdrawn child parts never make a hub discoverable and
        never widen a published hub's first_game_at / last_game_at schedule range."""
        from app.models.models import Container, Event, EventEdge, Sport

        nfl = Sport(key="americanfootball_nfl", name="NFL", active=True)
        pg_session.add(nfl)
        await pg_session.flush()

        t_pub = datetime(2026, 10, 4, 17, 0, tzinfo=timezone.utc)
        t_withdrawn_late = datetime(2026, 10, 25, 17, 0, tzinfo=timezone.utc)
        t_withdrawn_only = datetime(2026, 10, 18, 17, 0, tzinfo=timezone.utc)

        ev_pub = Event(
            sport_id=nfl.id,
            home_team_name="Pub Home",
            away_team_name="Pub Away",
            commence_time=t_pub,
            status="scheduled",
        )
        ev_withdrawn_late = Event(
            sport_id=nfl.id,
            home_team_name="Late Withdrawn Home",
            away_team_name="Late Withdrawn Away",
            commence_time=t_withdrawn_late,
            status="scheduled",
        )
        ev_withdrawn_only = Event(
            sport_id=nfl.id,
            home_team_name="Only Withdrawn Home",
            away_team_name="Only Withdrawn Away",
            commence_time=t_withdrawn_only,
            status="scheduled",
        )
        pg_session.add_all([ev_pub, ev_withdrawn_late, ev_withdrawn_only])
        await pg_session.flush()

        hub_withdrawn_only = Container(
            kind="season",
            name="NFL 2026 · Week 14",
            slug="nfl-2026-week-14",
            status="scheduled",
            window_start=t_withdrawn_only,
            window_end=t_withdrawn_only + timedelta(days=7),
        )
        hub_mixed = Container(
            kind="season",
            name="NFL 2026 · Week 15",
            slug="nfl-2026-week-15",
            status="scheduled",
            window_start=t_pub,
            window_end=t_pub + timedelta(days=7),
        )
        pg_session.add_all([hub_withdrawn_only, hub_mixed])
        await pg_session.flush()

        part_withdrawn_only = Container(
            kind="season",
            name="Week 14 withdrawn draw",
            slug="nfl-2026-week-14-draw",
            status="scheduled",
            parent_container_id=hub_withdrawn_only.id,
        )
        part_mixed_pub = Container(
            kind="season",
            name="Week 15 published draw",
            slug="nfl-2026-week-15-pub",
            status="scheduled",
            parent_container_id=hub_mixed.id,
        )
        part_mixed_withdrawn = Container(
            kind="season",
            name="Week 15 withdrawn draw",
            slug="nfl-2026-week-15-withdrawn",
            status="scheduled",
            parent_container_id=hub_mixed.id,
        )
        pg_session.add_all([part_withdrawn_only, part_mixed_pub, part_mixed_withdrawn])
        await pg_session.flush()

        pg_session.add_all([
            EventEdge(
                parent_type="container",
                parent_id=part_withdrawn_only.id,
                child_type="event",
                child_id=ev_withdrawn_only.id,
                kind="contains",
                edge_class="match_winner",
                source="register",
                confidence=1,
            ),
            EventEdge(
                parent_type="container",
                parent_id=part_mixed_pub.id,
                child_type="event",
                child_id=ev_pub.id,
                kind="contains",
                edge_class="match_winner",
                source="register",
                confidence=1,
            ),
            EventEdge(
                parent_type="container",
                parent_id=part_mixed_withdrawn.id,
                child_type="event",
                child_id=ev_withdrawn_late.id,
                kind="contains",
                edge_class="match_winner",
                source="register",
                confidence=1,
            ),
        ])
        await pg_session.flush()

        for cid, state in (
            (hub_withdrawn_only.id, "published"),
            (hub_mixed.id, "published"),
            (part_withdrawn_only.id, "withdrawn"),
            (part_mixed_pub.id, "published"),
            (part_mixed_withdrawn.id, "withdrawn"),
        ):
            await pg_session.execute(
                text(
                    "UPDATE containers SET publication_state = :s, membership_revision = 1 "
                    "WHERE id = :id"
                ),
                {"s": state, "id": cid},
            )
        await pg_session.commit()

        res_withdrawn = await discovery.discover_collections(
            pg_session, query="Week 14", titles_only=True
        )
        assert res_withdrawn.collections == [], (
            f"withdrawn-only child made root hub discoverable: {res_withdrawn.collections}"
        )

        res_mixed = await discovery.discover_collections(
            pg_session, query="Week 15", titles_only=True
        )
        assert [c["slug"] for c in res_mixed.collections] == ["nfl-2026-week-15"]
        card_name = res_mixed.collections[0]["name"]
        assert "Oct 25" not in card_name, (
            f"withdrawn child date leaked into brief title schedule: {card_name!r}"
        )
