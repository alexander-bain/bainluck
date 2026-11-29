"""LAT-P030 / #1494 — the odds-enrichment rewrite returns the SAME ROWS, on real Postgres.

Why this file exists
--------------------
``search_events`` used to read the full snapshot history of every event on the results
page in order to keep one row per bookmaker. Measured against production 2026-08-10 on
the 25 events a ``red sox`` search actually returns: **78,800 rows read to return 299,
6,724ms** — and ``?debug_timing=1`` put ``event_odds_query`` at 84-95% of every slow
team query. One measured Red Sox event carries 13,522 snapshots across 19 bookmakers.

The replacement enumerates bookmakers with a recursive loose index scan and fetches
exactly one row per ``(event, bookmaker)``: **947 rows, 185ms**, a 36x cut on the
dominant stage.

That trade is only safe if the OUTPUT is identical, and identity is not something a
source-shape assertion can establish — ``test_search_latency_contract.py`` pins the
shape, and a shape can be right while the rows are wrong. So this file EXECUTES both
statements — the live helper and the shape it replaced — against a real database and
diffs the rows.

Real Postgres is mandatory, not preferred
-----------------------------------------
``LATERAL``, ``DISTINCT ON`` and ``WITH RECURSIVE`` are Postgres constructs and the
whole subject is the planner's behaviour, so there is no SQLite fallback worth having.
Opt-in on ``SEARCH_TEST_DATABASE_URL``, following
``tests/integration/test_search_recall_contract.py`` and the
``search-recall`` CI job that supplies one. **This file is added to that job's pytest
invocation** — a real-Postgres test that no job runs is a test that never runs, and
pytest exits 0 when everything skips.

SCOPE LIMIT — read before quoting a green run
---------------------------------------------
This proves EQUIVALENCE on seeded data, not the speedup. The seed is a few hundred rows,
so both shapes are fast here and a wall-clock assertion would prove nothing (and would
be flaky on CI hardware besides). The 36x is a production measurement, recorded in the
call-site comment and the queue report; this gate's job is to ensure the fast shape
never starts returning different rows than the slow one it replaced.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import and_, func, select, text, true
from sqlalchemy.orm import aliased

from app.models.models import Event, OddsSnapshot, Sport
from app.routes.events import latest_odds_per_bookmaker_query

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres odds-enrichment "
            "equivalence gate (the search-recall CI job provides one)"
        ),
    ),
]

# A fixed instant. Never seed relative to `datetime.now()` across a date boundary —
# gotcha #44 red-blocked two deploys exactly that way.
_T0 = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)

# Seed constants, referenced as LITERALS in the assertions below. LAT-P026 shipped a
# guard that read the same constant it checked and therefore pinned nothing.
_DEEP_HISTORY_STEPS = 40
_DEEP_BOOKMAKERS = ("zenith", "acme", "meridian")  # alphabetical != insertion order


def _replaced_shape_query(event_ids):
    """The shape LAT-P030 removed: a per-event LATERAL ``DISTINCT ON (bookmaker)``.

    Kept HERE, in the test, rather than in the route: this is the oracle the new query
    is diffed against, and it must not be reachable from production code.
    """
    latest = (
        select(OddsSnapshot)
        .where(OddsSnapshot.event_id == Event.id)
        .distinct(OddsSnapshot.bookmaker)
        .order_by(
            OddsSnapshot.bookmaker,
            OddsSnapshot.captured_at.desc(),
            OddsSnapshot.id.desc(),
        )
        .lateral("legacy_latest_snap")
    )
    snap = aliased(OddsSnapshot, latest)
    return (
        select(snap)
        .select_from(Event)
        .join(latest, true())
        .where(Event.id.in_(event_ids))
    )


def _key(rows):
    """Order-independent comparison across every column that reaches the response."""
    return sorted(
        tuple(getattr(s, column.key) for column in OddsSnapshot.__table__.columns)
        for s in rows
    )


async def _seed(session):
    """Four events chosen for the cases where the two shapes could disagree."""
    sport = Sport(key="baseball_mlb_p030", name="LAT-P030 MLB", active=True)
    session.add(sport)
    await session.flush()

    events = []
    for i in range(4):
        ev = Event(
            sport_id=sport.id,
            home_team_name=f"P030 Home {i}",
            away_team_name=f"P030 Away {i}",
            commence_time=_T0 + timedelta(days=i),
            status="scheduled",
        )
        session.add(ev)
        events.append(ev)
    await session.flush()

    # Event 0 — deep history over several bookmakers, the case that made the old shape
    # slow. Alphabetical order deliberately differs from insertion order, so a walk
    # that follows insertion rather than the index ordering is caught.
    for depth in range(_DEEP_HISTORY_STEPS):
        for bk in _DEEP_BOOKMAKERS:
            session.add(
                OddsSnapshot(
                    event_id=events[0].id,
                    bookmaker=bk,
                    captured_at=_T0 + timedelta(minutes=depth),
                    home_moneyline=-110 - depth,
                    away_moneyline=100 + depth,
                )
            )

    # Event 1 — exactly one bookmaker: the walk must terminate after a single step.
    for depth in range(5):
        session.add(
            OddsSnapshot(
                event_id=events[1].id,
                bookmaker="solo",
                captured_at=_T0 + timedelta(minutes=depth),
                home_moneyline=-200 + depth,
            )
        )

    # Event 2 — two rows TIED on captured_at. Only the `id DESC` tiebreak decides, and
    # both shapes must decide it the same way.
    for _ in range(2):
        session.add(
            OddsSnapshot(
                event_id=events[2].id,
                bookmaker="tied",
                captured_at=_T0,
                home_moneyline=-150,
            )
        )

    # Event 3 — no snapshots at all: the walk's first min() is NULL immediately, so the
    # event must contribute ZERO rows, not a NULL-bookmaker terminator row.

    await session.commit()
    return [e.id for e in events]


@pytest.fixture
async def seeded_db():
    """Real Postgres, real schema, real rows.

    Function-scoped deliberately: ``pytest.ini`` leaves
    ``asyncio_default_fixture_loop_scope`` unset, so a module-scoped async fixture would
    outlive the function-scoped event loop that created its engine.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        event_ids = await _seed(session)

    async with maker() as session:
        yield session, event_ids

    await engine.dispose()


async def test_rewrite_returns_the_same_rows_as_the_shape_it_replaced(seeded_db):
    session, event_ids = seeded_db

    new_rows = (
        await session.execute(latest_odds_per_bookmaker_query(event_ids))
    ).scalars().all()
    old_rows = (await session.execute(_replaced_shape_query(event_ids))).scalars().all()

    assert _key(new_rows) == _key(old_rows), (
        "the loose-index-scan rewrite returned different rows than the DISTINCT ON "
        "shape it replaced — a correctness regression, not a latency change"
    )
    # Pin the cardinality as a literal too: a query returning nothing at all would
    # otherwise "agree" with an oracle that also returned nothing.
    assert len(new_rows) == 5, (
        f"expected 3 bookmakers + 1 + 1 = 5 latest snapshots, got {len(new_rows)}"
    )


async def test_the_walk_returns_one_row_per_bookmaker_not_per_snapshot(seeded_db):
    """The reason the rewrite exists: event 0 carries 120 snapshots over 3 bookmakers
    and the answer is 3 rows. Deep history must not change the result."""
    session, event_ids = seeded_db

    rows = (
        await session.execute(latest_odds_per_bookmaker_query([event_ids[0]]))
    ).scalars().all()

    assert sorted(r.bookmaker for r in rows) == ["acme", "meridian", "zenith"]
    # the LATEST per bookmaker is the last depth seeded — asserted as a literal
    assert {r.home_moneyline for r in rows} == {-149}
    assert all(r.captured_at == _T0 + timedelta(minutes=39) for r in rows)


async def test_an_event_with_no_snapshots_contributes_no_terminator_row(seeded_db):
    """The recursive walk emits a NULL-bookmaker row per event when its bookmakers run
    out. If that terminator escaped the final filter it would arrive as a snapshot with
    no bookmaker and poison the aggregation downstream."""
    session, event_ids = seeded_db

    rows = (
        await session.execute(latest_odds_per_bookmaker_query([event_ids[3]]))
    ).scalars().all()

    assert rows == [], "an event with no odds must contribute zero rows"


async def test_the_captured_at_tie_is_broken_identically_by_both_shapes(seeded_db):
    """``row_number()`` left this arbitrary; both surviving shapes must agree."""
    session, event_ids = seeded_db
    tied_event = event_ids[2]

    new_rows = (
        await session.execute(latest_odds_per_bookmaker_query([tied_event]))
    ).scalars().all()
    old_rows = (await session.execute(_replaced_shape_query([tied_event]))).scalars().all()

    assert len(new_rows) == 1 and len(old_rows) == 1
    assert new_rows[0].id == old_rows[0].id

    all_tied = (
        await session.execute(
            select(OddsSnapshot.id).where(OddsSnapshot.event_id == tied_event)
        )
    ).scalars().all()
    assert new_rows[0].id == max(all_tied), "the tie must resolve to the HIGHER id"


async def test_the_walk_covers_every_bookmaker_present(seeded_db):
    """A skip-scan that advances wrongly drops a bookmaker's odds silently — the
    response still renders, just with a book missing. Assert full coverage against the
    distinct set actually in the table."""
    session, event_ids = seeded_db

    present = set(
        (
            await session.execute(
                select(OddsSnapshot.bookmaker).where(
                    OddsSnapshot.event_id.in_(event_ids)
                ).distinct()
            )
        ).scalars().all()
    )
    returned = {
        r.bookmaker
        for r in (
            await session.execute(latest_odds_per_bookmaker_query(event_ids))
        ).scalars().all()
    }

    assert returned == present, f"bookmakers dropped by the walk: {present - returned}"


# ---------------------------------------------------------------------------
# LAT-P107 / #1605 — the OTHER two call sites, against the shape THEY replaced
# ---------------------------------------------------------------------------
#
# The oracle above (`_replaced_shape_query`) is the DISTINCT ON form, which is what
# LAT-P030 replaced on the search route. `GET /api/events` and `GET /api/events/{id}`
# never had that intermediate form — they still carried the ORIGINAL `row_number()`
# window, and the two windows are not even the same window: the page one partitions
# by `(event_id, bookmaker)` and joins back by id, the detail one partitions by
# `bookmaker` alone under a `WHERE event_id = :id` and projects ids for a second
# round trip.
#
# So diffing against the DISTINCT ON oracle would prove the new query agrees with a
# shape those routes never ran. Both originals are reconstructed here instead.


def _row_number_page_shape_query(event_ids):
    """`list_events` as it stood before LAT-P107.

    `id DESC` is added to the ordering, which production did NOT have. That is
    deliberate and it is the ONE accepted behavioural difference of the rewrite,
    already ratified: `row_number()` left the choice among equal `captured_at`
    arbitrary, so an oracle without the tiebreak would make a coin flip look like a
    disagreement and this test would be asking a question that has no answer. The
    tie is asserted on its own terms in
    `test_both_replaced_windows_agree_on_cardinality_even_where_the_tie_was_arbitrary`.
    """
    ranked = (
        select(
            OddsSnapshot.id,
            OddsSnapshot.event_id,
            func.row_number()
            .over(
                partition_by=[OddsSnapshot.event_id, OddsSnapshot.bookmaker],
                order_by=[OddsSnapshot.captured_at.desc(), OddsSnapshot.id.desc()],
            )
            .label("rn"),
        )
        .where(OddsSnapshot.event_id.in_(event_ids))
        .subquery()
    )
    return select(OddsSnapshot).join(
        ranked,
        and_(OddsSnapshot.id == ranked.c.id, ranked.c.rn == 1),
    )


def _row_number_detail_shape_query(event_id):
    """`get_event` as it stood before LAT-P107: partition by bookmaker alone, one
    event, ids projected for a second fetch. Same `id DESC` note as above."""
    ranked = (
        select(
            OddsSnapshot.id,
            func.row_number()
            .over(
                partition_by=OddsSnapshot.bookmaker,
                order_by=[OddsSnapshot.captured_at.desc(), OddsSnapshot.id.desc()],
            )
            .label("rn"),
        )
        .where(OddsSnapshot.event_id == event_id)
        .subquery()
    )
    return select(OddsSnapshot).join(
        ranked,
        and_(OddsSnapshot.id == ranked.c.id, ranked.c.rn == 1),
    )


async def test_the_page_rewrite_matches_the_window_shape_list_events_replaced(seeded_db):
    """`GET /api/events`. Set identity across all four seeded events at once."""
    session, event_ids = seeded_db

    new_rows = (
        await session.execute(latest_odds_per_bookmaker_query(event_ids))
    ).scalars().all()
    old_rows = (
        await session.execute(_row_number_page_shape_query(event_ids))
    ).scalars().all()

    assert _key(new_rows) == _key(old_rows), (
        "list_events' rewrite returned different rows than the row_number() window "
        "it replaced — a correctness regression, not a latency change"
    )
    assert len(new_rows) == 5, (
        f"expected 3 bookmakers + 1 + 1 = 5 latest snapshots, got {len(new_rows)}"
    )


async def test_the_detail_rewrite_matches_the_window_shape_get_event_replaced(seeded_db):
    """`GET /api/events/{event_id}`. Driven on the DEEP event — 120 snapshots over 3
    bookmakers — because a single-event call is the case where the old window read
    the most and the new walk reads the least, and it is the one a reader waits on."""
    session, event_ids = seeded_db
    deep = event_ids[0]

    new_rows = (
        await session.execute(latest_odds_per_bookmaker_query([deep]))
    ).scalars().all()
    old_rows = (
        await session.execute(_row_number_detail_shape_query(deep))
    ).scalars().all()

    assert _key(new_rows) == _key(old_rows)
    assert len(new_rows) == len(_DEEP_BOOKMAKERS) == 3, (
        f"one row per bookmaker, not per snapshot: got {len(new_rows)} from "
        f"{_DEEP_HISTORY_STEPS * len(_DEEP_BOOKMAKERS)} seeded rows"
    )


async def test_the_detail_rewrite_returns_nothing_for_an_event_with_no_snapshots(
    seeded_db,
):
    """Event 3 has no snapshots. The old detail path produced an empty id list and
    skipped its second query entirely; the walk's first `min()` is NULL immediately.
    Both must yield zero rows — NOT one NULL-bookmaker terminator row, which would
    reach `_format_event` as a snapshot that does not exist."""
    session, event_ids = seeded_db

    rows = (
        await session.execute(latest_odds_per_bookmaker_query([event_ids[3]]))
    ).scalars().all()

    assert rows == []


async def test_both_replaced_windows_agree_on_cardinality_even_where_the_tie_was_arbitrary(
    seeded_db,
):
    """Event 2 holds two rows tied on `captured_at`. Production's `row_number()` had
    no tiebreak, so WHICH row it returned was arbitrary — that is precisely the
    behaviour the rewrite makes deterministic, and it is why the oracles above are
    given an `id DESC` they never had.

    What must hold regardless of the coin flip is that exactly ONE row comes back for
    that bookmaker. A rewrite that returned two would double a book's odds in the
    aggregate; one that returned zero would drop it. Asserted against the untiebroken
    window, which is what production actually ran."""
    session, event_ids = seeded_db
    tied_event = event_ids[2]

    untiebroken = (
        select(
            OddsSnapshot.id,
            func.row_number()
            .over(
                partition_by=OddsSnapshot.bookmaker,
                order_by=OddsSnapshot.captured_at.desc(),
            )
            .label("rn"),
        )
        .where(OddsSnapshot.event_id == tied_event)
        .subquery()
    )
    old_n = len(
        (
            await session.execute(select(untiebroken.c.id).where(untiebroken.c.rn == 1))
        ).scalars().all()
    )
    new_rows = (
        await session.execute(latest_odds_per_bookmaker_query([tied_event]))
    ).scalars().all()

    assert old_n == len(new_rows) == 1


async def test_latest_clock_precedes_id_even_after_an_old_read_is_backfilled(seeded_db):
    """A larger id is not a newer quote; equal clocks still choose the larger id."""
    session, event_ids = seeded_db
    event_id = event_ids[3]
    quotes = [
        OddsSnapshot(event_id=event_id, bookmaker="clock", captured_at=_T0,
                     home_moneyline=-110, away_win_probability=0.49),
        OddsSnapshot(event_id=event_id, bookmaker="clock", captured_at=_T0,
                     home_moneyline=-120, away_win_probability=0.48),
        OddsSnapshot(event_id=event_id, bookmaker="clock", captured_at=_T0-timedelta(days=1),
                     home_moneyline=-900, away_win_probability=0.1),
    ]
    session.add_all(quotes)
    await session.flush()
    rows = (await session.execute(latest_odds_per_bookmaker_query([event_id]))).scalars().all()
    old = (await session.execute(_replaced_shape_query([event_id]))).scalars().all()
    assert _key(rows) == _key(old)
    assert len(rows) == 1
    assert rows[0].id == quotes[1].id
    assert rows[0].home_moneyline == -120


async def test_deep_history_is_not_read_to_break_a_latest_clock_tie(seeded_db):
    """#12337: bound work on the existing three-column index, not a timer.

    The live Week 10 miss spent 2.46 seconds in bookmaker odds. The old mixed
    timestamp/id sort can visit a book's whole history; the index has no id key.
    A real plan must visit fewer than 100 rows of an 8,194-row history here.
    The generous row bound tolerates planner choices without a flaky time gate.
    """
    from sqlalchemy.dialects import postgresql

    session, event_ids = seeded_db
    event_id = event_ids[3]
    # This is the existing migration index, not a new production index.
    await session.execute(text(
        "CREATE INDEX odds_seek_test ON odds_snapshots (event_id, bookmaker, captured_at)"
    ))
    # Raw SQL bypasses the model's client-side default for this NOT NULL column.
    await session.execute(text("""
        INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_moneyline, reading_count)
        SELECT :event_id, 'deep', cast(:start AS timestamptz) + n * interval '1 second', -110, 1
        FROM generate_series(1, 8192) n
    """), {"event_id": event_id, "start": _T0})
    tied = OddsSnapshot(event_id=event_id, bookmaker="deep",
                        captured_at=_T0+timedelta(seconds=8192), home_moneyline=-130)
    session.add(tied)
    await session.flush()
    session.add(OddsSnapshot(event_id=event_id, bookmaker="deep",
                             captured_at=_T0, home_moneyline=-999))
    await session.flush()
    await session.execute(text("ANALYZE odds_snapshots"))
    query = latest_odds_per_bookmaker_query([event_id])
    rows = (await session.execute(query)).scalars().all()
    assert len(rows) == 1 and rows[0].id == tied.id
    assert rows[0].home_moneyline == -130
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    result = (await session.execute(text("EXPLAIN (ANALYZE, FORMAT JSON) " + sql))).scalar_one()

    def visited(node):
        own = 0
        if node.get("Relation Name") == "odds_snapshots":
            own = (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0)) * node.get("Actual Loops", 0)
        return own + sum(visited(child) for child in node.get("Plans", []))

    assert visited(result[0]["Plan"]) < 100, result


# ── #13573 Search < 2s real-Postgres proofs (parallel equivalence + 5 fault guards) ──


def _fake_search_request_13573(query: str = "testlakers"):
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/events/search",
        "query_string": f"q={query}&debug_timing=1".encode("utf-8"),
        "headers": [],
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


@pytest.fixture
async def pg_maker_13573():
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.services.database import Base

    engine = create_async_engine(DB_URL, pool_size=10, max_overflow=5)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(lambda s: Base.metadata.create_all(s, checkfirst=True))
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_odds_snapshots_bookmaker_closing "
                "ON odds_snapshots (event_id, bookmaker, captured_at DESC)"
            )
        )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield engine, maker
    await engine.dispose()


async def _cleanup_pg_fixture_13573(
    maker,
    *,
    sport_ids: list[int],
    ev_min: int,
    ev_max: int,
    fm_min: int,
    fm_max: int,
    team_ids: list[int],
):
    async with maker() as s:
        await s.execute(text("DELETE FROM odds_snapshots WHERE event_id BETWEEN :a AND :b"), {"a": ev_min, "b": ev_max})
        await s.execute(text("DELETE FROM futures_outcomes WHERE market_id BETWEEN :a AND :b"), {"a": fm_min, "b": fm_max})
        await s.execute(text("DELETE FROM futures_markets WHERE id BETWEEN :a AND :b"), {"a": fm_min, "b": fm_max})
        await s.execute(text("DELETE FROM events WHERE id BETWEEN :a AND :b"), {"a": ev_min, "b": ev_max})
        if team_ids:
            await s.execute(text("DELETE FROM teams WHERE id = ANY(:tids)"), {"tids": team_ids})
        if sport_ids:
            await s.execute(text("DELETE FROM sports WHERE id = ANY(:sids)"), {"sids": sport_ids})
        await s.commit()


async def _seed_13573(maker):
    from app.models.models import FuturesMarket, FuturesOutcome, Team

    sport_id = 9_135_731
    team_ids = [9_135_731, 9_135_732]
    ev_base = 9_135_7300
    fm_base = 9_135_7300
    now = datetime.now(timezone.utc)
    await _cleanup_pg_fixture_13573(
        maker,
        sport_ids=[sport_id, sport_id + 1],
        ev_min=ev_base,
        ev_max=ev_base + 50,
        fm_min=fm_base,
        fm_max=fm_base + 50,
        team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
    )
    async with maker() as s:
        s.add(Sport(id=sport_id, key="basketball_nba_s13573", name="NBA S13573", active=True))
        s.add(Team(id=team_ids[0], sport_id=sport_id, name="TestLakers 13573", slug="testlakers-13573"))
        s.add(Team(id=team_ids[1], sport_id=sport_id, name="TestCeltics 13573", slug="testceltics-13573"))

        events = []
        for i in range(16):
            settled = i < 8
            ct = now - timedelta(days=i + 1) if settled else now + timedelta(days=i + 1)
            ev = Event(
                id=ev_base + i,
                sport_id=sport_id,
                home_team_id=team_ids[0],
                away_team_id=team_ids[1],
                home_team_name="TestLakers 13573",
                away_team_name="TestCeltics 13573",
                commence_time=ct,
                commence_time_source="odds_api",
                status="completed" if settled else "scheduled",
                home_score=110 if settled else None,
                away_score=102 if settled else None,
                win_probability_sources={"betting": 0.62, "betting_book_count": 3},
                opening_home_probability=0.58,
                opening_away_probability=0.42,
                external_id=f"s13573_ev_{i}",
            )
            s.add(ev)
            events.append(ev)
        await s.flush()

        for ev in events:
            for bk_idx, bk in enumerate(("draftkings", "fanduel", "betmgm")):
                s.add(
                    OddsSnapshot(
                        event_id=ev.id,
                        bookmaker=bk,
                        captured_at=ev.commence_time - timedelta(minutes=30 + bk_idx * 10),
                        home_win_probability=0.60 + bk_idx * 0.01,
                        away_win_probability=0.40 - bk_idx * 0.01,
                        home_moneyline=-150,
                        away_moneyline=130,
                        home_spread=-3.5,
                        over_under=222.5,
                        projected_home_score=113.0,
                        projected_away_score=109.5,
                        reading_count=1,
                    )
                )

        fm = FuturesMarket(
            id=fm_base + 1,
            sport_id=sport_id,
            source="kalshi",
            external_id="KXS13573-TESTLAKERS",
            name="TestLakers 13573 Championship Winner",
            category="sports",
            status="open",
            mutually_exclusive=True,
            market_tier=1,
            volume=500_000.0,
        )
        s.add(fm)
        await s.flush()
        s.add(
            FuturesOutcome(
                id=fm_base + 1,
                market_id=fm.id,
                external_id="OUT_TESTLAKERS",
                name="TestLakers 13573",
                current_probability=0.35,
                last_updated=now - timedelta(minutes=5),
            )
        )
        s.add(
            FuturesOutcome(
                id=fm_base + 2,
                market_id=fm.id,
                external_id="OUT_TESTCELTICS",
                name="TestCeltics 13573",
                current_probability=0.25,
                last_updated=now - timedelta(minutes=5),
            )
        )
        await s.commit()
    return now, [sport_id], team_ids, ev_base, fm_base


async def test_pg_13573_parallel_ugr_odds_and_search_equivalence(pg_maker_13573, monkeypatch):
    from unittest.mock import AsyncMock, patch
    from fastapi import Response
    from sqlalchemy.ext.asyncio import AsyncEngine
    from sqlalchemy.orm import selectinload

    from app.routes import events as events_route
    from app.utils import unified_game_read as ugr_mod

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    try:
        # 1. Parallel ugr_odds chunks match serial ugr_odds identically
        ugr_mod.clear_unified_odds_snapshot_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "0")
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_PARALLEL_CHUNKS_ENV, "0")
        async with maker() as db:
            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 15))
                    .order_by(Event.id)
                )
            ).scalars().all()
            serial_batch = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        ugr_mod.clear_unified_odds_snapshot_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_PARALLEL_CHUNKS_ENV, "1")
        async with maker() as db:
            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 15))
                    .order_by(Event.id)
                )
            ).scalars().all()
            assert isinstance(ugr_mod.resolve_postgres_async_engine(db), AsyncEngine)
            parallel_batch = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        assert sorted(serial_batch.odds_map.keys()) == sorted(parallel_batch.odds_map.keys())
        for eid in serial_batch.odds_map:
            assert serial_batch.odds_map[eid]["aggregated"] == parallel_batch.odds_map[eid]["aggregated"]
            assert serial_batch.odds_map[eid]["captured_at"] == parallel_batch.odds_map[eid]["captured_at"]
            s_snaps = sorted(
                (s.id, s.bookmaker, float(s.home_win_probability))
                for s in serial_batch.odds_map[eid]["snapshots"]
            )
            p_snaps = sorted(
                (s.id, s.bookmaker, float(s.home_win_probability))
                for s in parallel_batch.odds_map[eid]["snapshots"]
            )
            assert s_snaps == p_snaps
            assert serial_batch.by_id[eid].bookmaker_count == parallel_batch.by_id[eid].bookmaker_count

        # 2. Full search_events serial vs parallel yields identical payload & projections
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "0")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "0")
        async with maker() as db:
            serial_payload = await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        async with maker() as db:
            parallel_payload = await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert parallel_payload[section] == serial_payload[section], f"Mismatch in {section}"
        settled_rows = [r for r in parallel_payload["results"] if r["id"] < ev_base + 8]
        assert settled_rows and all("pregame_projection" in r for r in settled_rows)
        assert "wall_ms" in parallel_payload["debug_timing"]
        p_ms = parallel_payload["debug_timing"]["parallel_ms"]
        assert "futures" in p_ms
        assert "prematch_odds" in p_ms
        assert "pregame_projection" in p_ms

        # 3. Pool exhaustion falls back cleanly to serial execution with identical output
        with patch.object(ugr_mod, "parallel_pool_headroom_ok", return_value=False):
            async with maker() as db:
                fallback_payload = await events_route.search_events(
                    request=_fake_search_request_13573("testlakers"),
                    response=Response(),
                    q="testlakers",
                    sport=None,
                    tags=None,
                    page=1,
                    per_page=25,
                    days_back=30,
                    include_upcoming=True,
                    debug_timing=True,
                    db=db,
                    current_user=None,
                )
        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert fallback_payload[section] == serial_payload[section]
        assert fallback_payload["debug_timing"]["parallel_ms"] == {}

        # 4. Multi-term query without events overlaps futures before event_count
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "0")
        async with maker() as db:
            mt_serial = await events_route.search_events(
                request=_fake_search_request_13573("testlakers+championship"),
                response=Response(),
                q="testlakers championship",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        async with maker() as db:
            mt_parallel = await events_route.search_events(
                request=_fake_search_request_13573("testlakers+championship"),
                response=Response(),
                q="testlakers championship",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )
        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert mt_parallel[section] == mt_serial[section]
        assert "futures" in mt_parallel["debug_timing"]["parallel_ms"]
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_ugr_ext_cand_union_preserves_shared_filters(pg_maker_13573):
    from sqlalchemy.orm import selectinload

    from app.utils import unified_game_read as ugr_mod

    engine, maker = pg_maker_13573
    ev_base = 9_135_7300
    sids = [9_135_731, 9_135_732]
    await _cleanup_pg_fixture_13573(
        maker,
        sport_ids=sids,
        ev_min=ev_base,
        ev_max=ev_base + 50,
        fm_min=9_135_7300,
        fm_max=9_135_7350,
        team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
    )
    ct = _T0 + timedelta(days=2)
    valid_id = ev_base + 2
    retired_id = ev_base + 3
    dup_id = ev_base + 4
    unpriced_id = ev_base + 5
    try:
        async with maker() as s:
            s.add(Sport(id=sids[0], key="basketball_nba_s13573", name="NBA S13573", active=True))
            s.add(Sport(id=sids[1], key="nhl_test", name="NHL S13573", active=True))
            # Page has events in 2 distinct sports -> forces ugr_ext_cand UNION CTE on Postgres
            s.add(
                Event(
                    id=ev_base,
                    sport_id=sids[0],
                    home_team_name="Page NBA Home",
                    away_team_name="Page NBA Away",
                    commence_time=ct,
                    status="scheduled",
                    win_probability_sources={"betting": 0.55},
                    external_id="s13573_cand_page_0",
                )
            )
            s.add(
                Event(
                    id=ev_base + 1,
                    sport_id=sids[1],
                    home_team_name="Page NHL Home",
                    away_team_name="Page NHL Away",
                    commence_time=ct,
                    status="scheduled",
                    win_probability_sources={"betting": 0.55},
                    external_id="s13573_cand_page_1",
                )
            )
            # External candidates inside same sport/time band
            s.add(
                Event(
                    id=valid_id,
                    sport_id=sids[0],
                    home_team_name="Valid External Home",
                    away_team_name="Valid External Away",
                    commence_time=ct,
                    status="scheduled",
                    win_probability_sources={"betting": 0.60},
                    external_id="s13573_cand_valid",
                )
            )
            s.add(
                Event(
                    id=retired_id,
                    sport_id=sids[0],
                    home_team_name="Retired External Home",
                    away_team_name="Retired External Away",
                    commence_time=ct,
                    status="voided",
                    win_probability_sources={"betting": 0.60},
                    external_id="s13573_cand_retired",
                )
            )
            s.add(
                Event(
                    id=dup_id,
                    sport_id=sids[0],
                    home_team_name="Duplicate External Home",
                    away_team_name="Duplicate External Away",
                    commence_time=ct,
                    status="scheduled",
                    win_probability_sources={"betting": 0.60},
                    event_tags=[f"provenance:duplicate-of:{ev_base}"],
                    external_id="s13573_cand_dup",
                )
            )
            s.add(
                Event(
                    id=unpriced_id,
                    sport_id=sids[0],
                    home_team_name="Unpriced External Home",
                    away_team_name="Unpriced External Away",
                    commence_time=ct,
                    status="scheduled",
                    win_probability_sources=None,
                    opening_home_probability=None,
                    opening_away_probability=None,
                    external_id="s13573_cand_unpriced",
                )
            )
            await s.commit()

        async with maker() as db:
            page = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.in_([ev_base, ev_base + 1]))
                    .order_by(Event.id)
                )
            ).scalars().all()
            extras, _ = await ugr_mod._fetch_external_candidates_batch(
                db, page, sport_key_fallback=None, include_same_league_external=True
            )
            got_ids = {int(e.id) for e in extras if ev_base <= int(e.id) <= ev_base + 50}
            assert got_ids == {valid_id}
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=sids,
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=9_135_7300,
            fm_max=9_135_7350,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_mid_route_error_cancels_parallel_branches_and_releases_pool(pg_maker_13573, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from fastapi import Response

    from app.routes import events as events_route

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    try:
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "0")
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        branch_entered = asyncio.Event()
        never_finish = asyncio.Event()
        saw_live_branch: dict[str, bool] = {"task": False, "pool": False}
        pool_before = engine.pool.checkedout()

        async def _blocking_futures_window(db_arg, *args, **kwargs):
            await db_arg.execute(text("SELECT 1"))
            branch_entered.set()
            await never_finish.wait()
            return [], "skipped_empty"

        async def _boom_after_format(*args, **kwargs):
            await asyncio.wait_for(branch_entered.wait(), timeout=2.0)
            saw_live_branch["task"] = any(
                t.get_name().startswith("search-") and not t.done()
                for t in asyncio.all_tasks()
            )
            saw_live_branch["pool"] = engine.pool.checkedout() > pool_before
            raise RuntimeError("boom mid-search")

        monkeypatch.setattr(events_route, "_fetch_futures_window", _blocking_futures_window)
        monkeypatch.setattr(events_route, "attach_venue_settlement", _boom_after_format)

        async with maker() as db:
            with pytest.raises(RuntimeError, match="boom mid-search"):
                await events_route.search_events(
                    request=_fake_search_request_13573("testlakers"),
                    response=Response(),
                    q="testlakers",
                    sport=None,
                    tags=None,
                    page=1,
                    per_page=25,
                    days_back=30,
                    include_upcoming=True,
                    debug_timing=True,
                    db=db,
                    current_user=None,
                )

        assert saw_live_branch["task"] is True
        assert saw_live_branch["pool"] is True
        alive_search_tasks = [
            t.get_name()
            for t in asyncio.all_tasks()
            if t.get_name().startswith("search-") and not t.done()
        ]
        assert alive_search_tasks == []
        assert engine.pool.checkedout() == pool_before
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_parallel_futures_session_sets_statement_timeout(pg_maker_13573, monkeypatch):
    from unittest.mock import AsyncMock
    from fastapi import Response

    from app.routes import events as events_route

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    try:
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "0")
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        orig_fetch = events_route._fetch_futures_window
        observed: list[tuple[int, str]] = []

        async def _spying_fetch(db_arg, *args, **kwargs):
            timeout_val = (await db_arg.execute(text("SHOW statement_timeout"))).scalar_one()
            observed.append((id(db_arg), str(timeout_val)))
            return await orig_fetch(db_arg, *args, **kwargs)

        monkeypatch.setattr(events_route, "_fetch_futures_window", _spying_fetch)

        async with maker() as db:
            req_db_id = id(db)
            await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        assert len(observed) == 1
        pf_db_id, timeout_str = observed[0]
        assert pf_db_id != req_db_id
        assert timeout_str not in ("0", "0ms", "")
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_status_change_during_search_recomputes_projection_and_prematch(pg_maker_13573, monkeypatch):
    from unittest.mock import AsyncMock
    from fastapi import Response

    from app.routes import events as events_route

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    try:
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "0")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        flipped_live_id = ev_base
        flipped_settled_id = ev_base + 8

        async def _flip_status_during_settlement(db_arg, evs, formatted_results, now_arg):
            for row in formatted_results:
                if row.get("id") == flipped_live_id:
                    row["status"] = "live"
                elif row.get("id") == flipped_settled_id:
                    row["status"] = "completed"

        monkeypatch.setattr(events_route, "attach_venue_settlement", _flip_status_during_settlement)

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "0")
        async with maker() as db:
            serial_payload = await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        async with maker() as db:
            parallel_payload = await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        assert parallel_payload["results"] == serial_payload["results"]
        by_id = {r["id"]: r for r in parallel_payload["results"]}
        assert "pregame_projection" not in by_id[flipped_live_id]
        assert "prematch_odds" not in by_id[flipped_live_id]
        assert "pregame_projection" in by_id[flipped_settled_id]
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_parallel_futures_timeout_marks_degraded(pg_maker_13573, monkeypatch):
    from unittest.mock import AsyncMock
    from fastapi import Response

    from app.routes import events as events_route

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    try:
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "1")
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        setex_calls: list[tuple] = []

        class _SpyRedis:
            def get(self, _k):
                return None

            def setex(self, k, ttl, val):
                setex_calls.append((k, ttl))

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: _SpyRedis())

        async def _timeout_inside_futures_branch(db_arg, *args, **kwargs):
            await db_arg.execute(text("SET LOCAL statement_timeout = 15"))
            await db_arg.execute(text("SELECT pg_sleep(0.25)"))
            return [], "skipped_empty"

        monkeypatch.setattr(events_route, "_fetch_futures_window", _timeout_inside_futures_branch)

        async with maker() as db:
            payload = await events_route.search_events(
                request=_fake_search_request_13573("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                db=db,
                current_user=None,
            )

        assert payload["futures"] == []
        assert "futures" in payload.get("degraded", [])
        assert len(payload["results"]) > 0
        assert setex_calls == []
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )


async def test_pg_13573_overlapped_ugr_odds_and_ugr_ext_cache_equivalence(pg_maker_13573, monkeypatch):
    """Real PG parity: overlapped page_odds_task + ugr_ext:v1 + per-sport UNION
    produces the exact same folded sources, absorbed rows, and odds as uncached baseline."""
    from sqlalchemy.orm import selectinload

    from app.utils import unified_game_read as ugr_mod

    engine, maker = pg_maker_13573
    now, sport_ids, team_ids, ev_base, fm_base = await _seed_13573(maker)
    sport_2_id = 9_135_732
    ext_ev_id = ev_base + 30
    try:
        async with maker() as s:
            s.add(Sport(id=sport_2_id, key="basketball_other", name="Basketball Other S13573", active=True))
            # Catch-all twin on settled event ev_base + 0 (same teams & start time, untagged)
            settled0 = (await s.execute(select(Event).where(Event.id == ev_base))).scalar_one()
            s.add(
                Event(
                    id=ext_ev_id,
                    sport_id=sport_2_id,
                    home_team_name="TestLakers 13573",
                    away_team_name="TestCeltics 13573",
                    commence_time=settled0.commence_time,
                    commence_time_source="kalshi",
                    status="completed",
                    home_score=110,
                    away_score=102,
                    win_probability_sources={"kalshi": 0.64},
                    external_id="s13573_ext_catchall_30",
                )
            )
            await s.commit()

        # 1. Baseline: no L1/L2 odds cache, no ext twin cache
        ugr_mod.clear_unified_odds_snapshot_cache()
        ugr_mod.clear_unified_external_twins_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "0")
        monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_ENV, "0")
        async with maker() as db:
            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 3))
                    .order_by(Event.id)
                )
            ).scalars().all()
            baseline = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        # 2. Overlapped prefetch + ugr_ext warm write
        ugr_mod.clear_unified_odds_snapshot_cache()
        ugr_mod.clear_unified_external_twins_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "1")
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV, "0")
        monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_ENV, "1")
        monkeypatch.setenv(ugr_mod.UNIFIED_EXTERNAL_TWINS_CACHE_SHARED_ENV, "0")
        async with maker() as db:
            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 3))
                    .order_by(Event.id)
                )
            ).scalars().all()
            warmed = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        # 3. Cached second read with partial overlap [ev_base, ev_base+4] hits ugr_ext for ev_base
        async with maker() as db:
            rows_partial = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.in_([ev_base, ev_base + 4]))
                    .order_by(Event.id)
                )
            ).scalars().all()
            cached = await ugr_mod.load_unified_game_reads(db, rows_partial, now=now)

        for eid in (ev_base, ev_base + 1, ev_base + 2, ev_base + 3):
            assert warmed.by_id[eid].folded_sources == baseline.by_id[eid].folded_sources
            assert warmed.by_id[eid].odds_data["aggregated"] == baseline.by_id[eid].odds_data["aggregated"]
            assert [int(r.id) for r in warmed.by_id[eid].absorbed_rows] == [
                int(r.id) for r in baseline.by_id[eid].absorbed_rows
            ]

        assert cached.by_id[ev_base].folded_sources == baseline.by_id[ev_base].folded_sources
        assert [int(r.id) for r in cached.by_id[ev_base].absorbed_rows] == [ext_ev_id]
        assert cached.by_id[ev_base].odds_data["aggregated"] == baseline.by_id[ev_base].odds_data["aggregated"]
    finally:
        await _cleanup_pg_fixture_13573(
            maker,
            sport_ids=[9_135_731, 9_135_732],
            ev_min=ev_base,
            ev_max=ev_base + 50,
            fm_min=fm_base,
            fm_max=fm_base + 50,
            team_ids=[9_135_731, 9_135_732, 9_135_733, 9_135_734],
        )
