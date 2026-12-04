"""Real-PostgreSQL transaction-isolation & timeout gate for #11937 Sports live size lookup.

Guarantees against REAL PostgreSQL + asyncpg:
1. Healthy lookup computes stored size scores, preserves outer ``statement_timeout``,
   and lets ``_attach_feed_venue_settlement`` return ``read``.
2. Query statement timeout inside ``_load_live_sports_size_scores`` returns ``{}``,
   logs a warning with ``elapsed_ms=``, unwinds the bounded timeout cleanly via
   savepoint rollback, and leaves the session usable so ``_attach_feed_venue_settlement``
   returns ``read`` (never ``failed_open``).
3. Arbitrary SQL error inside ``_load_live_sports_size_scores`` rolls back only its
   savepoint, logs a warning, never aborts the outer PostgreSQL transaction, and
   lets ``_attach_feed_venue_settlement`` return ``read``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
import re

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    Event,
    EventProviderAnchor,
    FuturesMarket,
    FuturesOutcome,
    OddsSnapshot,
    SettlementCapture,
    Sport,
    Team,
    Venue,
)
from app.routes.feed import (
    LIVE_SPORTS_SIZE_LOOKUP_TIMEOUT_MS,
    VENUE_ATTACH_READ,
    _attach_feed_venue_settlement,
    _load_live_sports_size_scores,
)
from app.utils import size_score

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run the real-Postgres #11937 isolation gate",
)

OUTER_TIMEOUT = "31s"
NOW = datetime(2027, 4, 10, 19, 0, 0, tzinfo=timezone.utc)
UNIQUE_SPORT_KEY = "basketball_nba"

_TABLES = [
    Sport.__table__,
    Team.__table__,
    Venue.__table__,
    Event.__table__,
    OddsSnapshot.__table__,
    FuturesMarket.__table__,
    FuturesOutcome.__table__,
    EventProviderAnchor.__table__,
    SettlementCapture.__table__,
]


@pytest.fixture
async def pg_session():
    """Yield a real AsyncSession without ever dropping shared CI tables."""
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=_TABLES, checkfirst=True))
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_odds_snap_evt_bk_time "
                "ON odds_snapshots (event_id, bookmaker, captured_at)"
            )
        )

    maker = async_sessionmaker(engine, expire_on_commit=False)
    created_event_ids: list[int] = []
    created_sport_id: int | None = None
    async with maker() as session:
        session._test_created_event_ids = created_event_ids  # type: ignore[attr-defined]
        session._test_created_sport_holder = [None]  # type: ignore[attr-defined]
        session._test_created_sport_ids = []  # type: ignore[attr-defined]
        try:
            yield session
        finally:
            await session.rollback()
            if created_event_ids:
                await session.execute(
                    delete(OddsSnapshot).where(OddsSnapshot.event_id.in_(created_event_ids))
                )
                await session.execute(delete(Event).where(Event.id.in_(created_event_ids)))
            created_sport_id = session._test_created_sport_holder[0]  # type: ignore[attr-defined]
            sport_cleanup_ids = list(session._test_created_sport_ids)  # type: ignore[attr-defined]
            if created_sport_id is not None:
                sport_cleanup_ids.append(created_sport_id)
            if sport_cleanup_ids:
                await session.execute(delete(Sport).where(Sport.id.in_(sport_cleanup_ids)))
            await session.commit()

    await engine.dispose()


async def _seed_live_and_askable_events(session) -> tuple[Event, Event, list[dict]]:
    sport_row = (
        await session.execute(select(Sport).where(Sport.key == UNIQUE_SPORT_KEY))
    ).scalars().first()
    if sport_row is None:
        sport_row = Sport(key=UNIQUE_SPORT_KEY, name="NBA")
        session.add(sport_row)
        await session.flush()
        session._test_created_sport_holder[0] = sport_row.id

    live_ev = Event(
        sport_id=sport_row.id,
        home_team_name="Boston Celtics",
        away_team_name="New York Knicks",
        commence_time=NOW - timedelta(minutes=30),
        status="live",
        win_probability_sources={"betting": 0.62},
    )
    askable_ev = Event(
        sport_id=sport_row.id,
        home_team_name="Miami Heat",
        away_team_name="Chicago Bulls",
        commence_time=NOW - timedelta(hours=5),
        status="scheduled",
        win_probability_sources={"betting": 0.55},
    )
    session.add_all([live_ev, askable_ev])
    await session.flush()
    session._test_created_event_ids.extend([live_ev.id, askable_ev.id])

    for idx in range(21):
        session.add(
            OddsSnapshot(
                event_id=live_ev.id,
                bookmaker=f"bk_{idx:02d}",
                captured_at=NOW - timedelta(hours=2),
                home_win_probability=0.60,
                away_win_probability=0.40,
            )
        )
    await session.commit()

    feed_items = [
        {
            "type": "event",
            "data": {
                "id": live_ev.id,
                "sport": "basketball_nba",
                "status": "live",
                "commence_time": live_ev.commence_time.isoformat(),
                "home_team": live_ev.home_team_name,
                "away_team": live_ev.away_team_name,
            },
        },
        {
            "type": "event",
            "data": {
                "id": askable_ev.id,
                "sport": "basketball_nba",
                "status": "scheduled",
                "commence_time": askable_ev.commence_time.isoformat(),
                "home_team": askable_ev.home_team_name,
                "away_team": askable_ev.away_team_name,
                "home_score": None,
                "away_score": None,
            },
        },
    ]
    return live_ev, askable_ev, feed_items


async def _timeout_now(session) -> str:
    return str(
        (await session.execute(text("SELECT current_setting('statement_timeout')"))).scalar_one()
    )


async def test_healthy_lookup_scores_event_restores_timeout_and_keeps_settlement_read(pg_session):
    live_ev, _askable_ev, feed_items = await _seed_live_and_askable_events(pg_session)
    await pg_session.execute(text(f"SET LOCAL statement_timeout = '{OUTER_TIMEOUT}'"))

    scores = await _load_live_sports_size_scores(pg_session, feed_items, timeout_ms=500)
    assert live_ev.id in scores
    assert size_score.size_band_from_score(scores[live_ev.id]) == 5
    assert await _timeout_now(pg_session) == OUTER_TIMEOUT

    branch = await _attach_feed_venue_settlement(pg_session, feed_items, NOW)
    assert branch == VENUE_ATTACH_READ


async def test_timeout_inside_size_lookup_does_not_abort_pg_txn_or_break_settlement(
    pg_session, monkeypatch, caplog
):
    _live_ev, _askable_ev, feed_items = await _seed_live_and_askable_events(pg_session)
    await pg_session.execute(text(f"SET LOCAL statement_timeout = '{OUTER_TIMEOUT}'"))

    async def _slow_compute(db, _events, **_kwargs):
        await db.execute(text("SELECT pg_sleep(0.35)"))
        return {}

    monkeypatch.setattr(size_score, "compute_game_size_scores", _slow_compute)
    caplog.set_level(logging.WARNING)

    scores = await _load_live_sports_size_scores(pg_session, feed_items, timeout_ms=20)
    assert scores == {}
    assert any(
        "sports_live_size_lookup" in r.message and "path=fallback" in r.message and "elapsed_ms=" in r.message
        for r in caplog.records
    )

    assert await _timeout_now(pg_session) == OUTER_TIMEOUT
    branch = await _attach_feed_venue_settlement(pg_session, feed_items, NOW)
    assert branch == VENUE_ATTACH_READ


async def test_sql_error_inside_size_lookup_does_not_abort_pg_txn_or_break_settlement(
    pg_session, monkeypatch, caplog
):
    _live_ev, _askable_ev, feed_items = await _seed_live_and_askable_events(pg_session)
    await pg_session.execute(text(f"SET LOCAL statement_timeout = '{OUTER_TIMEOUT}'"))

    async def _bad_sql_compute(db, _events, **_kwargs):
        await db.execute(text("SELECT 1 / 0"))
        return {}

    monkeypatch.setattr(size_score, "compute_game_size_scores", _bad_sql_compute)
    caplog.set_level(logging.WARNING)

    scores = await _load_live_sports_size_scores(pg_session, feed_items, timeout_ms=500)
    assert scores == {}
    assert any(
        "sports_live_size_lookup" in r.message and "path=fallback" in r.message and "elapsed_ms=" in r.message
        for r in caplog.records
    )

    assert await _timeout_now(pg_session) == OUTER_TIMEOUT
    branch = await _attach_feed_venue_settlement(pg_session, feed_items, NOW)
    assert branch == VENUE_ATTACH_READ


async def test_pg_pregame_count_excludes_post_start_books_and_includes_exact_start(pg_session):
    """#14094 Point 3: PG statement counts exact-start books and rejects post-start-only books."""
    sport_row = (
        await pg_session.execute(select(Sport).where(Sport.key == UNIQUE_SPORT_KEY))
    ).scalars().first()
    if sport_row is None:
        sport_row = Sport(key=UNIQUE_SPORT_KEY, name="NBA")
        pg_session.add(sport_row)
        await pg_session.flush()
        pg_session._test_created_sport_holder[0] = sport_row.id

    kickoff = NOW - timedelta(minutes=30)
    ev = Event(
        sport_id=sport_row.id,
        home_team_name="Boston Celtics",
        away_team_name="New York Knicks",
        commence_time=kickoff,
        status="live",
        win_probability_sources={"betting": 0.62},
    )
    pg_session.add(ev)
    await pg_session.flush()
    pg_session._test_created_event_ids.append(ev.id)

    pg_session.add_all(
        [
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="pre_0",
                captured_at=kickoff - timedelta(hours=1),
                home_win_probability=0.60,
                away_win_probability=0.40,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="pre_0",
                captured_at=kickoff + timedelta(minutes=10),
                home_win_probability=0.65,
                away_win_probability=0.35,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="pre_1",
                captured_at=kickoff - timedelta(minutes=5),
                home_win_probability=0.61,
                away_win_probability=0.39,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="exact_at_start",
                captured_at=kickoff,
                home_win_probability=0.62,
                away_win_probability=0.38,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="post_only_0",
                captured_at=kickoff + timedelta(seconds=1),
                home_win_probability=0.70,
                away_win_probability=0.30,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="post_only_1",
                captured_at=kickoff + timedelta(minutes=12),
                home_win_probability=0.72,
                away_win_probability=0.28,
            ),
        ]
    )
    await pg_session.commit()

    counts = await size_score.load_pregame_bookmaker_counts(pg_session, [ev.id])
    assert counts == {ev.id: 3}


async def test_pg_pregame_count_skips_interleaved_post_start_book_in_single_pass(pg_session):
    """#14259: Post-start-only bookmakers between pregame ones are skipped in one index pass."""
    from sqlalchemy import event as sa_event

    sport_row = (
        await pg_session.execute(select(Sport).where(Sport.key == UNIQUE_SPORT_KEY))
    ).scalars().first()
    if sport_row is None:
        sport_row = Sport(key=UNIQUE_SPORT_KEY, name="NBA")
        pg_session.add(sport_row)
        await pg_session.flush()
        pg_session._test_created_sport_ids.append(sport_row.id)

    kickoff = NOW - timedelta(minutes=25)
    ev = Event(
        sport_id=sport_row.id,
        home_team_name="Home Team Gap",
        away_team_name="Away Team Gap",
        commence_time=kickoff,
        status="live",
        win_probability_sources={"betting": 0.55},
    )
    pg_session.add(ev)
    await pg_session.flush()
    pg_session._test_created_event_ids.append(ev.id)

    pg_session.add_all(
        [
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="bk_a",
                captured_at=kickoff - timedelta(minutes=15),
                home_win_probability=0.55,
                away_win_probability=0.45,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="bk_b",
                captured_at=kickoff + timedelta(minutes=3),
                home_win_probability=0.60,
                away_win_probability=0.40,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="bk_c",
                captured_at=kickoff - timedelta(minutes=5),
                home_win_probability=0.56,
                away_win_probability=0.44,
            ),
        ]
    )
    await pg_session.commit()

    captured_sql: list[tuple[str, object]] = []

    def _capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if "WITH RECURSIVE" in statement and "odds_snapshots" in statement:
            captured_sql.append((statement, parameters))

    sync_engine = pg_session.get_bind()
    sa_event.listen(sync_engine, "before_cursor_execute", _capture)
    try:
        counts = await size_score.load_pregame_bookmaker_counts(
            pg_session,
            [ev.id],
            commence_by_id={ev.id: kickoff},
        )
    finally:
        sa_event.remove(sync_engine, "before_cursor_execute", _capture)

    assert counts == {ev.id: 2}
    assert len(captured_sql) == 1
    query_sql, params = captured_sql[0]
    assert "JOIN LATERAL" in query_sql
    assert "ORDER BY o.captured_at LIMIT 1" not in query_sql

    conn = await pg_session.connection()
    plan_rows = (await conn.exec_driver_sql(f"EXPLAIN {query_sql}", params)).scalars().all()
    plan_text = "\n".join(plan_rows)
    assert "SubPlan" not in plan_text


async def test_100_live_games_cold_postgres_lookup_meets_budget(pg_session):
    """Done When #1 (#14094, #14259): 100 live games x 2,500 rows use bounded loose-index-scan buffers."""
    from sqlalchemy import DateTime, Integer, bindparam
    from sqlalchemy.dialects.postgresql import ARRAY

    sport_keys = [
        "basketball_nba",
        "icehockey_nhl",
        "basketball_ncaab",
        "basketball_wncaab",
        "soccer_epl",
    ]
    sport_ids: dict[str, int] = {}
    for sk in sport_keys:
        row = (
            await pg_session.execute(select(Sport).where(Sport.key == sk))
        ).scalars().first()
        if row is None:
            row = Sport(key=sk, name=sk)
            pg_session.add(row)
            await pg_session.flush()
            pg_session._test_created_sport_ids.append(row.id)
        sport_ids[sk] = row.id

    kickoff = NOW - timedelta(minutes=30)
    events: list[Event] = []
    for idx in range(100):
        sk = sport_keys[idx % len(sport_keys)]
        ev = Event(
            sport_id=sport_ids[sk],
            home_team_name=f"Home Team {idx}",
            away_team_name=f"Away Team {idx}",
            commence_time=kickoff,
            status="live",
            win_probability_sources={"betting": 0.58},
        )
        pg_session.add(ev)
        events.append(ev)
    await pg_session.flush()
    eids = [ev.id for ev in events]
    pg_session._test_created_event_ids.extend(eids)

    # Seed 2,500 unvacuumed rows per game (250,000 rows, 12 pregame + 3 post-start-only books).
    await pg_session.execute(
        text(
            """
            INSERT INTO odds_snapshots (
                event_id,
                bookmaker,
                captured_at,
                home_win_probability,
                away_win_probability,
                reading_count
            )
            SELECT
                e.eid,
                'bk_' || to_char((r % 15), 'FM00'),
                CASE
                    WHEN (r % 15) < 12 THEN :pre_base + make_interval(secs => r)
                    ELSE :post_base + make_interval(secs => r)
                END,
                0.58,
                0.42,
                1
            FROM unnest(:eids) AS e(eid)
            CROSS JOIN generate_series(0, 2499) AS r
            """
        ).bindparams(
            bindparam("eids", type_=ARRAY(Integer)),
            bindparam("pre_base", type_=DateTime(timezone=True)),
            bindparam("post_base", type_=DateTime(timezone=True)),
        ),
        {
            "eids": eids,
            "pre_base": kickoff - timedelta(hours=2),
            "post_base": kickoff + timedelta(minutes=5),
        },
    )
    await pg_session.commit()
    await pg_session.execute(text("ANALYZE odds_snapshots"))
    await pg_session.commit()

    feed_items = [
        {
            "type": "event",
            "data": {
                "id": ev.id,
                "sport": sport_keys[idx % len(sport_keys)],
                "status": "live",
                "commence_time": ev.commence_time.isoformat(),
                "home_team": ev.home_team_name,
                "away_team": ev.away_team_name,
            },
        }
        for idx, ev in enumerate(events)
    ]

    assert LIVE_SPORTS_SIZE_LOOKUP_TIMEOUT_MS == 250
    await pg_session.execute(text(f"SET LOCAL statement_timeout = '{OUTER_TIMEOUT}'"))
    scores = await _load_live_sports_size_scores(pg_session, feed_items, timeout_ms=2_000)

    assert len(scores) == 100
    assert await _timeout_now(pg_session) == OUTER_TIMEOUT

    # Verify exact count (12 pregame, 3 post-start excluded) matches and uses bounded loose-index-scan buffers.
    from sqlalchemy import event as sa_event

    captured_sql: list[tuple[str, object]] = []

    def _capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if "WITH RECURSIVE" in statement and "odds_snapshots" in statement:
            captured_sql.append((statement, parameters))

    sync_engine = pg_session.get_bind()
    sa_event.listen(sync_engine, "before_cursor_execute", _capture)
    try:
        pregame_counts = await size_score.load_pregame_bookmaker_counts(pg_session, eids)
    finally:
        sa_event.remove(sync_engine, "before_cursor_execute", _capture)

    assert all(pregame_counts[eid] == 12 for eid in eids)
    assert len(captured_sql) == 1
    query_sql, params = captured_sql[0]
    conn = await pg_session.connection()
    plan_rows = (
        await conn.exec_driver_sql(f"EXPLAIN (ANALYZE, BUFFERS) {query_sql}", params)
    ).scalars().all()
    plan_text = "\n".join(plan_rows)
    assert "ix_odds_snap_evt_bk_time" in plan_text
    assert "SubPlan" not in plan_text
    assert "Seq Scan" not in plan_text
    buffers_line = next((row for row in plan_rows if "Buffers:" in row), None)
    assert buffers_line is not None, f"Missing Buffers line in plan:\n{plan_text}"
    hit_match = re.search(r"hit=(\d+)", buffers_line)
    read_match = re.search(r"read=(\d+)", buffers_line)
    shared_buffers = (int(hit_match.group(1)) if hit_match else 0) + (
        int(read_match.group(1)) if read_match else 0
    )
    assert 0 < shared_buffers < 50_000, (
        f"Expected bounded loose-index-scan shared buffers <50000, got {shared_buffers}:\n{plan_text}"
    )
