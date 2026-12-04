"""#4437 Decide 89-A on real Postgres: the copy's maintainer and its readers.

THE SHIP. "chi" and "mid" match outcome names over `open_futures_outcomes`
(open markets only) instead of `futures_outcomes`, and the dropdown and the
Search page answer exactly as they did. These run the real maintainer SQL and
the real routes against a real schema, then compare each route's answer with
the copy against its answer without it.

    SEARCH_TEST_DATABASE_URL=postgresql+asyncpg://localhost/bl_oo_4437 \\
        python3 -m pytest tests/integration/test_open_futures_outcomes_pg_4437.py -v
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the #4437 open-outcomes real-Postgres gate",
    ),
    pytest.mark.asyncio,
]


class _FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return False
        self.data[key] = value
        return True

    def setex(self, key, ttl, value):
        self.data[key] = value
        return True

    def delete(self, key):
        self.data.pop(key, None)
        return 1


@pytest.fixture
async def rig():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401  — registers every table on Base
    import app.services.database as database
    from app.models.models import FuturesMarket, FuturesOutcome, Sport
    from app.services.database import Base
    from app.utils import open_futures_outcomes as reader

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with maker() as s:
        nfl = Sport(key="americanfootball_nfl", name="NFL")
        s.add(nfl)
        await s.flush()

        def market(name, status="open", **kw):
            m = FuturesMarket(
                source="kalshi",
                external_id=f"K-{name}",
                name=name,
                market_type="championship",
                status=status,
                sport_id=nfl.id,
                market_tier=1,
                resolution_date=now + timedelta(days=60),
                **kw,
            )
            s.add(m)
            return m

        title = market("Pro Football Champion 2027")
        cubs = market("World Series 2025", status="closed")
        award = market("Rookie of the Year")
        await s.flush()
        for m, names in (
            (title, ["Chicago Bears", "Kansas City Chiefs", "Midland Rockhounds"]),
            (cubs, ["Chicago Cubs"]),
            (award, ["Chiara Rossi", "Ben Midgley"]),
        ):
            for i, n in enumerate(names):
                s.add(
                    FuturesOutcome(
                        market_id=m.id,
                        external_id=f"{m.external_id}:{i}",
                        name=n,
                        current_probability=0.2,
                    )
                )
        await s.commit()
        ids = {"title": title.id, "cubs": cubs.id, "award": award.id, "sport": nfl.id}

    fake = _FakeRedis()

    def _fresh_reader():
        reader._memo["at"] = None

    import app.tasks.base as task_base

    # `async_session_maker` is the app's module-level engine, here bound to this
    # fixture's loop, exactly the hazard a Celery child meets on its second pass.
    # `get_task_session` builds a fresh engine on DATABASE_URL per call.
    with patch("app.tasks.redis_state.get_redis_client", return_value=fake), patch.object(
        database, "async_session_maker", maker
    ), patch.object(task_base, "DATABASE_URL", DB_URL):
        _fresh_reader()
        yield {"maker": maker, "ids": ids, "redis": fake, "fresh": _fresh_reader, "now": now}
    reader._memo["at"] = None
    await engine.dispose()


async def _pass(rig, **kw):
    from app.tasks.open_futures_outcomes import _refresh_open_futures_outcomes

    out = await _refresh_open_futures_outcomes(**kw)
    rig["fresh"]()
    return out


async def _copy_rows(rig):
    from sqlalchemy import text

    async with rig["maker"]() as s:
        return sorted(
            (r.market_id, r.name)
            for r in (await s.execute(text("SELECT market_id, name FROM open_futures_outcomes"))).all()
        )


async def _matched(rig, term):
    from sqlalchemy import select

    from app.models.models import FuturesOutcome
    from app.routes.events import _outcome_market_ids

    async with rig["maker"]() as s:
        stmt = _outcome_market_ids(FuturesOutcome.name.ilike(f"%{term}%"))
        return sorted(set((await s.execute(select(stmt.subquery()))).scalars().all()))


async def test_the_first_pass_fills_open_markets_only_and_says_so(rig):
    out = await _pass(rig)
    assert out["terminal"] == "complete" and out["cycle_complete"] is True
    ids = rig["ids"]
    rows = await _copy_rows(rig)
    assert {m for m, _ in rows} == {ids["title"], ids["award"]}
    assert (ids["cubs"], "Chicago Cubs") not in rows


async def test_with_no_state_the_lookup_is_the_original(rig):
    from app.utils.open_futures_outcomes import open_outcomes_floor

    assert open_outcomes_floor() is None
    # The original reads every market's outcomes, closed ones included.
    assert rig["ids"]["cubs"] in await _matched(rig, "chi")


async def test_the_copy_answers_and_misses_no_new_outcome(rig):
    from app.models.models import FuturesOutcome

    await _pass(rig)
    ids = rig["ids"]
    assert await _matched(rig, "chi") == sorted([ids["title"], ids["award"]])
    # An outcome written AFTER the pass, on an open market: read directly,
    # above the reader floor, before any pass has copied it.
    async with rig["maker"]() as s:
        s.add(FuturesOutcome(market_id=ids["award"], external_id="late", name="Chimamanda Adichie"))
        await s.commit()
    assert "Chimamanda" not in str(await _copy_rows(rig))
    async with rig["maker"]() as s:
        from sqlalchemy import select

        from app.routes.events import _outcome_market_ids

        stmt = _outcome_market_ids(FuturesOutcome.name.ilike("%chimamanda%"))
        assert (await s.execute(select(stmt.subquery()))).scalars().all() == [ids["award"]]


async def test_a_closed_market_leaves_the_copy_on_the_next_pass(rig):
    from sqlalchemy import update

    from app.models.models import FuturesMarket

    await _pass(rig)
    async with rig["maker"]() as s:
        await s.execute(
            update(FuturesMarket).where(FuturesMarket.id == rig["ids"]["award"]).values(status="closed")
        )
        await s.commit()
    await _pass(rig)
    assert {m for m, _ in await _copy_rows(rig)} == {rig["ids"]["title"]}


async def test_a_renamed_outcome_is_reconciled_within_one_rotation(rig):
    from sqlalchemy import update

    from app.models.models import FuturesOutcome
    from app.tasks.open_futures_outcomes import SLICES

    await _pass(rig)
    async with rig["maker"]() as s:
        await s.execute(
            update(FuturesOutcome).where(FuturesOutcome.name == "Chicago Bears").values(name="Bears")
        )
        await s.commit()
    for _ in range(SLICES):
        await _pass(rig)
    names = [n for _, n in await _copy_rows(rig)]
    assert "Bears" in names and "Chicago Bears" not in names


async def test_a_stale_state_is_not_read(rig):
    import json

    from app.utils.open_futures_outcomes import STALE_AFTER_SECONDS, STATE_KEY, open_outcomes_floor

    await _pass(rig)
    assert open_outcomes_floor() is not None
    state = json.loads(rig["redis"].data[STATE_KEY])
    state["pass_at"] -= STALE_AFTER_SECONDS + 1
    rig["redis"].data[STATE_KEY] = json.dumps(state)
    rig["fresh"]()
    assert open_outcomes_floor() is None


async def test_a_partial_first_fill_is_not_read_and_resumes(rig):
    from app.utils.open_futures_outcomes import open_outcomes_floor

    out = await _pass(rig, budget_seconds=0)
    assert out["terminal"] == "partial" and out["cycle_complete"] is False
    assert open_outcomes_floor() is None
    out = await _pass(rig)
    assert out["cycle_complete"] is True and open_outcomes_floor() is not None


async def test_an_upgrade_refills_the_poll_fields_before_they_are_servable(rig):
    import json

    from sqlalchemy import select, update

    from app.models.models import FuturesOutcome, OpenFuturesOutcome
    from app.tasks.open_futures_outcomes import SLICES
    from app.utils.open_futures_outcomes import STATE_KEY, open_outcomes_floor

    await _pass(rig)
    state = json.loads(rig["redis"].data[STATE_KEY])
    del state["version"]
    rig["redis"].data[STATE_KEY] = json.dumps(state)
    rig["fresh"]()
    async with rig["maker"]() as session:
        await session.execute(
            update(OpenFuturesOutcome).values(
                external_id=None, is_winner=None, resolution_source=None
            )
        )
        await session.execute(
            update(FuturesOutcome)
            .where(FuturesOutcome.name == "Chiara Rossi")
            .values(is_winner=True, resolution_source="api_settlement")
        )
        await session.commit()

    assert open_outcomes_floor() is not None
    assert open_outcomes_floor(require_poll_fields=True) is None
    assert (await _pass(rig, budget_seconds=0))["cycle_complete"] is False
    assert open_outcomes_floor(require_poll_fields=True) is None
    assert len((await _pass(rig))["slices"]) == SLICES
    assert open_outcomes_floor(require_poll_fields=True) is not None

    async with rig["maker"]() as session:
        row = (await session.execute(
            select(
                OpenFuturesOutcome.external_id,
                OpenFuturesOutcome.is_winner,
                OpenFuturesOutcome.resolution_source,
            ).where(OpenFuturesOutcome.name == "Chiara Rossi")
        )).one()
    assert tuple(row) == ("K-Rookie of the Year:0", True, "api_settlement")


@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
async def test_poll_reads_new_legs_once_even_after_the_maintainer_copies_them(rig, venue):
    from sqlalchemy import select, text, update

    from app.models.models import FuturesMarket, FuturesOutcome, OpenFuturesOutcome
    from app.tasks import venue_poll_30s as poll
    from app.utils.open_futures_outcomes import open_outcomes_floor

    market_id = rig["ids"]["award"]
    if venue == "polymarket":
        async with rig["maker"]() as session:
            await session.execute(
                update(FuturesMarket)
                .where(FuturesMarket.id == market_id)
                .values(source=venue, market_metadata={"polymarket_event_id": "900"})
            )
            await session.commit()
    await _pass(rig)
    async with rig["maker"]() as session:
        new_leg = FuturesOutcome(market_id=market_id, external_id="new-leg", name="New contender")
        session.add(new_leg)
        await session.commit()
        assert await session.get(OpenFuturesOutcome, new_leg.id) is None

    builder = poll.kalshi_population_sql if venue == "kalshi" else poll.polymarket_population_sql
    for copied in (False, True):
        if copied:
            await _pass(rig)
        floor = open_outcomes_floor(require_poll_fields=True)
        assert floor is not None and new_leg.id > floor

        async with rig["maker"]() as session:
            assert (await session.get(OpenFuturesOutcome, new_leg.id) is not None) is copied
            if copied:
                copied_external_id = await session.scalar(
                    select(OpenFuturesOutcome.external_id)
                    .where(OpenFuturesOutcome.outcome_id == new_leg.id)
                )
                assert copied_external_id == "new-leg"
            binds = poll.population_binds([])
            legacy = (await session.execute(text(builder(True)), binds)).all()
            fast = (await session.execute(
                text(builder(True, use_outcome_copy=True)), {**binds, "reader_floor": floor}
            )).all()

        assert fast == legacy
        # The outcome id's place in a row, counted from the FRONT, per venue.
        # Counted from the back it moved when #14551 appended two columns to the
        # Polymarket select (kickoff_prop_name, stored_end_passed), and this
        # assertion then compared a market's name with an id and found none.
        leg_at = {"kalshi": 1, "polymarket": 2}[venue]
        assert all(isinstance(row[leg_at], int) for row in fast)
        assert sum(row[leg_at] == new_leg.id for row in fast) == 1


@pytest.mark.parametrize("settle_after_lookup", [False, True])
async def test_poll_cannot_reprice_a_settled_leg_from_a_stale_copy(
    rig, monkeypatch, settle_after_lookup
):
    from sqlalchemy import select, text

    from app.models.models import FuturesOddsSnapshot, FuturesOutcome, OpenFuturesOutcome
    from app.tasks import venue_poll_30s as poll
    from app.tasks.futures_price_refresh import ELIGIBLE_OUTCOMES_SQL

    await _pass(rig)
    market_id = rig["ids"]["award"]
    monkeypatch.setattr(poll, "_POPULATION", {})
    monkeypatch.setattr(poll, "_kalshi_open_arm", lambda: False)
    monkeypatch.setattr(poll, "shown_market_ids", lambda: [])
    async with rig["maker"]() as session:
        outcome_ids = list((await session.scalars(
            select(FuturesOutcome.id).where(FuturesOutcome.market_id == market_id)
            .order_by(FuturesOutcome.id)
        )).all())
        settled_id, live_id = outcome_ids
        await session.commit()

    async def settle():
        # This grade deliberately leaves the quote timestamps alone so the
        # price writer must consult settlement as well as its freshness fence.
        async with rig["maker"]() as session:
            await session.execute(text(
                "UPDATE futures_outcomes "
                "SET current_probability = 0, is_winner = false, resolution_source = 'api_settlement' "
                "WHERE id = :id"
            ), {"id": settled_id})
            await session.commit()

    if not settle_after_lookup:
        await settle()

    stats = {"unknown_outcomes": 0}
    async with rig["maker"]() as session:
        units = await poll.load_population(session, "kalshi", now_mono=1, stats=stats)
        assert stats["population_outcome_source"] == "open_futures_outcomes"
        unit = next(unit for unit in units if unit.key == str(market_id))
        legs = dict(unit.legs[market_id])
        assert set(legs) == {settled_id, live_id}
        copied_leg = await session.get(OpenFuturesOutcome, settled_id)
        assert copied_leg.resolution_source is None and copied_leg.is_winner is not True
        stored = await poll.load_state(session, outcome_ids)
        fetched_at = await poll.db_clock(session)
        await session.commit()

        if settle_after_lookup:
            execute = session.execute

            async def settle_between_read_and_write(stmt, *args, **kwargs):
                result = await execute(stmt, *args, **kwargs)
                if str(stmt) == ELIGIBLE_OUTCOMES_SQL:
                    await settle()
                return result

            monkeypatch.setattr(session, "execute", settle_between_read_and_write)

        await poll.write_market(
            session, venue="kalshi", market_id=market_id,
            priced=[
                {"external_id": external_id, "probability": 0.61, "yes_bid": 0.6, "yes_ask": 0.62}
                for external_id in legs.values()
            ],
            poll=poll.PollWrite(fetched_at, fetched_at, stored, frozenset(legs)),
            deferred=poll.DeferredPoints(),
            stats=stats,
        )

    async with rig["maker"]() as session:
        settled = await session.get(FuturesOutcome, settled_id)
        live = await session.get(FuturesOutcome, live_id)
        points = (await session.scalars(select(FuturesOddsSnapshot.outcome_id))).all()
    assert settled.current_probability == 0
    assert settled.resolution_source == "api_settlement"
    assert float(live.current_probability) == pytest.approx(0.61)
    assert points == [live_id]


async def test_both_routes_answer_the_same_with_the_copy(rig):
    """The ship's own check: what a reader sees is unchanged, only how it is read."""
    from httpx import ASGITransport, AsyncClient

    from app.main import app
    from app.services.database import get_db, get_db_rw

    async def _override():
        async with rig["maker"]() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override

    def _futures(path, body):
        if path == "typeahead":
            return sorted(
                (r.get("market_id") or r.get("id"), r.get("type"))
                for r in body.get("suggestions", [])
                if r.get("type") in ("futures", "market", "future")
            )
        return sorted(f.get("id") for f in body.get("futures", []))

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def _ask(path, q):
                r = await client.get(f"/api/events/{path}", params={"q": q, "debug_timing": 1})
                assert r.status_code == 200, (path, q, r.status_code)
                return _futures(path, r.json())

            import app.routes.events as events_mod
            from app.utils.open_futures_outcomes import STATE_KEY, open_outcomes_floor

            terms = ("chi", "mid", "chicago", "rossi")
            before = {(p, q): await _ask(p, q) for p in ("typeahead", "search") for q in terms}
            await _pass(rig)
            # Nothing a route cached may answer the second round.
            rig["redis"].data = {k: v for k, v in rig["redis"].data.items() if k == STATE_KEY}
            assert open_outcomes_floor() is not None
            served = []
            real = events_mod.market_ids_with_outcome

            def _spy(*a, **k):
                out = real(*a, **k)
                served.append(out is not None)
                return out

            with patch.object(events_mod, "market_ids_with_outcome", _spy):
                after = {(p, q): await _ask(p, q) for p in ("typeahead", "search") for q in terms}
    finally:
        app.dependency_overrides.clear()
    assert any(served), "CONTROL: no lookup read the copy, so this compared the original with itself"
    assert after == before
    assert any(before.values()), "CONTROL: the routes returned no futures at all"


def test_each_pass_survives_its_own_event_loop(rig):
    """Fable, #12358: the task runs under `asyncio.run` per invocation, and one
    prefork child runs many passes. A pass on the module-level engine checks out
    connections bound to a loop that has closed. Two passes, two loops."""
    import asyncio

    from app.tasks.open_futures_outcomes import _refresh_open_futures_outcomes

    first = asyncio.run(_refresh_open_futures_outcomes())
    second = asyncio.run(_refresh_open_futures_outcomes())
    assert first["terminal"] == "complete" and second["terminal"] == "complete"


async def test_a_reopened_market_returns_to_the_poll_population_on_the_next_pass(
    rig, monkeypatch
):
    """Fable (#13865): a closed market removed in Step 3 that later reopens
    restores ALL its outcomes (both existing ids <= reader_floor and any new id
    > reader_floor added on reopen) on the very next pass before SLICE_SQL
    would reach it, and poll.load_population sees every leg immediately."""
    import json

    from sqlalchemy import select, update

    from app.models.models import FuturesMarket, FuturesOutcome, OpenFuturesOutcome
    from app.tasks import venue_poll_30s as poll
    from app.tasks.open_futures_outcomes import SLICES
    from app.utils.open_futures_outcomes import STATE_KEY

    monkeypatch.setattr(poll, "_POPULATION", {})
    monkeypatch.setattr(poll, "_kalshi_open_arm", lambda: False)
    monkeypatch.setattr(poll, "shown_market_ids", lambda: [])

    market_id = rig["ids"]["award"]
    await _pass(rig)

    # 1. Close the market; next pass removes all its rows from open_futures_outcomes.
    async with rig["maker"]() as session:
        await session.execute(
            update(FuturesMarket)
            .where(FuturesMarket.id == market_id)
            .values(status="closed")
        )
        await session.commit()
    close_out = await _pass(rig)
    assert close_out["closed"] == 2
    assert close_out["reopened_markets"] == 0
    assert close_out["reopened"] == 0
    assert isinstance(close_out["reopened_seconds"], float) and close_out["reopened_seconds"] >= 0.0
    assert {m for m, _ in await _copy_rows(rig)} == {rig["ids"]["title"]}

    state = json.loads(rig["redis"].data[STATE_KEY])
    floor_before_reopen = state["reader_floor"]
    next_slice = state["slice_cursor"]
    # Confirm SLICE_SQL on the upcoming pass does NOT touch this market.
    assert market_id % SLICES != next_slice

    # 2. Reopen the market while adding a new outcome above reader_floor so
    # both existing legs (<= floor) and the new leg (> floor) must return via
    # _sync_reopened_markets running before DELTA_SQL.
    async with rig["maker"]() as session:
        await session.execute(
            update(FuturesMarket)
            .where(FuturesMarket.id == market_id)
            .values(status="open")
        )
        new_leg = FuturesOutcome(
            market_id=market_id,
            external_id="K-Rookie of the Year:reopened",
            name="Alex Reopened",
            current_probability=0.25,
        )
        session.add(new_leg)
        await session.commit()
        assert new_leg.id > floor_before_reopen
        expected_ids = set(
            (
                await session.scalars(
                    select(FuturesOutcome.id).where(FuturesOutcome.market_id == market_id)
                )
            ).all()
        )
        assert len(expected_ids) == 3

    # 3. Run ONE steady pass (SLICE_SQL visits `next_slice != market_id % SLICES`).
    reopen_out = await _pass(rig)
    assert reopen_out["reopened_markets"] == 1
    assert reopen_out["reopened"] == 3
    assert isinstance(reopen_out["reopened_seconds"], float) and reopen_out["reopened_seconds"] >= 0.0

    async with rig["maker"]() as session:
        copied_ids = set(
            (
                await session.scalars(
                    select(OpenFuturesOutcome.outcome_id).where(
                        OpenFuturesOutcome.market_id == market_id
                    )
                )
            ).all()
        )
        assert copied_ids == expected_ids

        monkeypatch.setattr(poll, "_POPULATION", {})
        stats: dict = {}
        units = await poll.load_population(session, "kalshi", now_mono=1, stats=stats)
        assert stats["population_outcome_source"] == "open_futures_outcomes"
        unit = next(u for u in units if u.key == str(market_id))
        assert set(dict(unit.legs[market_id])) == expected_ids
