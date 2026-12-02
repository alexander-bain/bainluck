"""#5918 — the league rail's own query, run by a real server, folds the twin.

WHY THIS NEEDS A DATABASE
=========================

CERT-2805 blocked the #5918 soccer name-pair fold for a reason no in-memory
test could have caught: the fold works, and it never fired on the page.

`upcoming_games_query` has joined `sports` since it was written, so every
earlier reading of this rail looked correct. But a join in the FROM clause
makes the table available to the WHERE — it does not populate `Event.sport` on
the hydrated row. `loaded_sport_key` answers ``None`` for an unloaded
relationship (deliberately: a lazy load here would emit IO inside a stage
wrapped in a bare ``except``, gotcha #42, and silently disable the whole fold),
so the soccer pass skipped every row the league page served.

Only a server can tell those two states apart. A mock session hands back
whatever object the test built, and an object built by a test has its sport in
memory — which is the passing case, every time. That is exactly how a fold
measured at nine folds over 765 production rows reached no reader at all.

THE SPECIMEN
============

Celta–Málaga as production held it at 2026-09-13 15:39Z: two rows for one
fixture, named by two provider vocabularies (`RC Celta de Vigo` / `Celta Vigo`),
same sport, same minute. The strict `twin_fold_key` cannot see them as one
fixture because it squashes names; the soccer pass can, and must.

`15310518` — the row that gets absorbed — is the one carrying the price.
Electing the other row and discarding its sources would serve a card with no
number, which is why the fold unions rather than filters, and why this test
asserts the PRICE survives and not merely that one card does.

THE CONTROL IS THE SAME QUERY WITH THE OPTION STRIPPED
======================================================

Both arms execute the real `upcoming_games_query` against the real server over
the same two rows. The only difference is the loader option, so the test cannot
pass for a reason other than the one it names, and it goes red the day somebody
deletes the option — which is the whole defect, restored.
"""

from __future__ import annotations

import datetime as dt
import os

import pytest
from sqlalchemy import text

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

needs_postgres = pytest.mark.skipif(
    not DB_URL,
    reason=(
        "set SEARCH_TEST_DATABASE_URL to run the real-Postgres #5918 league "
        "rail reach gate (CI's search-recall job provides it)"
    ),
)

SOCCER = "soccer_spain_la_liga"

#: Production ids, kept so a failure names the rows a reader would have seen.
SURVIVOR_ID = 15310519
ABSORBED_ID = 15310518

#: The absorbed row's only price. The whole point of unioning rather than
#: filtering is that this reaches the served card.
ABSORBED_SOURCES = {
    "betting": {"home": 0.62, "away": 0.38},
    "betting_book_count": 7,
}


@pytest.fixture
async def pg_engine():
    """Function-scoped: `pytest.ini` leaves the fixture loop scope unset."""
    from sqlalchemy.ext.asyncio import create_async_engine

    # Importing these two names executes `app.models.models`, which is what
    # registers every table on `Base` — the sibling gate's extra bare
    # `import app.models.models` alongside this is redundant, and CodeQL files
    # it as a note (`Module is imported with 'import' and 'import from'`).
    from app.models.models import Event, Sport
    from app.services.database import Base

    # Only the tables `events` actually needs. `create_all()` over the whole
    # metadata emits DDL for a table carrying `NULLS NOT DISTINCT` (PG 15+), so
    # building everything would make this gate's ability to RUN depend on a
    # clause it does not use — and the failure would read as "the #5918 gate is
    # broken" rather than "the server is old". Same reasoning, same shape, as
    # the sibling #5621 gate in this directory.
    seen: dict = {}
    pending = [Event.__table__, Sport.__table__]
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=list(seen.values()), checkfirst=True
            )
        )
    yield engine
    await engine.dispose()


async def _seed(conn, kickoff):
    """The two Celta rows, one fixture, two vocabularies, same minute."""
    await conn.execute(
        text("DELETE FROM events WHERE id = ANY(:ids)"),
        {"ids": [SURVIVOR_ID, ABSORBED_ID]},
    )
    await conn.execute(
        text(
            "INSERT INTO sports (key, name, active) VALUES (:k, :n, true) "
            "ON CONFLICT (key) DO NOTHING"
        ),
        {"k": SOCCER, "n": "La Liga"},
    )
    sport_id = (
        await conn.execute(text("SELECT id FROM sports WHERE key = :k"), {"k": SOCCER})
    ).scalar()

    # The survivor carries an espn_id, so `twin_identity_rank` elects it — and
    # it carries NO sources, which is why the union is the half that matters.
    await conn.execute(
        text(
            "INSERT INTO events (id, sport_id, home_team_name, away_team_name, "
            "commence_time, status, espn_id) VALUES "
            "(:i, :s, 'RC Celta de Vigo', 'Malaga CF', :c, 'scheduled', '999001')"
        ),
        {"i": SURVIVOR_ID, "s": sport_id, "c": kickoff},
    )
    await conn.execute(
        text(
            "INSERT INTO events (id, sport_id, home_team_name, away_team_name, "
            "commence_time, status, win_probability_sources) VALUES "
            "(:i, :s, 'Celta Vigo', 'Malaga', :c, 'scheduled', "
            "CAST(:w AS jsonb))"
        ),
        {
            "i": ABSORBED_ID,
            "s": sport_id,
            "c": kickoff,
            "w": __import__("json").dumps(ABSORBED_SOURCES),
        },
    )
    return sport_id


async def _rail(engine, kickoff, *, strip_options: bool):
    """Run the REAL rail query and the REAL fold over what it returns."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.routes.league_futures import _folded_upcoming, upcoming_games_query

    statement = upcoming_games_query(SOCCER, kickoff - dt.timedelta(hours=1))
    if strip_options:
        # The control: the same statement as it was before the repair — the
        # join still there, the loader gone.
        statement = statement.options()
        statement._with_options = ()

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        rows = list((await session.execute(statement)).scalars().all())
        return rows, _folded_upcoming(rows)


@needs_postgres
async def test_league_route_name_pair_fold_has_loaded_sport_5918(pg_engine):
    """THE SHIP, on the page. One card, and it keeps the absorbed row's price.

    The required repair's test (CERT-2805): the real league query/build path,
    one card, and the absorbed row's only price preserved on the survivor.
    """
    kickoff = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=6)
    async with pg_engine.begin() as conn:
        await _seed(conn, kickoff)

    rows, folded = await _rail(pg_engine, kickoff, strip_options=False)

    # Non-vacuity: the rail really did serve both rows before the fold ran.
    assert {r.id for r in rows} == {SURVIVOR_ID, ABSORBED_ID}
    assert len(folded) == 1, "two rows for one fixture must serve ONE card"
    card = folded[0]
    assert card.id == SURVIVOR_ID
    assert (card.win_probability_sources or {}).get("betting") == ABSORBED_SOURCES[
        "betting"
    ], "the surviving card must keep the absorbed row's only price"


@needs_postgres
async def test_without_the_loader_the_same_query_serves_the_duplicate(pg_engine):
    """THE CONTROL — this is what a reader saw, and what CERT-2805 reproduced.

    Same server, same rows, same fold, same query. Only the loader option is
    gone, and the page is two cards again. Without this arm the test above
    could pass for any reason at all.
    """
    kickoff = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=6)
    async with pg_engine.begin() as conn:
        await _seed(conn, kickoff)

    rows, folded = await _rail(pg_engine, kickoff, strip_options=True)

    assert {r.id for r in rows} == {SURVIVOR_ID, ABSORBED_ID}
    assert len(folded) == 2, (
        "with Event.sport unloaded the soccer pass must be inert — if this "
        "folds, the fold is reading the sport some other way and the repair "
        "above is not what makes the page correct"
    )


@needs_postgres
async def test_the_loaded_relationship_is_what_the_fold_reads(pg_engine):
    """Names the mechanism, so a failure above is diagnosable in one read.

    `loaded_sport_key` is the function the fold consults; it must answer the
    league's key for a row this query returned, and None for the same row read
    without the option.
    """
    from app.utils.kalshi_occurrence_start import loaded_sport_key

    kickoff = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=6)
    async with pg_engine.begin() as conn:
        await _seed(conn, kickoff)

    loaded, _ = await _rail(pg_engine, kickoff, strip_options=False)
    bare, _ = await _rail(pg_engine, kickoff, strip_options=True)

    assert {loaded_sport_key(r) for r in loaded} == {SOCCER}
    assert {loaded_sport_key(r) for r in bare} == {None}


def _14201_dependency_closure_tables():
    """Collect the tables `build_league` and our #14201 fixture touch via FK closure."""
    from app.models.models import (
        Event,
        EventProviderAnchor,
        FuturesMarket,
        FuturesOutcome,
        OddsSnapshot,
        SettlementCapture,
        Sport,
        Team,
    )

    seen = []
    stack = [
        model.__table__
        for model in (
            Event,
            Sport,
            Team,
            OddsSnapshot,
            FuturesMarket,
            FuturesOutcome,
            EventProviderAnchor,
            SettlementCapture,
        )
    ]
    while stack:
        table = stack.pop()
        if table in seen:
            continue
        seen.append(table)
        for fk in table.foreign_keys:
            stack.append(fk.column.table)
    return seen


def _14201_clear_team_caches(league_futures) -> None:
    for fn_name in ("_build_team_lookup", "_team_lookup_cache"):
        obj = getattr(league_futures, fn_name, None)
        if obj is not None and hasattr(obj, "cache_clear"):
            obj.cache_clear()


async def _14201_run_nba_build(pg_engine, *, today_count: int, tomorrow_count: int):
    from uuid import uuid4

    from sqlalchemy import delete, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models.models import (
        Base,
        Event,
        EventProviderAnchor,
        FuturesMarket,
        FuturesOutcome,
        OddsSnapshot,
        Sport,
        Team,
    )
    from app.routes import league_futures

    created_sport_ids: list[int] = []
    created_team_ids: list[int] = []
    created_event_ids: list[int] = []
    created_odds_ids: list[int] = []
    created_anchor_ids: list[int] = []
    created_market_ids: list[int] = []
    created_outcome_ids: list[int] = []

    async with pg_engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=_14201_dependency_closure_tables()
        )

    maker = async_sessionmaker(pg_engine, expire_on_commit=False)
    try:
        async with maker() as session:
            now = dt.datetime.now(dt.timezone.utc).replace(
                minute=0, second=0, microsecond=0
            )
            preexisting = len(
                (
                    await session.execute(
                        league_futures.upcoming_games_query("basketball_nba", now)
                    )
                )
                .scalars()
                .all()
            )
            sport = (
                await session.execute(
                    select(Sport).where(Sport.key == "basketball_nba")
                )
            ).scalar_one_or_none()
            if sport is None:
                sport = Sport(
                    key="basketball_nba", name="NBA", group="Basketball", active=True
                )
                session.add(sport)
                await session.flush()
                created_sport_ids.append(sport.id)

            run_tag = uuid4().hex[:8]
            rotating_specs = [
                (
                    f"NBA Club {run_tag}-{i + 1:02d}",
                    f"N{i + 1:02d}",
                    f"nba-{run_tag}-{i + 1:02d}",
                )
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
            created_team_ids.extend(t.id for t in teams)

            schedules: list[tuple[dt.datetime, Team, Team]] = []
            for i in range(today_count):
                schedules.append(
                    (
                        now + dt.timedelta(hours=2, minutes=20 * i),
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
                schedules.append(
                    (now + dt.timedelta(hours=24, minutes=20 * i), home_team, away_team)
                )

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
                        "betting": {
                            "value": 0.56,
                            "display_name": "Consensus Odds",
                            "type": "betting",
                        },
                        "kalshi": {
                            "value": 0.55,
                            "display_name": "Kalshi",
                            "type": "market",
                        },
                    },
                )
                session.add(ev)
                events.append(ev)
            await session.flush()
            created_event_ids.extend(ev.id for ev in events)

            for ev in events:
                anchor = EventProviderAnchor(
                    event_id=ev.id,
                    source="espn",
                    source_id=f"espn-{run_tag}-{ev.id}",
                    id_kind="event",
                )
                session.add(anchor)
                await session.flush()
                created_anchor_ids.append(anchor.id)
                for bk in ("draftkings", "fanduel"):
                    snap = OddsSnapshot(
                        event_id=ev.id,
                        captured_at=now - dt.timedelta(minutes=10),
                        bookmaker=bk,
                        home_moneyline=-130,
                        away_moneyline=110,
                        home_win_probability=0.55,
                        away_win_probability=0.45,
                    )
                    session.add(snap)
                    await session.flush()
                    created_odds_ids.append(snap.id)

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
                resolution_date=now + dt.timedelta(days=180),
            )
            session.add(champ)
            await session.flush()
            created_market_ids.append(champ.id)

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
            created_outcome_ids.append(outcome.id)
            await session.commit()

            _14201_clear_team_caches(league_futures)
            payload = await league_futures.build_league("basketball_nba", session)
            return payload, set(created_event_ids), preexisting
    finally:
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


@needs_postgres
async def test_build_league_ten_today_plus_nine_tomorrow_keeps_tomorrow_only_celtics_14201(
    pg_engine,
):
    """#14201 (Call 78 Change 2): a 10-today + 9-tomorrow slate keeps tomorrow-only Celtics."""
    payload, seeded_ids, preexisting = await _14201_run_nba_build(
        pg_engine, today_count=10, tomorrow_count=9
    )
    upcoming = payload["upcoming_games"]
    if preexisting == 0:
        assert len(upcoming) == 19
        assert payload["upcoming_games_has_more"] is False
    if preexisting + 19 <= 24:
        assert seeded_ids <= {g["id"] for g in upcoming}
        celtics_games = [
            g
            for g in upcoming
            if g.get("id") in seeded_ids
            and "Boston Celtics" in (g.get("home_team"), g.get("away_team"))
        ]
        assert len(celtics_games) == 1
        assert celtics_games[0]["home_team"] == "Miami Heat"
        assert celtics_games[0]["away_team"] == "Boston Celtics"
        assert celtics_games[0]["home_win_probability"] is not None


@needs_postgres
async def test_build_league_caps_upcoming_rail_at_24_with_has_more_14201(pg_engine):
    """#14201 (Call 78 Change 2): slates >24 cap at 24 and mark upcoming_games_has_more."""
    payload, _, _ = await _14201_run_nba_build(
        pg_engine, today_count=14, tomorrow_count=12
    )
    assert len(payload["upcoming_games"]) == 24
    assert payload["upcoming_games_has_more"] is True
