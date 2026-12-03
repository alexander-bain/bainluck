"""#14324 — Real PostgreSQL EXPLAIN, entity resolution, cache & fallback gate.

Verifies on live PostgreSQL with production indexes created (`pg_trgm`,
`ix_teams_name_trgm`, `ix_teams_alt_names`, `ix_entities_*`, `ix_entity_aliases_*`,
`ix_futures_name_trgm`, `ix_futures_outcomes_name_trgm`):
1. Every query run by `resolve_trending_rows` uses indexes (`EXPLAIN` with
   `enable_seqscan = off` shows zero `Seq Scan` on `teams`, `entities`,
   `entity_aliases`, `futures_markets`, or `futures_outcomes`).
2. `"los angeles fc`"` + `"lafc"` collapse onto one canonical club row and
   arbitrary unresolved typed text is dropped.
3. Cache hits execute 0 DB queries, and a DB error after cache expiry serves the
   last-good list (not `[]`) with one warning log line.
"""

from __future__ import annotations

import logging
import os
import re
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.base import Executable
from sqlalchemy.sql.elements import ClauseElement
from sqlalchemy.sql.selectable import Select

from app.models.models import (
    Base,
    Entity,
    EntityAlias,
    Event,
    FuturesMarket,
    FuturesOutcome,
    Sport,
    Team,
    Venue,
)
from app.routes import events as events_route
from app.routes.events import get_trending_searches
from app.utils import search_trending as st
from app.utils.search_trending_resolver import resolve_trending_rows


class _ExplainStmt(Executable, ClauseElement):
    inherit_cache = False

    def __init__(self, element: Select):
        self.element = element


@compiles(_ExplainStmt, "postgresql")
def _compile_pg_explain(element: _ExplainStmt, compiler, **kw) -> str:
    return "EXPLAIN (FORMAT TEXT) " + compiler.process(element.element, **kw)

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run real-PostgreSQL #14324 tests",
    ),
    pytest.mark.asyncio,
]

T0 = 1_780_000_000.0


class _MemRedis:
    def __init__(self, initial_counts: dict[str, int]):
        self._buckets: dict[str, dict[str, float]] = {
            st.bucket_key(T0): {k: float(v) for k, v in initial_counts.items()}
        }
        self._aggs: dict[str, dict[str, float]] = {}
        self._kv: dict[str, bytes | str] = {}

    def zunionstore(self, dest: str, keys: list[str]) -> int:
        merged: dict[str, float] = {}
        for k in keys:
            for m, s in self._buckets.get(k, {}).items():
                merged[m] = merged.get(m, 0.0) + float(s)
        self._aggs[dest] = merged
        return len(merged)

    def expire(self, _key: str, _seconds: int) -> bool:
        return True

    def zrevrange(self, key: str, start: int, stop: int, withscores: bool = False):
        scores = self._aggs.get(key, {})
        ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        end = None if stop == -1 else stop + 1
        page = ordered[start:end]
        if withscores:
            return [(m.encode(), s) for m, s in page]
        return [m.encode() for m in page]

    def get(self, key: str):
        val = self._kv.get(key)
        return val.encode() if isinstance(val, str) else val

    def setex(self, key: str, _seconds: int, value: str | bytes) -> bool:
        self._kv[key] = value
        return True

    def set(self, key: str, value: str | bytes, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self._kv:
            return False
        self._kv[key] = value
        return True

    def delete(self, key: str) -> int:
        return 1 if self._kv.pop(key, None) is not None else 0


_PG_TABLES = [
    Sport.__table__,
    Venue.__table__,
    Team.__table__,
    Event.__table__,
    Entity.__table__,
    EntityAlias.__table__,
    FuturesMarket.__table__,
    FuturesOutcome.__table__,
]


@pytest.fixture
async def pg_session_maker():
    assert DB_URL is not None
    schema = f"trending_14324_{uuid4().hex[:12]}"
    admin = create_async_engine(DB_URL)
    async with admin.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        DB_URL,
        connect_args={"server_settings": {"search_path": f"{schema}, public"}},
        execution_options={"schema_translate_map": {None: schema}},
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=_PG_TABLES))
            # Production indexes declared via Alembic migrations outside models.py:
            await conn.execute(
                text(
                    f'CREATE INDEX IF NOT EXISTS ix_teams_name_trgm ON "{schema}".teams '
                    "USING gin (name gin_trgm_ops)"
                )
            )
            await conn.execute(
                text(
                    f'CREATE INDEX IF NOT EXISTS ix_teams_alt_names ON "{schema}".teams '
                    "USING gin (alternate_names jsonb_path_ops)"
                )
            )
            await conn.execute(
                text(
                    f'CREATE INDEX IF NOT EXISTS ix_futures_name_trgm ON "{schema}".futures_markets '
                    "USING gin (name gin_trgm_ops)"
                )
            )
            await conn.execute(
                text(
                    f'CREATE INDEX IF NOT EXISTS ix_futures_outcomes_name_trgm '
                    f'ON "{schema}".futures_outcomes '
                    "USING gin (name gin_trgm_ops)"
                )
            )
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


async def _seed_pg_data(maker) -> None:
    async with maker() as db:
        mls = Sport(key="soccer_usa_mls", name="MLS", group="Soccer", active=True)
        cup = Sport(
            key="soccer_concacaf_leagues_cup",
            name="Leagues Cup",
            group="Soccer",
            active=True,
        )
        nba = Sport(key="basketball_nba", name="NBA", group="Basketball", active=True)
        nfl = Sport(
            key="americanfootball_nfl",
            name="NFL",
            group="American Football",
            active=True,
        )
        db.add_all([mls, cup, nba, nfl])
        await db.flush()

        lafc = Team(
            sport_id=mls.id,
            name="LAFC",
            abbreviation="LAFC",
            alternate_names=["Los Angeles FC"],
        )
        lafc_cup = Team(
            sport_id=cup.id,
            name="Los Angeles FC",
        )
        celtics = Team(
            sport_id=nba.id,
            name="Boston Celtics",
            abbreviation="BOS",
            alternate_names=["Celtics"],
        )
        patriots = Team(
            sport_id=nfl.id,
            name="New England Patriots",
            abbreviation="NE",
        )
        stl = Team(
            sport_id=mls.id,
            name="St. Louis City SC",
            abbreviation="STL",
        )
        # Extra padding rows so PG planner exercises real index stats cleanly.
        filler_teams = [
            Team(sport_id=nba.id, name=f"Filler Franchise {i}", abbreviation=f"F{i}")
            for i in range(40)
        ]
        db.add_all([lafc, lafc_cup, celtics, patriots, stl, *filler_teams])
        await db.flush()

        lafc_ent = Entity(
            kind="team",
            canonical_name="LAFC",
            sport_key="soccer_usa_mls",
            source_team_id=lafc.id,
            confidence=1.0,
        )
        alcaraz = Entity(kind="person", canonical_name="Carlos Alcaraz", confidence=1.0)
        masters = Entity(kind="event_concept", canonical_name="The Masters", confidence=1.0)
        db.add_all([lafc_ent, alcaraz, masters])
        await db.flush()

        db.add_all(
            [
                EntityAlias(
                    entity_id=lafc_ent.id,
                    alias="LAFC",
                    alias_norm="lafc",
                    alias_type="canonical",
                    source="seed_teams",
                ),
                EntityAlias(
                    entity_id=lafc_ent.id,
                    alias="Los Angeles FC",
                    alias_norm="los angeles fc",
                    alias_type="common_name",
                    source="seed_teams",
                ),
                EntityAlias(
                    entity_id=alcaraz.id,
                    alias="Carlos Alcaraz",
                    alias_norm="carlos alcaraz",
                    alias_type="canonical",
                    source="seed",
                ),
                EntityAlias(
                    entity_id=masters.id,
                    alias="Masters",
                    alias_norm="masters",
                    alias_type="common_name",
                    source="seed",
                ),
            ]
        )
        await db.commit()


async def test_pg_explain_shows_no_seq_scan_on_teams_entities_or_futures(
    pg_session_maker,
) -> None:
    await _seed_pg_data(pg_session_maker)

    captured_stmts: list[tuple[Select, str]] = []
    async with pg_session_maker() as db:
        await db.execute(text("ANALYZE"))
        orig_exec = db.execute

        async def _spy_exec(stmt, *args, **kwargs):
            compiled = str(stmt.compile(dialect=postgresql.dialect()))
            if isinstance(stmt, Select):
                captured_stmts.append((stmt, compiled))
            return await orig_exec(stmt, *args, **kwargs)

        db.execute = _spy_exec  # type: ignore[method-assign]
        resolved = await resolve_trending_rows(
            db,
            [
                ("los angeles fc`", 9.0),
                ("lafc", 1.0),
                ("boston celtics", 3.0),
                ("carlos alcaraz", 2.0),
                ("masters", 1.0),
                ("not an entity", 50.0),
            ],
            limit=5,
        )

    assert resolved == [
        ("LAFC", 10),
        ("Boston Celtics", 3),
        ("Carlos Alcaraz", 2),
        ("The Masters", 1),
    ]
    assert captured_stmts, "Expected resolver to issue DB queries"

    forbidden_tables = ("futures_markets", "futures_outcomes")
    for _stmt, sql in captured_stmts:
        low = sql.lower()
        for tbl in forbidden_tables:
            assert tbl not in low, f"Unexpected query referencing {tbl}:\n{sql}"

    async with pg_session_maker() as db:
        await db.execute(text("SET LOCAL enable_seqscan = off"))
        for stmt, sql in captured_stmts:
            plan_lines = (await db.execute(_ExplainStmt(stmt))).scalars().all()
            plan = "\n".join(plan_lines)
            for table in (
                "teams",
                "entities",
                "entity_aliases",
                "futures_markets",
                "futures_outcomes",
            ):
                assert not re.search(
                    rf"Seq Scan on (?:\S+\.)?{re.escape(table)}\b", plan
                ), f"Sequential scan on {table} for query:\n{sql}\nPlan:\n{plan}"


async def test_pg_route_resolves_caches_and_serves_last_good_on_db_error(
    pg_session_maker,
    caplog,
) -> None:
    events_route._TRENDING_REFRESH_LOCKS.clear()
    await _seed_pg_data(pg_session_maker)
    rc = _MemRedis(
        {
            "los angeles fc`": 9,
            "lafc": 1,
            "st. louis city": 1,
            "patriots": 1,
            "boston celtics": 1,
            "garbage query": 99,
        }
    )

    async with pg_session_maker() as db:
        with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc), patch.object(
            st, "_now", lambda: T0
        ):
            first = (await get_trending_searches(db=db))["trending"]

    assert first == [
        {"query": "LAFC", "count": 10},
        {"query": "Boston Celtics", "count": 1},
        {"query": "New England Patriots", "count": 1},
        {"query": "St. Louis City SC", "count": 1},
    ]

    class ExplodingSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("pg down")

    # 1. Warm 10-min cache serves without hitting DB.
    with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc), patch.object(
        st, "_now", lambda: T0
    ):
        cached_resp = (await get_trending_searches(db=ExplodingSession()))["trending"]  # type: ignore[arg-type]
    assert cached_resp == first

    # 2. Expired cache + DB failure serves last_good (NOT `[]`) and logs one warning.
    rc.delete(st.TRENDING_RESOLVED_CACHE_KEY)
    with caplog.at_level(logging.WARNING, logger="app.routes.events"):
        with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc), patch.object(
            st, "_now", lambda: T0
        ):
            degraded = (await get_trending_searches(db=ExplodingSession()))["trending"]  # type: ignore[arg-type]

    assert degraded == first
    assert len(caplog.records) == 1
