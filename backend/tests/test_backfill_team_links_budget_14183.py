"""#14183 row 8 — backfill_team_links open-query plan, phase budget, and terminal contract."""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


from app.models.models import Base, FuturesMarket, FuturesOutcome, Sport, Team  # noqa: E402
from app.tasks import team_linking  # noqa: E402
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, verdict_for  # noqa: E402


def _make_engine():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _regexp(conn, _record):
        conn.create_function(
            "regexp",
            2,
            lambda pat, val: bool(val is not None and re.search(pat, val, re.IGNORECASE)),
        )
        conn.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN")

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _pg_regex_to_sqlite(conn, cursor, statement, params, context, executemany):
        return statement.replace(" ~* ", " REGEXP "), params

    Base.metadata.create_all(engine)
    return engine


class _AsyncSessionShim:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def get(self, entity, ident):
        return self._s.get(entity, ident)

    async def commit(self):
        self._s.commit()

    @asynccontextmanager
    async def begin_nested(self):
        with self._s.begin_nested():
            yield


def _patch_env(monkeypatch, engine, *, clock_fn=None, redis_seed=None):
    redis_mem: dict[str, str] = dict(redis_seed or {})

    class _FakeRedis:
        def get(self, key):
            return redis_mem.get(key)

        def set(self, key, val):
            redis_mem[key] = str(val)

        def delete(self, key):
            redis_mem.pop(key, None)

    @asynccontextmanager
    async def _fake_session():
        with Session(engine) as s:
            yield _AsyncSessionShim(s)

    monkeypatch.setattr(team_linking, "get_task_session", _fake_session)
    monkeypatch.setattr(team_linking, "_cursor_store", lambda: _FakeRedis())
    if clock_fn is not None:
        monkeypatch.setattr(team_linking, "_monotonic", clock_fn)
    return redis_mem


def test_open_unlinked_outcomes_query_defeats_pkey_scan():
    open_sql = str(
        team_linking.unlinked_outcomes_query(
            open_markets=True, cursor=0, batch=100
        ).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    resolved_sql = str(
        team_linking.unlinked_outcomes_query(
            open_markets=False, cursor=0, batch=100
        ).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "ORDER BY futures_outcomes.id + 0" in open_sql
    assert "futures_outcomes.id + 0" not in resolved_sql


def test_budget_exhaustion_before_phase3_stops_cleanly_and_persists_phase2_cursor(monkeypatch):
    engine = _make_engine()
    with Session(engine) as s:
        s.add(Sport(id=1, key="basketball_nba", name="NBA", active=True))
        s.add(
            Team(
                id=10,
                sport_id=1,
                name="Boston Celtics",
                alternate_names=["Celtics"],
            )
        )
        s.add(
            FuturesMarket(
                id=1,
                source="polymarket",
                external_id="nba-champ",
                name="NBA Champion",
                category="championship",
                llm_sport_category="basketball",
                status="open",
                market_tier=1,
            )
        )
        s.add(FuturesOutcome(id=50, market_id=1, external_id="o50", name="Boston Celtics"))
        s.commit()

    calls = {"fixture": 0, "relink_league": 0}
    clock = {"now": 0.0}

    async def _fixture_then_expire(*_args, **_kwargs):
        calls["fixture"] += 1
        clock["now"] = 200.0

    async def _spy_relink_league(*_args, **_kwargs):
        calls["relink_league"] += 1

    redis_mem = _patch_env(
        monkeypatch,
        engine,
        clock_fn=lambda: clock["now"],
        redis_seed={team_linking._CURSOR_KEY_OPEN: "12"},
    )
    monkeypatch.setattr(team_linking, "_relink_outside_fixture", _fixture_then_expire)
    monkeypatch.setattr(team_linking, "_relink_outside_market_league", _spy_relink_league)

    stats = asyncio.run(team_linking._backfill_team_links(limit=20, use_llm=False))
    assert stats["errors"] == []
    assert stats["outcomes_linked"] == 1
    assert calls["fixture"] == 1
    assert stats["terminal"] == "partial"
    assert stats["stopped_at"] == "phase3_market_league_relink"
    assert calls["relink_league"] == 0
    # Phase 2 wrapped (1 < 10) and flushed even though Phase 3 did not run.
    assert team_linking._CURSOR_KEY_OPEN not in redis_mem

    verdict = verdict_for("backfill_team_links", stats)
    assert verdict.verdict == PARTIAL
    assert verdict.authoritative is True
    assert verdict.blocks_success is True


def test_budget_exhaustion_in_phase2b_does_not_skip_unprocessed_categories(monkeypatch):
    engine = _make_engine()
    with Session(engine) as s:
        s.add(Sport(id=1, key="basketball_nba", name="NBA", active=True))
        s.add(
            FuturesMarket(
                id=1,
                source="polymarket",
                external_id="nba-champ",
                name="NBA Champion",
                category="championship",
                llm_sport_category="basketball",
                status="open",
                market_tier=1,
            )
        )
        s.add(FuturesOutcome(id=50, market_id=1, external_id="o50", name="Unknown Player"))
        s.commit()

    ticks = iter([0.0, 200.0, 201.0])
    redis_mem = _patch_env(
        monkeypatch,
        engine,
        clock_fn=lambda: next(ticks, 201.0),
        redis_seed={team_linking._CURSOR_KEY_OPEN: "12"},
    )
    stats = asyncio.run(team_linking._backfill_team_links(limit=20, use_llm=False))
    assert stats["terminal"] == "partial"
    assert stats["stopped_at"] == "phase2b:basketball"
    assert redis_mem[team_linking._CURSOR_KEY_OPEN] == "12"


def test_soft_time_limit_in_repair_unit_returns_partial_instead_of_swallowing(monkeypatch):
    engine = _make_engine()
    _patch_env(monkeypatch, engine, clock_fn=lambda: 1.0)

    async def _noop(*_args, **_kwargs):
        return None

    async def _raise_soft_limit(*_args, **_kwargs):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(team_linking, "_relink_outside_fixture", _noop)
    monkeypatch.setattr(team_linking, "_relink_outside_market_league", _raise_soft_limit)

    stats = asyncio.run(team_linking._backfill_team_links(limit=10, use_llm=False))
    assert stats["terminal"] == "partial"
    assert stats["stopped_at"] == "phase3_market_league_relink"
    assert stats["reason"] == "soft_time_limit_during:phase3_market_league_relink"
    assert verdict_for("backfill_team_links", stats).verdict == PARTIAL


def test_complete_and_failed_verdict_and_celery_registration(monkeypatch):
    engine = _make_engine()
    _patch_env(monkeypatch, engine, clock_fn=lambda: 1.0)

    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(team_linking, "_relink_outside_fixture", _noop)
    monkeypatch.setattr(team_linking, "_relink_outside_market_league", _noop)
    monkeypatch.setattr(team_linking, "_relink_outside_market_conference", _noop)
    monkeypatch.setattr(team_linking, "_unlink_given_name_city_alias", _noop)
    monkeypatch.setattr(team_linking, "_relink_contradicted_in_league", _noop)

    ok_stats = asyncio.run(team_linking._backfill_team_links(limit=10, use_llm=False))
    assert ok_stats["errors"] == []
    assert ok_stats["terminal"] == "complete"
    assert ok_stats["stopped_at"] is None
    assert verdict_for("backfill_team_links", ok_stats).verdict == COMPLETE

    @asynccontextmanager
    async def _broken_session():
        raise RuntimeError("db offline")
        yield  # pragma: no cover

    monkeypatch.setattr(team_linking, "get_task_session", _broken_session)
    err_stats = asyncio.run(team_linking._backfill_team_links(limit=10, use_llm=False))
    assert err_stats["terminal"] == "failed"
    assert verdict_for("backfill_team_links", err_stats).verdict == FAILED

    from app.tasks import backfill_team_links

    assert backfill_team_links.soft_time_limit == 240
    assert backfill_team_links.time_limit == 270
