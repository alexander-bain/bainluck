"""#10024 — `dodgers world series` answers with the World Series board, not
"No results", proved through the route on real Postgres.

Production 2026-10-01, mid-postseason: `dodgers world series`, `yankees world
series`, `chiefs super bowl` each returned every list empty, while `phillies`
alone and `world series` alone found `MLB World Series Champion 2026`. The
reader named the board AND the team, and the query split across the two
fields: `world series` is in the market name, `dodgers` is one of its options.
Every recall arm wanted the whole query in one field.

Why Postgres: the split arms are trigram ILIKEs, a whole-word `~*` regex and a
correlated EXISTS, read by the tier-ordered window only when the other tier<=1
arms come back short. SQLite runs none of that as production does.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres team-plus-"
            "competition contract (CI provides one)"
        ),
    ),
]

WORLD_SERIES = "MLB World Series Champion 2026"
SUPER_BOWL = "NFL Super Bowl Winner"
WORLD_CUP = "World Cup Winner"
POKER = "World Series of Poker Main Event"

# (name, category, outcomes). Production's names for the first two (db-query,
# 2026-10-01 07:1xZ: markets 114584 and 86832).
BOARDS = [
    (WORLD_SERIES, "baseball", [
        "Los Angeles Dodgers", "New York Yankees", "Boston Red Sox",
        "Philadelphia Phillies",
    ]),
    (SUPER_BOWL, "football", ["Kansas City Chiefs", "Philadelphia Eagles"]),
    (WORLD_CUP, "soccer", ["Spain", "Brazil"]),
    # `red` and `sox` are both here, in two different options: one option must
    # carry the whole outcome run, so `red sox world series` may not reach this.
    (POKER, "poker", ["Red Johnson", "Sox Brennan"]),
]

# Enough `Red Sox` boards to fill the 20-row window from the name arm alone.
RED_SOX_PROPS = [f"Boston Red Sox prop {i}" for i in range(25)]


@pytest.fixture
async def maker():
    """Clean schema per test — the database is shared with the whole job."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    now = datetime.now(timezone.utc)
    rows = BOARDS + [(n, "baseball", ["Yes", "No"]) for n in RED_SOX_PROPS]
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as session:
        for i, (name, category, outcomes) in enumerate(rows):
            market = FuturesMarket(
                source="kalshi", external_id=f"split-10024-{i}", name=name,
                status="open", resolution_date=now + timedelta(days=30),
                llm_sport_category=category, volume=10_000.0,
            )
            session.add(market)
            await session.flush()
            for j, outcome in enumerate(outcomes):
                session.add(FuturesOutcome(
                    market_id=market.id, name=outcome,
                    current_probability=round(0.9 / len(outcomes), 4) + 0.01 * j,
                    external_id=f"{market.external_id}:{j}",
                ))
        await session.commit()

    yield session_maker

    await engine.dispose()


@pytest.fixture(params=["original", "maintained-copy"])
async def search(maker, request, monkeypatch):
    """`GET /api/events/search` (or `typeahead`) against the real app and database.

    Redis raises, so every ask is a cache miss — the strawman asks the same
    query the ship case asks, and a live cache would answer it from the fixed run.
    """
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import open_futures_outcomes as ofo

    if request.param == "maintained-copy":
        from sqlalchemy import func, insert, select
        from app.models.models import FuturesMarket, FuturesOutcome, OpenFuturesOutcome

        async with maker() as session:
            await session.execute(insert(OpenFuturesOutcome).from_select(
                ["outcome_id", "market_id", "name"],
                select(FuturesOutcome.id, FuturesOutcome.market_id, FuturesOutcome.name)
                .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
                .where(FuturesMarket.status == "open"),
            ))
            floor = await session.scalar(select(func.max(FuturesOutcome.id)))
            await session.commit()
        monkeypatch.setattr(ofo, "_state", lambda: {
            "reader_floor": floor, "pass_at": time.time(), "cycle_complete": True,
        })
    else:
        monkeypatch.setattr(ofo, "_state", lambda: None)

    async def _override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    app.dependency_overrides[get_optional_user] = lambda: None

    with patch(
        "app.tasks.redis_state.get_redis_client",
        side_effect=RuntimeError("no redis in the recall gate"),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http:

            async def _search(q: str, path: str = "search") -> dict:
                params = {"q": q, "debug_timing": 1} if path == "search" else {"q": q}
                resp = await http.get(f"/api/events/{path}", params=params)
                assert resp.status_code == 200, f"{path} {q!r} -> {resp.status_code}"
                return resp.json()

            yield _search

    app.dependency_overrides.clear()


def _futures(payload: dict) -> list[str]:
    assert "futures" in payload, f"no `futures` key; got {sorted(payload)}"
    return [f["name"] for f in payload["futures"] or []]


def _split_state(payload: dict) -> str:
    return payload["debug_timing"]["futures_split_arm"]


@pytest.mark.parametrize(
    "typed, board",
    [
        ("dodgers world series", WORLD_SERIES),
        ("world series dodgers", WORLD_SERIES),
        ("Yankees World Series", WORLD_SERIES),
        ("red sox world series", WORLD_SERIES),
        ("chiefs super bowl", SUPER_BOWL),
        # the team's full name: five terms (production 11:5xZ 10/1 built no arm)
        ("los angeles dodgers world series", WORLD_SERIES),
        ("kansas city chiefs super bowl", SUPER_BOWL),
    ],
)
async def test_a_team_plus_its_competition_reaches_the_board(search, typed, board):
    payload = await search(typed)
    names = _futures(payload)
    assert names and names[0] == board, names
    assert WORLD_CUP not in names, names
    assert _split_state(payload) == "merged", payload["debug_timing"]


async def test_the_outcome_run_must_be_one_option(search):
    """`red` and `sox` in two different poker options is not a Red Sox board."""
    names = _futures(await search("red sox world series"))
    assert POKER not in names, names


async def test_a_split_outcome_created_after_the_copy_is_still_found(search, maker):
    from app.models.models import FuturesMarket, FuturesOutcome

    async with maker() as session:
        market = FuturesMarket(
            source="kalshi", external_id="split-late-11933", name="Conference Trophy",
            status="open", resolution_date=datetime.now(timezone.utc) + timedelta(days=30),
            volume=10000.0,
        )
        session.add(market)
        await session.flush()
        session.add(FuturesOutcome(
            market_id=market.id, external_id="split-late-option-11933",
            name="Arizona Cardinals", current_probability=0.4,
        ))
        await session.commit()
    assert "Conference Trophy" in _futures(await search("cardinals conference trophy"))


async def test_a_market_closed_since_the_copy_never_reaches_the_page(search, maker):
    from sqlalchemy import update
    from app.models.models import FuturesMarket

    async with maker() as session:
        await session.execute(update(FuturesMarket).where(
            FuturesMarket.name == WORLD_SERIES,
        ).values(status="closed"))
        await session.commit()
    assert WORLD_SERIES not in _futures(await search("dodgers world series"))
    assert WORLD_SERIES not in _dropdown_futures(await search("dodgers world series", "typeahead"))


async def test_a_full_window_never_reads_the_split_arms(search):
    """`boston red sox` builds split arms and fills its window from the name arm
    here, so the split arms are not paid for."""
    payload = await search("boston red sox")
    assert len(_futures(payload)) >= 1
    assert _split_state(payload) == "skipped", payload["debug_timing"]


async def test_an_all_single_trigram_query_builds_no_split_arms(search):
    """`red sox` does NOT fill its window in production — this fixture's 25 props
    are why #10030 believed it would. Live, its split read hit the 1 s budget on
    most requests (`%red%` driving from outcomes, 2.6-4.8 s alone). Every term is
    one trigram, so no arm is built: `absent`, never a read. The rows it shows
    are the name arm's, unchanged."""
    payload = await search("red sox")
    assert _split_state(payload) == "absent", payload["debug_timing"]
    assert any("Red Sox" in n for n in _futures(payload)), _futures(payload)


async def test_without_the_split_arms_the_page_is_empty_again(search, monkeypatch):
    """The strawman: no split arms, and production's empty page comes back."""
    from app.routes import events as ev

    monkeypatch.setattr(ev, "_split_futures_arms", lambda expanded, **how: [])
    payload = await search("dodgers world series")
    assert WORLD_SERIES not in _futures(payload), _futures(payload)
    assert _split_state(payload) == "absent", payload["debug_timing"]


# --- the dropdown: /api/events/typeahead -------------------------------------


def _dropdown_futures(payload: dict) -> list[str]:
    assert "suggestions" in payload, f"no `suggestions` key; got {sorted(payload)}"
    return [s["text"] for s in payload["suggestions"] if s.get("type") == "futures"]


@pytest.mark.parametrize(
    "typed, board",
    [
        ("dodgers world series", WORLD_SERIES),
        ("red sox world series", WORLD_SERIES),
        ("chiefs super bowl", SUPER_BOWL),
        ("kansas city chiefs super bowl", SUPER_BOWL),
    ],
)
async def test_the_dropdown_offers_the_board(search, typed, board):
    names = _dropdown_futures(await search(typed, "typeahead"))
    assert board in names, names
    assert WORLD_CUP not in names and POKER not in names, names


async def test_a_dropdown_with_futures_never_reads_the_split_arms(search, monkeypatch):
    """Per keystroke: `red sox` already has boards, so the split read never runs."""
    from app.routes import events as ev

    calls = []
    real = ev._typeahead_split_rows

    async def _spy(*args, **kwargs):
        calls.append(args)
        return await real(*args, **kwargs)

    monkeypatch.setattr(ev, "_typeahead_split_rows", _spy)
    assert _dropdown_futures(await search("red sox", "typeahead"))
    assert calls == []
    await search("dodgers world series", "typeahead")
    assert len(calls) == 1, "the spy never saw the read it exists to count"


async def test_without_the_split_arms_the_dropdown_has_no_board(search, monkeypatch):
    from app.routes import events as ev

    monkeypatch.setattr(ev, "_split_futures_arms", lambda expanded, **how: [])
    names = _dropdown_futures(await search("dodgers world series", "typeahead"))
    assert WORLD_SERIES not in names, names


async def _seed_chennai(maker) -> None:
    from app.models.models import Sport, Team

    async with maker() as session:
        sport = Sport(key="cricket_ipl", name="IPL")
        session.add(sport)
        await session.flush()
        session.add(Team(sport_id=sport.id, name="Chennai Super Kings"))
        await session.commit()


def _dropdown_teams(payload: dict) -> list[str]:
    return [s["text"] for s in payload["suggestions"] if s.get("type") == "team"]


async def test_a_board_the_split_arms_found_gets_no_spelling_guess(search, maker):
    """Production 10:41Z 10/1: `chiefs super bowl` offered the Super Bowl board
    and then "Chennai Super Kings" — the did-you-mean arm guessing at the whole
    phrase after the split arms had already read it as team plus competition."""
    await _seed_chennai(maker)
    payload = await search("chiefs super bowl", "typeahead")
    assert SUPER_BOWL in _dropdown_futures(payload), payload["suggestions"]
    assert "Chennai Super Kings" not in _dropdown_teams(payload), payload["suggestions"]


async def test_a_misspelt_team_still_gets_the_spelling_guess(search, maker):
    """Control: no board answers `chenai super kings`, so the guess still runs."""
    await _seed_chennai(maker)
    payload = await search("chenai super kings", "typeahead")
    assert "Chennai Super Kings" in _dropdown_teams(payload), payload["suggestions"]
