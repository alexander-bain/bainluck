"""Regression tests for #14074 UGR external-candidate UNION and _folded_twins_batch GIN lookup."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy.dialects import postgresql

from app.utils import proven_duplicates as pd_mod
from app.utils import unified_game_read as ugr_mod

_T0 = datetime(2025, 5, 10, 12, 0, tzinfo=timezone.utc)


class _FakeResult:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def all(self):
        return self._rows

    def scalars(self):
        return self


@pytest.mark.asyncio
async def test_ugr_union_cte_hoists_page_id_exclusion_outside_arms():
    """Large page_ids NOT IN is evaluated once outside ugr_ext_cand, not repeated inside every UNION arm."""
    executed_sql: list[str] = []

    async def _capture_execute(stmt, *args, **kwargs):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        executed_sql.append(sql)
        if "FROM sports" in sql and "ugr_ext_cand" not in sql:
            return _FakeResult([(1, "basketball_nba"), (2, "icehockey_nhl")])
        return _FakeResult([])

    fake_sync = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        sync_session=SimpleNamespace(bind=fake_sync),
    )

    page = [
        SimpleNamespace(
            id=99001,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Cedar Hawks",
            away_team_name="Pine Foxes",
            commence_time=_T0,
        ),
        SimpleNamespace(
            id=99002,
            sport_id=2,
            sport=SimpleNamespace(key="icehockey_nhl"),
            home_team_name="Maple Owls",
            away_team_name="Birch Bears",
            commence_time=_T0 + timedelta(days=5),
        ),
    ]
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db, page, sport_key_fallback=None, include_same_league_external=True
        )

    assert len(executed_sql) == 2
    query_sql = executed_sql[1]
    assert "ugr_ext_cand" in query_sql
    cte_section, outer_section = re.split(r"\)\s*SELECT\b", query_sql, maxsplit=1)
    arms = [arm for arm in cte_section.split("UNION") if "FROM events" in arm]
    assert len(arms) >= 2
    for arm in arms:
        assert "99001" not in arm and "99002" not in arm
        assert "LIMIT" not in arm
    assert "99001" in outer_section and "99002" in outer_section
    assert "LIMIT" in outer_section


@pytest.mark.asyncio
async def test_folded_twins_batch_is_one_pg_statement_with_its_ids_as_constants():
    """On Postgres a page is one round trip, a hundred `@>` arms to a branch (#16611).

    It was a join against `unnest(tags)` from Dec 14 to 23, 2026. The planner
    guesses that a joined tag matches 1% of `events`, so it read the whole table in
    some runs: up to 1,790 lookups a day were cancelled at their time limit.
    """
    executed = []

    async def _capture_execute(stmt, *args, **kwargs):
        executed.append(stmt.compile(dialect=postgresql.dialect()))
        twin_tags = ["provenance:duplicate-of:101", "provenance:duplicate-of:102"]
        # A twin tagged against two games of the page comes back once per branch.
        row = (
            501,
            "Cedar Hawks",
            "Pine Foxes",
            {"espn": {"home_win_prob": 0.61}},
            twin_tags,
            0.58,
            0.42,
            10,
            20,
        )
        return _FakeResult([row, row])

    fake_sync = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        sync_session=SimpleNamespace(bind=fake_sync),
    )

    events = [
        SimpleNamespace(
            id=100 + i,
            home_team_name="Cedar Hawks",
            away_team_name="Pine Foxes",
            home_team_id=10,
            away_team_id=20,
        )
        for i in range(1, 251)
    ]

    canonicals, folded = await pd_mod._folded_twins_batch(fake_db, events)

    assert len(canonicals) == 250
    assert len(executed) == 1
    sql = str(executed[0])
    assert "unnest(" not in sql
    assert "JOIN" not in sql.upper()
    branches = sql.split("UNION ALL")
    assert [branch.count("events.event_tags @>") for branch in branches] == [100, 100, 50]
    asked = sorted(tag for tags in executed[0].params.values() for tag in tags)
    assert asked == sorted(f"provenance:duplicate-of:{event.id}" for event in events)
    assert len(folded[101]) == 1
    assert len(folded[102]) == 1
    assert folded[101][0][0] == 501


@pytest.mark.asyncio
async def test_folded_twins_batch_keeps_chunked_or_for_non_postgres():
    """Portable/SQLite sessions continue chunking via _FOLD_BATCH_ARMS without unnest."""
    executed_sql: list[str] = []

    async def _capture_execute(stmt, *args, **kwargs):
        executed_sql.append(str(stmt))
        return _FakeResult([])

    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
    )
    events = [
        SimpleNamespace(id=i, home_team_name="A", away_team_name="B")
        for i in range(1, 150)
    ]
    await pd_mod._folded_twins_batch(fake_db, events)
    assert len(executed_sql) == 2
    assert all("unnest" not in sql for sql in executed_sql)
