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
        await db.execute(text("SELECT pg_sleep(0.15)"))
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


async def test_100_live_games_cold_postgres_lookup_meets_budget(pg_session):
    """Done When #1 (#14094): 100 cold live games finish cleanly inside 250ms on real Postgres."""
    import time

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

    events: list[Event] = []
    for idx in range(100):
        sk = sport_keys[idx % len(sport_keys)]
        ev = Event(
            sport_id=sport_ids[sk],
            home_team_name=f"Home Team {idx}",
            away_team_name=f"Away Team {idx}",
            commence_time=NOW - timedelta(minutes=30),
            status="live",
            win_probability_sources={"betting": 0.58},
        )
        pg_session.add(ev)
        events.append(ev)
    await pg_session.flush()
    pg_session._test_created_event_ids.extend(ev.id for ev in events)

    for ev in events:
        for b in range(10):
            pg_session.add(
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker=f"bk_{b:02d}",
                    captured_at=NOW - timedelta(hours=2),
                    home_win_probability=0.58,
                    away_win_probability=0.42,
                )
            )
            pg_session.add(
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker=f"bk_{b:02d}",
                    captured_at=NOW - timedelta(minutes=10),
                    home_win_probability=0.61,
                    away_win_probability=0.39,
                )
            )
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

    await pg_session.execute(text(f"SET LOCAL statement_timeout = '{OUTER_TIMEOUT}'"))
    t0 = time.perf_counter()
    scores = await _load_live_sports_size_scores(pg_session, feed_items)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert len(scores) == 100
    assert elapsed_ms < 250.0, f"100 live games took {elapsed_ms:.1f}ms (>250ms budget)"
    assert await _timeout_now(pg_session) == OUTER_TIMEOUT
