"""Moving now, against real Postgres (#9878).

The unit file hands the detector its readings. This one lets Postgres answer the
two reads the route makes, because they ride on SQL a fake cannot see: the
bounded market pool, ``ANY(CAST(:ids AS integer[]))`` under asyncpg, and the
lateral read that finds a level which has held for longer than the window.
Every planted glitch here would outrank the real moves on raw points.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
    Team,
)
from app.routes import market_moves

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL, reason="requires disposable SEARCH_TEST_DATABASE_URL"
    ),
]

NOW = datetime(2026, 7, 1, 18, 0, tzinfo=UTC)
FLAT_SINCE = 4000.0  # minutes: older than the 26 hours the route reads


def at(minutes_ago: float) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


@pytest.fixture
async def pg():
    schema = "ripples9878_" + uuid4().hex
    admin = create_async_engine(DB_URL)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(
        DB_URL, connect_args={"server_settings": {"search_path": schema}}
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    tables = [
        Base.metadata.tables[name]
        for name in (
            "sports",
            "teams",
            "venues",
            "events",
            "futures_markets",
            "futures_outcomes",
            "futures_odds_snapshots",
        )
    ]
    statements: list[str] = []

    def _record(_conn, _cursor, statement, *_rest) -> None:
        statements.append(statement)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=tables)
        sa_event.listen(engine.sync_engine, "before_cursor_execute", _record)
        yield SimpleNamespace(maker=maker, statements=statements)
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


class World:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.count = 0

    async def market(
        self,
        name: str,
        readings: list[tuple[float, ...]],
        *,
        outcome: str = "Yes",
        source: str = "kalshi",
        bookmaker: str | None = None,
        current: float | None = None,
        volume_24h: int | None = 50_000,
        max_movement: float | None = 0.30,
        created_days: float = 60,
        last_updated: datetime | None = None,
        rivals: tuple[str, ...] = (),
        **market_fields: Any,
    ) -> int:
        """One market with one priced outcome and its readings.

        ``readings`` are (minutes ago, probability[, bid, ask]).
        """
        self.count += 1
        market = FuturesMarket(
            source=source,
            external_id=f"M{self.count}",
            name=name,
            category="futures",
            status="open",
            mutually_exclusive=outcome != "Yes",
            volume_24h=volume_24h,
            max_movement_24h=max_movement,
            created_at=NOW - timedelta(days=created_days),
            **market_fields,
        )
        self.session.add(market)
        await self.session.flush()
        newest = min(readings, key=lambda reading: reading[0])
        row = FuturesOutcome(
            market_id=market.id,
            external_id=f"O{self.count}",
            name=outcome,
            current_probability=newest[1] if current is None else current,
            probability_change_24h=0.2,
            last_updated=last_updated or at(newest[0]),
        )
        self.session.add(row)
        await self.session.flush()
        for index, rival in enumerate(rivals):
            # A field's other names: priced, unmoved, and with no readings.
            self.session.add(
                FuturesOutcome(
                    market_id=market.id,
                    external_id=f"O{self.count}-rival{index}",
                    name=rival,
                    current_probability=0.10,
                    probability_change_24h=0.0,
                    last_updated=at(5),
                )
            )
        for reading in readings:
            bid, ask = (reading[2], reading[3]) if len(reading) == 4 else (None, None)
            self.session.add(
                FuturesOddsSnapshot(
                    outcome_id=row.id,
                    bookmaker=bookmaker or source,
                    probability=reading[1],
                    yes_bid=bid,
                    yes_ask=ask,
                    captured_at=at(reading[0]),
                )
            )
        await self.session.flush()
        return row.id

    async def pulse(self, source: str) -> None:
        """A quiet market the source wrote a reading for five minutes ago."""
        await self.market(
            f"{source} is being read",
            [(FLAT_SINCE, 0.50), (5, 0.51)],
            source=source,
            max_movement=0.01,
        )


async def _build(pg) -> dict[str, Any]:
    async with pg.maker() as session:
        pg.statements.clear()
        return await market_moves.build_breaking_ripples(session, now=NOW)


def _leads(payload: dict[str, Any]) -> list[str]:
    return [storyline["lead"]["title"] for storyline in payload["storylines"]]


async def test_real_moves_become_storylines_and_planted_glitches_do_not(pg) -> None:
    async with pg.maker() as session:
        world = World(session)
        sport = Sport(key="basketball_nba", name="NBA")
        session.add(sport)
        await session.flush()
        team = Team(sport_id=sport.id, name="Oklahoma City Thunder")
        session.add(team)
        game = Event(
            sport_id=sport.id,
            home_team_name="Thunder",
            away_team_name="Celtics",
            commence_time=NOW + timedelta(hours=3),
            status="scheduled",
        )
        session.add(game)
        await session.flush()
        await world.pulse("kalshi")
        await world.pulse("polymarket")

        thunder = {
            "outcome": "Thunder",
            "llm_league": "NBA",
            "rivals": ("Celtics", "Nuggets"),
        }
        for name, before, now in (
            ("NBA Champion", 0.30, 0.52),
            ("Western Conference Winner", 0.45, 0.60),
            ("NBA Best Record", 0.40, 0.49),
        ):
            outcome_id = await world.market(
                name, [(FLAT_SINCE, before), (180, now)], **thunder
            )
            row = await session.get(FuturesOutcome, outcome_id)
            row.team_id = team.id
        await world.market(
            "Will the bill pass this year?",
            [(FLAT_SINCE, 0.40), (30, 0.60)],
            source="polymarket",
        )
        # Up eighteen this morning, eleven of it given back in the last hour.
        # The 40 it started from is older than the hours the route reads, so
        # it reaches the card only through the lateral read.
        await world.market(
            "Will the bridge reopen by spring?",
            [(FLAT_SINCE, 0.40), (300, 0.58), (30, 0.47)],
        )

        moved = [(FLAT_SINCE, 0.30), (180, 0.60)]
        await world.market("One unconfirmed tick", [(FLAT_SINCE, 0.30), (2, 0.70)])
        await world.market(
            "A tick that came back", [(FLAT_SINCE, 0.30), (40, 0.70), (38, 0.30)]
        )
        await world.market("Near-certain drift", [(FLAT_SINCE, 0.93), (180, 0.99)])
        await world.market("Nobody trades it", moved, volume_24h=None)
        await world.market("Zero volume", moved, volume_24h=0)
        await world.market("A wide book", [(FLAT_SINCE, 0.30), (180, 0.60, 0.20, 0.95)])
        await world.market("The page shows another number", moved, current=0.45)
        await world.market("A prop on a game", moved, event_id=game.id)
        await world.market(
            "A sportsbook market", moved, source="odds_api", bookmaker="draftkings"
        )
        # A sportsbook's rows are raw, vig-inclusive numbers, not chances. Even
        # under the source's own name they are not read.
        await world.market("A sportsbook's own row", moved, source="odds_api")
        await world.pulse("odds_api")
        await world.market("Never measured", moved, max_movement=None)
        await world.market("Opened yesterday", moved, created_days=1)
        await world.market("Lakers vs. Celtics", moved)
        await world.market("Shipping targeted in Hormuz on June 27, 2026?", moved)
        await world.market(
            'KOSPI higher than at President Lee\'s "buy" call on...?',
            moved,
            outcome="August 31, 2026",
        )
        await world.market(
            "Past resolution timestamp",
            moved,
            resolution_date=NOW - timedelta(hours=1),
        )
        await session.commit()

    payload = await _build(pg)

    assert len(pg.statements) == 2
    assert _leads(payload) == [
        "NBA Champion",
        "Will the bill pass this year?",
        "Will the bridge reopen by spring?",
    ]
    story, bill, bridge = payload["storylines"]
    assert story["link"] == "team"
    assert story["label"] == "Thunder"
    assert story["tag"] == "Surging"
    assert story["lead"] | {"market_id": 0, "outcome_id": 0} == {
        "market_id": 0,
        "outcome_id": 0,
        "title": "NBA Champion",
        "outcome": "Thunder",
        "before_percent": 30,
        "now_percent": 52,
        "points": 22,
        "window_hours": 6,
        "tag": "Surging",
        "earlier_percent": None,
        "earlier_hours": None,
    }
    assert [(r["title"], r["points"]) for r in story["ripples"]] == [
        ("Western Conference Winner", 15),
        ("NBA Best Record", 9),
    ]
    assert bill["ripples"] == [] and bill["link"] is None
    assert (bill["lead"]["before_percent"], bill["lead"]["now_percent"]) == (40, 60)
    assert bridge["tag"] == "Reversing" and bridge["ripples"] == []
    assert bridge["lead"] | {"market_id": 0, "outcome_id": 0} == {
        "market_id": 0,
        "outcome_id": 0,
        "title": "Will the bridge reopen by spring?",
        "outcome": "Yes",
        "before_percent": 58,
        "now_percent": 47,
        "points": -11,
        "window_hours": 1,
        "tag": "Reversing",
        "earlier_percent": 40,
        "earlier_hours": 6,
    }
    assert bill["lead"]["window_hours"] == 1
    assert payload["considered"]["moves"] == 5
    assert payload["generated_at"] == NOW.isoformat()


async def test_a_source_that_stopped_writing_is_not_trusted(pg) -> None:
    async with pg.maker() as session:
        world = World(session)
        await world.pulse("kalshi")
        moved = [(FLAT_SINCE, 0.30), (180, 0.55)]
        await world.market("Kalshi moved", moved)
        await world.market("Polymarket moved, then silence", moved, source="polymarket")
        await world.market(
            "Polymarket moved and was read again",
            moved,
            source="polymarket",
            last_updated=at(10),
        )
        await session.commit()

    payload = await _build(pg)
    assert sorted(_leads(payload)) == [
        "Kalshi moved",
        "Polymarket moved and was read again",
    ]


async def test_one_side_of_a_yes_or_no_market_and_settled_rows(pg) -> None:
    async with pg.maker() as session:
        world = World(session)
        await world.pulse("kalshi")
        yes_id = await world.market(
            "Will it happen?", [(FLAT_SINCE, 0.30), (180, 0.55)]
        )
        yes = await session.get(FuturesOutcome, yes_id)
        no = FuturesOutcome(
            market_id=yes.market_id,
            external_id="NO",
            name="No",
            current_probability=0.45,
            probability_change_24h=-0.25,
            last_updated=at(180),
        )
        session.add(no)
        await session.flush()
        for minutes, probability in ((FLAT_SINCE, 0.70), (180, 0.45)):
            session.add(
                FuturesOddsSnapshot(
                    outcome_id=no.id,
                    bookmaker="kalshi",
                    probability=probability,
                    captured_at=at(minutes),
                )
            )
        settled_id = await world.market(
            "Already settled", [(FLAT_SINCE, 0.30), (180, 0.60)]
        )
        (await session.get(FuturesOutcome, settled_id)).is_winner = True
        await session.commit()

    payload = await _build(pg)
    assert _leads(payload) == ["Will it happen?"]
    assert payload["storylines"][0]["lead"]["outcome"] == "Yes"
    assert payload["storylines"][0]["lead"]["points"] == 25


async def test_too_many_readings_is_refused_whole(pg, monkeypatch) -> None:
    async with pg.maker() as session:
        world = World(session)
        await world.pulse("kalshi")
        await world.market("Moved", [(FLAT_SINCE, 0.30), (180, 0.55)])
        await session.commit()
    monkeypatch.setattr(market_moves, "_RIPPLE_ROW_CAP", 3)
    with pytest.raises(market_moves.RipplesUnavailable):
        await _build(pg)


async def test_nothing_to_read_is_an_empty_answer_in_one_statement(pg) -> None:
    payload = await _build(pg)
    assert payload["storylines"] == []
    assert payload["considered"] == {"markets": 0, "outcomes": 0, "moves": 0}
    assert len(pg.statements) == 1
