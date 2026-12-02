"""#14201 (Call 78 Change 2) — real-PostgreSQL proof that `build_league` keeps a
tomorrow-only team on the league Upcoming rail across busy two-day slates.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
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
)
from app.routes import league_futures

TEST_DATABASE_URL = os.environ.get("SEARCH_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="requires SEARCH_TEST_DATABASE_URL pointing at PostgreSQL",
)

_ROOT_MODELS = (
    Event,
    Sport,
    Team,
    OddsSnapshot,
    FuturesMarket,
    FuturesOutcome,
    EventProviderAnchor,
    SettlementCapture,
)


def _dependency_closure_tables():
    """Collect the tables `build_league` and our fixture touch via FK closure."""
    seen: list = []
    stack = [model.__table__ for model in _ROOT_MODELS]
    while stack:
        table = stack.pop()
        if table in seen:
            continue
        seen.append(table)
        for fk in table.foreign_keys:
            stack.append(fk.column.table)
    return seen


_TABLES = _dependency_closure_tables()


def _normalized_asyncpg_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    if parsed.scheme == "postgresql":
        return raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if parsed.scheme == "postgres":
        return raw_url.replace("postgres://", "postgresql+asyncpg://", 1)
    return raw_url


def _clear_team_caches() -> None:
    for fn_name in ("_build_team_lookup", "_team_lookup_cache"):
        obj = getattr(league_futures, fn_name, None)
        if obj is not None and hasattr(obj, "cache_clear"):
            obj.cache_clear()


@pytest_asyncio.fixture
async def pg_session():
    engine = create_async_engine(_normalized_asyncpg_url(TEST_DATABASE_URL))
    created_sport_ids: list[int] = []
    created_team_ids: list[int] = []
    created_event_ids: list[int] = []
    created_odds_ids: list[int] = []
    created_anchor_ids: list[int] = []
    created_market_ids: list[int] = []
    created_outcome_ids: list[int] = []
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=_TABLES)

        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            yield session, {
                "sports": created_sport_ids,
                "teams": created_team_ids,
                "events": created_event_ids,
                "odds": created_odds_ids,
                "anchors": created_anchor_ids,
                "markets": created_market_ids,
                "outcomes": created_outcome_ids,
            }
        async with maker() as cleanup:
            if created_odds_ids:
                await cleanup.execute(
                    delete(OddsSnapshot).where(OddsSnapshot.id.in_(created_odds_ids))
                )
            if created_anchor_ids:
                await cleanup.execute(
                    delete(EventProviderAnchor).where(
                        EventProviderAnchor.id.in_(created_anchor_ids)
                    )
                )
            if created_outcome_ids:
                await cleanup.execute(
                    delete(FuturesOutcome).where(
                        FuturesOutcome.id.in_(created_outcome_ids)
                    )
                )
            if created_market_ids:
                await cleanup.execute(
                    delete(FuturesMarket).where(FuturesMarket.id.in_(created_market_ids))
                )
            if created_event_ids:
                await cleanup.execute(
                    delete(Event).where(Event.id.in_(created_event_ids))
                )
            if created_team_ids:
                await cleanup.execute(
                    delete(Team).where(Team.id.in_(created_team_ids))
                )
            if created_sport_ids:
                await cleanup.execute(
                    delete(Sport).where(Sport.id.in_(created_sport_ids))
                )
            await cleanup.commit()
    finally:
        await engine.dispose()


async def _ensure_nba_sport(session, tracker: dict[str, list[int]]) -> Sport:
    existing = (
        await session.execute(select(Sport).where(Sport.key == "basketball_nba"))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    sport = Sport(key="basketball_nba", name="NBA", group="Basketball", active=True)
    session.add(sport)
    await session.flush()
    tracker["sports"].append(sport.id)
    return sport


async def _seed_nba_slate(
    session,
    tracker: dict[str, list[int]],
    *,
    today_count: int,
    tomorrow_count: int,
) -> None:
    run_tag = uuid4().hex[:8]
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    sport = await _ensure_nba_sport(session, tracker)

    rotating_specs = [
        (f"NBA Club {run_tag}-{i + 1:02d}", f"N{i + 1:02d}", f"nba-{run_tag}-{i + 1:02d}")
        for i in range(28)
    ]
    all_specs = rotating_specs + [
        ("Boston Celtics", "BOS", "boston-celtics"),
        ("Miami Heat", "MIA", "miami-heat"),
    ]
    teams: list[Team] = []
    for idx, (name, abbr, slug) in enumerate(all_specs):
        team = Team(
            sport_id=sport.id,
            external_id=f"nba:{run_tag}:team:{idx}",
            name=name,
            slug=slug,
            abbreviation=abbr,
            primary_color="#112233",
            secondary_color="#DDEEFF",
        )
        session.add(team)
        teams.append(team)
    await session.flush()
    tracker["teams"].extend(t.id for t in teams)

    schedules: list[tuple[datetime, Team, Team]] = []
    for i in range(today_count):
        schedules.append(
            (
                now + timedelta(hours=2, minutes=20 * i),
                teams[(2 * i) % 28],
                teams[(2 * i + 1) % 28],
            )
        )
    for i in range(tomorrow_count):
        if i == tomorrow_count - 1:
            home_team, away_team = teams[-1], teams[-2]  # Heat host Celtics
        else:
            home_team = teams[(2 * i + 3) % 28]
            away_team = teams[(2 * i + 4) % 28]
        schedules.append((now + timedelta(hours=24, minutes=20 * i), home_team, away_team))

    events: list[Event] = []
    for idx, (commence, home_team, away_team) in enumerate(schedules):
        ev = Event(
            sport_id=sport.id,
            external_id=f"nba:{run_tag}:ev:{idx}",
            home_team_id=home_team.id,
            away_team_id=away_team.id,
            home_team_name=home_team.name,
            away_team_name=away_team.name,
            commence_time=commence,
            status="scheduled",
            opening_home_probability=0.54,
            opening_away_probability=0.46,
            win_probability_sources={
                "betting": {"value": 0.56, "display_name": "Consensus Odds", "type": "betting"},
                "kalshi": {"value": 0.55, "display_name": "Kalshi", "type": "market"},
            },
        )
        session.add(ev)
        events.append(ev)
    await session.flush()
    tracker["events"].extend(ev.id for ev in events)

    for ev in events:
        anchor = EventProviderAnchor(
            event_id=ev.id,
            source="espn",
            source_id=f"espn-{run_tag}-{ev.id}",
            id_kind="event",
        )
        session.add(anchor)
        await session.flush()
        tracker["anchors"].append(anchor.id)
        for bk in ("draftkings", "fanduel"):
            snap = OddsSnapshot(
                event_id=ev.id,
                captured_at=now - timedelta(minutes=10),
                bookmaker=bk,
                home_moneyline=-130,
                away_moneyline=110,
                home_win_probability=0.55,
                away_win_probability=0.45,
            )
            session.add(snap)
            await session.flush()
            tracker["odds"].append(snap.id)

    champ = FuturesMarket(
        source="polymarket",
        external_id=f"pm:{run_tag}:nba:champ",
        sport_id=sport.id,
        event_id=None,
        name=f"NBA Champion {run_tag}",
        category="sports",
        llm_sport_category="basketball",
        market_tier=1,
        market_type="championship",
        canonical_market_key=f"basketball_nba:champ:{run_tag}",
        status="open",
        resolution_date=now + timedelta(days=180),
    )
    session.add(champ)
    await session.flush()
    tracker["markets"].append(champ.id)

    outcome = FuturesOutcome(
        market_id=champ.id,
        external_id=f"pm:{run_tag}:nba:champ:bos",
        name="Boston Celtics",
        team_id=teams[-2].id,
        current_probability=0.22,
        opening_probability=0.20,
        rank=1,
    )
    session.add(outcome)
    await session.flush()
    tracker["outcomes"].append(outcome.id)
    await session.commit()


@pytest.mark.asyncio
async def test_build_league_ten_today_plus_nine_tomorrow_keeps_tomorrow_only_celtics(
    pg_session,
):
    session, tracker = pg_session
    await _seed_nba_slate(session, tracker, today_count=10, tomorrow_count=9)
    _clear_team_caches()

    payload = await league_futures.build_league("basketball_nba", session)
    upcoming = payload["upcoming_games"]

    assert len(upcoming) == 19
    assert payload["upcoming_games_has_more"] is False
    celtics_games = [
        g
        for g in upcoming
        if "Boston Celtics" in (g.get("home_team"), g.get("away_team"))
    ]
    assert len(celtics_games) == 1
    assert celtics_games[0]["home_team"] == "Miami Heat"
    assert celtics_games[0]["away_team"] == "Boston Celtics"
    assert celtics_games[0]["home_win_probability"] is not None


@pytest.mark.asyncio
async def test_build_league_caps_upcoming_rail_at_24_with_has_more(pg_session):
    session, tracker = pg_session
    await _seed_nba_slate(session, tracker, today_count=14, tomorrow_count=12)
    _clear_team_caches()

    payload = await league_futures.build_league("basketball_nba", session)
    assert len(payload["upcoming_games"]) == 24
    assert payload["upcoming_games_has_more"] is True
