"""Exact-parity and regression tests for #14074 cold Related Markets speed optimizations.

Covers:
1. ``CompiledTokenPatterns`` vs ``any_pattern_matches_token`` exact parity across
   ASCII, Unicode diacritics, punctuation, escaped LIKE metacharacters, empty
   strings, and interior substring refusals.
2. ``get_league_context``:
   - serves immediately from ``:stale`` playoff grid mirror without blocking on
     ``_compute_league_context`` and schedules at most one background refresh;
   - caches per DB bind token in process memo (bypassed when ``bind_token == 0``);
   - coalesces concurrent cold calls for the same league slug.
3. ``_related_futures_withheld_ids`` Core projection vs ORM path exact parity
   on local PostgreSQL (with strict ``127.0.0.1:5432`` env pinning, unique DB
   name, no pre-create ``dropdb``, and a mocked PG safety test).
4. Full ``_build_related_futures`` cold parity + ``< 500 ms`` local PostgreSQL
   latency check on invented multi-sport data.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport, Team
from app.routes import events as events_route
from app.services import league_context as lc
from app.tasks import redis_state
from app.utils import season_market_discovery as smd
from app.utils.team_pattern_match import any_pattern_matches_token, compile_token_patterns

_FROZEN_NOW = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)
_LOCAL_PG_HOST = "127.0.0.1"
_LOCAL_PG_PORT = "5432"


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock_and_reset_caches(monkeypatch):
    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)
    lc._reset_league_context_cache_for_tests()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    yield
    lc._reset_league_context_cache_for_tests()
    events_route._SPORT_COMPAT_IDS_CACHE.clear()


def _local_pg_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PG") and k != "DATABASE_URL"
    }
    env["PGHOST"] = _LOCAL_PG_HOST
    env["PGPORT"] = _LOCAL_PG_PORT
    env["PGUSER"] = getpass.getuser()
    env["PGDATABASE"] = "postgres"
    return env


def _pg_tools_available() -> bool:
    return all(shutil.which(tool) is not None for tool in ("pg_isready", "createdb", "dropdb"))


def _local_pg_available() -> bool:
    if not _pg_tools_available():
        return False
    return (
        subprocess.run(
            ["pg_isready"],
            env=_local_pg_env(),
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )


class _FakeRedis:
    def __init__(self, initial: dict[str, str] | None = None):
        self.store: dict[str, str] = dict(initial or {})

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, _ttl: int, value: str):
        self.store[key] = value

    def set(self, key: str, value: str, **_kw):
        self.store[key] = value
        return True

    def delete(self, *keys: str):
        for k in keys:
            self.store.pop(k, None)


class _BoundFakeSession:
    def __init__(self, token: int):
        self._bind = SimpleNamespace(token=token)

    def get_bind(self):
        return self._bind


@pytest.mark.parametrize(
    "label,patterns",
    [
        ("Lech Poznań Champion", ["Lech Poznań", "Poznań", "Lech"]),
        ("Anderlecht Champion", ["Lech Poznań", "Poznań", "Lech"]),
        ("Lechia Gdansk Winner", ["Lech Poznań", "Poznań", "Lech"]),
        ("AS Saint-Étienne Title", ["Saint-Étienne"]),
        ("Miami (OH) RedHawks", ["Miami (OH)"]),
        ("100% Club Winner", [r"100\% Club"]),
        ("1000% Club Winner", [r"100\% Club"]),
        ("Poznań Open", ["Pozna"]),
        ("", ["Harbor", "Bay"]),
        ("Harbor Hawks", []),
        ("Harbor Hawks", ["", "Bay"]),
    ],
)
def test_compiled_token_patterns_matches_reference(label, patterns):
    compiled = compile_token_patterns(patterns)
    assert compiled.matches(label) is any_pattern_matches_token(label, patterns)


def test_league_context_serves_stale_mirror_and_schedules_single_refresh():
    stale_payload = json.dumps({
        "columns": [{"key": "championship", "label": "Champion"}],
        "teams": [
            {
                "name": "Harbor Hawks",
                "team_id": 11,
                "cells": {
                    "championship": {
                        "merged_probability": 0.21,
                        "trend_24h": 0.02,
                        "state": "live",
                        "sources": [{"source": "kalshi"}],
                    }
                },
            }
        ],
    })
    fake_redis = _FakeRedis({"bainluck:category:playoffs:nba:stale": stale_payload})
    compute_calls = 0
    refresh_calls: list[str] = []

    async def _fake_compute(slug, _db):
        nonlocal compute_calls
        compute_calls += 1
        return None

    async def _run():
        with (
            patch.object(redis_state, "get_redis_client", lambda fast_fail=False: fake_redis),
            patch.object(lc, "_compute_league_context", _fake_compute),
            patch.object(lc, "_schedule_league_context_refresh", lambda slug: refresh_calls.append(slug)),
            patch("app.utils.unified_game_read._session_bind_token", lambda _db: 4242),
        ):
            db = _BoundFakeSession(token=4242)
            ctx1 = await lc.get_league_context("nba", db)
            ctx2 = await lc.get_league_context("nba", db)
            assert ctx1 is not None and ctx2 is not None
            assert ctx1.teams["harbor hawks"].cells["championship"] == pytest.approx(0.21)
            assert ctx2.teams["harbor hawks"].cells["championship"] == pytest.approx(0.21)
            # Never blocks on _compute_league_context; second call hits in-process memo.
            assert compute_calls == 0
            assert refresh_calls == ["nba"]

    asyncio.run(_run())


def test_league_context_rejects_prior_season_stale_mirror_and_refreshes_at_59s():
    """Checker #16803 regression: prior-season `:stale` mirror must be rejected, and
    a same-season `:stale` local memo must pick up a refreshed shared value at +59s."""
    from app.routes import playoffs as playoffs_route

    prior_season_stale = json.dumps({
        "season": "2023-24",
        "columns": [{"key": "championship", "label": "Champion"}],
        "teams": [
            {
                "name": "Harbor Hawks",
                "team_id": 11,
                "cells": {"championship": {"merged_probability": 0.11}},
            }
        ],
    })
    current_ctx = lc.LeagueContext(
        league_slug="nba",
        league_name="NBA",
        sport_group="basketball",
        teams={
            "harbor hawks": lc.TeamLeagueContext(
                team_name="Harbor Hawks",
                team_id=11,
                league_slug="nba",
                cells={"championship": 0.44},
            )
        },
        columns=[{"key": "championship", "label": "Champion"}],
        last_computed=_FROZEN_NOW.isoformat(),
    )

    # Part 1: prior-season `:stale` mirror rejected cold, local warm, shared warm, and read-only path.
    fake_redis = _FakeRedis({"bainluck:category:playoffs:nba:stale": prior_season_stale})
    compute_calls = 0

    async def _compute_current(_slug, _db):
        nonlocal compute_calls
        compute_calls += 1
        return current_ctx

    async def _run_prior_season():
        with (
            patch.object(redis_state, "get_redis_client", lambda fast_fail=False: fake_redis),
            patch.object(lc, "_compute_league_context", _compute_current),
            patch.object(playoffs_route, "_effective_grid_season", lambda _cfg: "2024-25"),
            patch("app.utils.unified_game_read._session_bind_token", lambda _db: 5150),
        ):
            # Read-only helper must also refuse the prior-season mirror.
            assert lc.read_cached_league_context("nba") is None
            assert "bainluck:league_context:nba" not in fake_redis.store

            db = _BoundFakeSession(token=5150)
            cold = await lc.get_league_context("nba", db)
            assert cold is not None
            assert cold.teams["harbor hawks"].cells["championship"] == pytest.approx(0.44)
            assert compute_calls == 1

            # Local warm read.
            local_warm = await lc.get_league_context("nba", db)
            assert local_warm is not None
            assert local_warm.teams["harbor hawks"].cells["championship"] == pytest.approx(0.44)
            assert compute_calls == 1

            # Shared warm read (local memo cleared, Redis holds fresh current-season context).
            lc._LEAGUE_CONTEXT_MEMO.clear()
            lc._LEAGUE_CONTEXT_MEMO_FROM_STALE.clear()
            shared_warm = await lc.get_league_context("nba", db)
            assert shared_warm is not None
            assert shared_warm.teams["harbor hawks"].cells["championship"] == pytest.approx(0.44)
            assert compute_calls == 1

    asyncio.run(_run_prior_season())

    # Part 2: same-season `:stale` memo switches immediately when shared cache updates at +59s.
    lc._reset_league_context_cache_for_tests()
    same_season_stale = json.dumps({
        "season": "2024-25",
        "columns": [{"key": "championship", "label": "Champion"}],
        "teams": [
            {
                "name": "Harbor Hawks",
                "team_id": 11,
                "cells": {"championship": {"merged_probability": 0.19}},
            }
        ],
    })
    swr_redis = _FakeRedis({"bainluck:category:playoffs:nba:stale": same_season_stale})
    clock = {"now": 1000.0}
    refreshes: list[str] = []

    async def _run_swr_59s():
        with (
            patch.object(redis_state, "get_redis_client", lambda fast_fail=False: swr_redis),
            patch.object(lc, "_schedule_league_context_refresh", lambda slug: refreshes.append(slug)),
            patch.object(playoffs_route, "_effective_grid_season", lambda _cfg: "2024-25"),
            patch.object(lc.time, "monotonic", lambda: clock["now"]),
            patch("app.utils.unified_game_read._session_bind_token", lambda _db: 5151),
        ):
            db = _BoundFakeSession(token=5151)
            initial = await lc.get_league_context("nba", db)
            assert initial is not None
            assert initial.teams["harbor hawks"].cells["championship"] == pytest.approx(0.19)
            assert refreshes == ["nba"]

            # Simulate background refresh writing current context to shared Redis at +59s (< 60s memo TTL).
            swr_redis.setex("bainluck:league_context:nba", lc.LEAGUE_CONTEXT_TTL, current_ctx.to_json())
            clock["now"] = 1059.0
            at_59s = await lc.get_league_context("nba", db)
            assert at_59s is not None
            assert at_59s.teams["harbor hawks"].cells["championship"] == pytest.approx(0.44)
            assert (5151, "nba") not in lc._LEAGUE_CONTEXT_MEMO_FROM_STALE
            assert refreshes == ["nba"]

            # Direct background-refresh memo push also replaces stale local copy immediately.
            lc._LEAGUE_CONTEXT_MEMO[(5151, "nba")] = (1200.0, initial)
            lc._LEAGUE_CONTEXT_MEMO_FROM_STALE.add((5151, "nba"))
            lc._refresh_memo_entries_for_slug("nba", current_ctx)
            assert lc._LEAGUE_CONTEXT_MEMO[(5151, "nba")][1] is current_ctx
            assert (5151, "nba") not in lc._LEAGUE_CONTEXT_MEMO_FROM_STALE

    asyncio.run(_run_swr_59s())


def test_league_context_coalesces_concurrent_cold_builds_and_bypasses_zero_bind():
    fake_redis = _FakeRedis()
    compute_calls = 0
    expected_ctx = lc.LeagueContext(
        league_slug="nba",
        league_name="NBA",
        sport_group="basketball",
        teams={},
        columns=[],
        last_computed=_FROZEN_NOW.isoformat(),
    )

    async def _slow_compute(_slug, _db):
        nonlocal compute_calls
        compute_calls += 1
        await asyncio.sleep(0.05)
        return expected_ctx

    async def _run():
        with (
            patch.object(redis_state, "get_redis_client", lambda fast_fail=False: fake_redis),
            patch.object(lc, "_compute_league_context", _slow_compute),
            patch(
                "app.utils.unified_game_read._session_bind_token",
                lambda db: getattr(db, "_bind", SimpleNamespace(token=0)).token,
            ),
        ):
            # Real bind token: 3 concurrent calls coalesce into 1 compute.
            db = _BoundFakeSession(token=7777)
            results = await asyncio.gather(
                lc.get_league_context("nba", db),
                lc.get_league_context("nba", db),
                lc.get_league_context("nba", db),
            )
            assert len(results) == 3 and all(r is expected_ctx for r in results)
            assert compute_calls == 1

            # Zero bind token (mock session): memo is bypassed.
            mock_db = SimpleNamespace()
            fake_redis.store.clear()
            await lc.get_league_context("nba", mock_db)
            assert compute_calls == 2

    asyncio.run(_run())


def test_local_pg_probe_never_inherits_external_pghost_or_drops_before_create(monkeypatch):
    monkeypatch.setenv("PGHOST", "prod.example.invalid")
    monkeypatch.setenv("PGPORT", "6432")
    monkeypatch.setenv("PGPASSWORD", "not-real")
    monkeypatch.setenv("DATABASE_URL", "postgresql://remote@prod.example.invalid/prod")

    env = _local_pg_env()
    assert env["PGHOST"] == _LOCAL_PG_HOST
    assert env["PGPORT"] == _LOCAL_PG_PORT
    assert "PGPASSWORD" not in env
    assert "DATABASE_URL" not in env

    monkeypatch.setattr(shutil, "which", lambda _tool: None)
    assert _local_pg_available() is False

    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
    calls: list[tuple[list[str], dict[str, str]]] = []

    def _fake_run(cmd, env=None, **_kw):
        calls.append((list(cmd), dict(env or {})))
        if cmd[0] == "pg_isready":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="mock create failure")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    with pytest.raises(pytest.skip.Exception):
        test_postgres_withheld_core_projection_and_cold_build_speed_parity()

    assert [cmd[0] for cmd, _ in calls] == ["pg_isready", "createdb"]
    for _cmd, call_env in calls:
        assert call_env["PGHOST"] == _LOCAL_PG_HOST
        assert call_env["PGPORT"] == _LOCAL_PG_PORT


def test_postgres_withheld_core_projection_and_cold_build_speed_parity():
    if not _local_pg_available():
        pytest.skip("local PostgreSQL is unavailable")

    async def _run():
        pg_env = _local_pg_env()
        db_name = f"bl_14074_test_{os.getpid()}_{uuid.uuid4().hex[:10]}"
        db_created = False
        created = subprocess.run(
            ["createdb", db_name],
            env=pg_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if created.returncode != 0:
            pytest.skip(f"createdb unavailable: {created.stderr.strip()}")
        db_created = True
        engine = create_async_engine(
            f"postgresql+asyncpg://{pg_env['PGUSER']}@{_LOCAL_PG_HOST}:{_LOCAL_PG_PORT}/{db_name}",
            echo=False,
        )
        try:
            tables = [
                t for name, t in Base.metadata.tables.items() if name != "container_provider_anchors"
            ]
            async with engine.begin() as conn:
                await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))

            Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
            async with Session() as db:
                db.add(Sport(id=1, key="basketball_nba", name="Basketball - NBA", group="Sports", active=True))
                await db.flush()
                for i in range(16):
                    db.add(
                        Team(
                            id=i + 1,
                            sport_id=1,
                            external_id=f"team-{i + 1}",
                            name=f"Harbor{i:02d} Club",
                            alternate_names=[f"H{i:02d}"],
                            roster_players=[{"name": f"Player_{i}_{p}", "position": "G"} for p in range(6)],
                        )
                    )
                await db.flush()
                db.add(
                    Event(
                        id=10001,
                        sport_id=1,
                        home_team_name="Harbor00 Club",
                        away_team_name="Harbor01 Club",
                        commence_time=_FROZEN_NOW + timedelta(hours=3),
                        status="scheduled",
                        external_id="ev-10001",
                    )
                )
                await db.flush()
                oid = 1
                for j in range(120):
                    tier = 1 + (j % 4)
                    db.add(
                        FuturesMarket(
                            id=j + 1,
                            external_id=f"KXNBAFUT-{j + 1}",
                            name=f"NBA Season Future {j}",
                            category="sports",
                            source="kalshi" if j % 2 == 0 else "polymarket",
                            status="open",
                            sport_id=1,
                            llm_sport_category="basketball",
                            market_tier=tier,
                            mutually_exclusive=True,
                            resolution_date=_FROZEN_NOW + timedelta(days=90),
                        )
                    )
                    for k in range(12):
                        # Include stale & zero-bid legs so withheld screen is actively exercised.
                        is_stale = (j == 0 and k == 0)
                        is_zero_bid = (j == 1 and k == 0)
                        db.add(
                            FuturesOutcome(
                                id=oid,
                                market_id=j + 1,
                                name=f"Harbor{k:02d} Club",
                                external_id=f"o-{oid}",
                                current_probability=0.08,
                                current_yes_bid=0.0 if is_zero_bid else 0.07,
                                current_yes_ask=1.0 if is_zero_bid else 0.09,
                                opening_probability=0.08,
                                last_updated=_FROZEN_NOW - timedelta(days=10 if is_stale else 0, minutes=2),
                                volume_24h=0.0 if is_zero_bid else 500.0,
                                volume_24h_at=_FROZEN_NOW - timedelta(minutes=2),
                            )
                        )
                        oid += 1
                await db.commit()
                await db.execute(text("ANALYZE"))
                await db.commit()

            # 1. Exact parity between ORM and Core-projected _related_futures_withheld_ids
            async with Session() as db:
                mkts = (await db.execute(select(FuturesMarket).order_by(FuturesMarket.id))).scalars().all()
                m_map = {m.id: m for m in mkts}
                for live_play in (False, True):
                    orm_w = await events_route._related_futures_withheld_ids(
                        db, m_map.keys(), live_play=live_play, markets_by_id=None
                    )
                    core_w = await events_route._related_futures_withheld_ids(
                        db, m_map.keys(), live_play=live_play, markets_by_id=m_map
                    )
                    assert set(orm_w) == set(core_w)
                    assert dict(getattr(orm_w, "trades", {})) == dict(getattr(core_w, "trades", {}))

            # 2. Cold _build_related_futures with :stale grid mirror completes well under 500 ms
            stale_payload = json.dumps({
                "columns": [{"key": "championship", "label": "Champion"}],
                "teams": [
                    {
                        "name": "Harbor00 Club",
                        "team_id": 1,
                        "cells": {
                            "championship": {
                                "merged_probability": 0.14,
                                "trend_24h": 0.01,
                                "state": "live",
                                "sources": [{"source": "kalshi"}],
                            }
                        },
                    }
                ],
            })
            fake_redis = _FakeRedis({"bainluck:category:playoffs:nba:stale": stale_payload})
            with (
                patch.object(redis_state, "get_redis_client", lambda fast_fail=False: fake_redis),
                patch.object(lc, "_schedule_league_context_refresh", lambda _slug: None),
            ):
                t0 = time.perf_counter()
                async with Session() as db:
                    resp, _status, _mids, _cacheable = await events_route._build_related_futures(
                        10001, db, debug=False
                    )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert resp["total_count"] > 0
            assert resp["league_context"] is not None
            assert elapsed_ms < 500.0, f"cold build took {elapsed_ms:.1f}ms"
        finally:
            await engine.dispose()
            if db_created:
                subprocess.run(["dropdb", "--force", "--if-exists", db_name], env=pg_env, check=False)

    asyncio.run(_run())
