"""Regression tests for /api/events/{id}/history L1 compression, SWR & encoding (#14074)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from unittest.mock import AsyncMock

import pytest

from app.routes import events as events_route
from app.utils import event_history_cache as ehc

NOW = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)


def test_lease_and_stale_keeps_recently_finished_short_without_stale():
    payload = {"event_id": 11, "status": "completed"}

    recent_marks, token1 = ehc.begin_marks()
    try:
        ehc.mark_finished(True, finished_at=NOW - timedelta(minutes=2))
    finally:
        ehc.end_marks(token1)
    assert ehc.lease_and_stale_for(recent_marks, payload, now_utc=NOW) == (
        ehc.FINISHED_TTL,
        False,
    )

    settled_marks, token2 = ehc.begin_marks()
    try:
        ehc.mark_finished(True, finished_at=NOW - timedelta(hours=2))
    finally:
        ehc.end_marks(token2)
    assert ehc.lease_and_stale_for(settled_marks, payload, now_utc=NOW) == (
        ehc.SETTLED_FINISHED_TTL,
        True,
    )


def test_event_history_cache_compresses_large_finished_payload():
    ehc._reset_for_tests()
    big_body = json.dumps(
        {
            "event_id": 99,
            "history": [
                {"timestamp": NOW.isoformat(), "home_probability": 0.5}
                for _ in range(2500)
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    assert len(big_body) > 100_000
    k = ehc.finished_cache_key(99, "since_start")
    ehc.write(k, big_body, "public, max-age=3600", ehc.SETTLED_FINISHED_TTL, allow_stale=True)
    assert 0 < ehc.total_bytes() < len(big_body) // 3
    assert ehc.read(k) == (big_body, "public, max-age=3600")
    ehc._reset_for_tests()


@pytest.mark.asyncio
async def test_route_serves_stale_hit_for_settled_finished_and_refreshes(monkeypatch):
    ehc._reset_for_tests()
    clock = [1000.0]
    monkeypatch.setattr(ehc.time, "time", lambda: clock[0])

    calls = 0

    async def fake_build(event_id, *, hours, chart_range, response, db, fresh):
        nonlocal calls
        calls += 1
        ehc.mark_finished(True, finished_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc))
        return {"event_id": event_id, "status": "completed", "marker": calls}

    class _DummySessionCtx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(events_route, "get_event_odds_history", fake_build)
    monkeypatch.setattr(
        "app.services.database.async_session_maker",
        lambda: _DummySessionCtx(),
    )

    k = ehc.finished_cache_key(77, "since_start")
    body_v1 = events_route._encode_history_payload(
        {"event_id": 77, "status": "completed", "marker": 0}
    )
    ehc.write(
        k,
        body_v1,
        "public, max-age=3600",
        ehc.SETTLED_FINISHED_TTL,
        now=clock[0],
        allow_stale=True,
    )

    # Past 300s fresh TTL, inside 1500s stale grace: serves stale_hit immediately & refreshes async.
    clock[0] = 1400.0
    resp = await events_route.get_event_odds_history_cached(
        77, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp.headers["x-feed-cache"] == "stale_hit"
    assert json.loads(resp.body)["marker"] == 0
    await asyncio.sleep(0.05)
    assert calls == 1
    hit = ehc.read(k, now=clock[0])
    assert hit is not None
    assert json.loads(hit[0])["marker"] == 1
    ehc._reset_for_tests()


def test_encode_history_payload_handles_decimal_fallback():
    raw_ok = events_route._encode_history_payload({"event_id": 1, "points": 2})
    assert json.loads(raw_ok) == {"event_id": 1, "points": 2}
    raw_dec = events_route._encode_history_payload({"p": Decimal("0.55")})
    assert json.loads(raw_dec) == {"p": 0.55}


@pytest.mark.asyncio
async def test_late_settled_event_keeps_short_lease_despite_earlier_observed_play_end():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from tests.test_history_play_end_not_result_write_1833 import (
        EVENT_ID,
        _books,
        _kalshi_rows,
        _score,
        _Session,
    )

    now = datetime.now(timezone.utc)
    tip = (now - timedelta(hours=8)).replace(second=0, microsecond=0)
    recent_completed_at = (now - timedelta(minutes=2)).replace(microsecond=0)
    event = SimpleNamespace(
        id=EVENT_ID,
        status="completed",
        commence_time=tip,
        completed_at=recent_completed_at,
        home_team_name="Dubai Basketball",
        away_team_name="Real Madrid",
        home_score=78,
        away_score=77,
        sport=SimpleNamespace(key="basketball_euroleague"),
        sport_id=1,
        box_score_data=None,
        win_probability_sources={"kalshi": {"value": 0.99}},
    )
    scores = [_score(event, recent_completed_at + timedelta(milliseconds=50), 78, 77)]
    session = _Session(event, _books(tip), _kalshi_rows(tip), scores)

    marks, token = ehc.begin_marks()
    try:
        payload = await events_route.get_event_odds_history(
            event_id=EVENT_ID,
            hours=24,
            response=MagicMock(headers={}),
            db=session,
        )
    finally:
        ehc.end_marks(token)

    # Confirm the #1833 late-settlement play-end shift ran (`score_history` was moved back ~6h).
    last_score_ts = datetime.fromisoformat(payload["score_history"][-1]["timestamp"])
    assert last_score_ts < recent_completed_at - timedelta(hours=1)
    # Lease decision MUST use `completed_at` (~2m old -> 45s short lease, no stale), not `observed_play_end`.
    assert ehc.lease_and_stale_for(marks, payload, now_utc=now) == (
        ehc.FINISHED_TTL,
        False,
    )


@pytest.mark.asyncio
async def test_refresh_drops_finished_stale_copy_when_game_becomes_not_finished(monkeypatch):
    ehc._reset_for_tests()
    clock = [1_000.0]
    monkeypatch.setattr(ehc.time, "time", lambda: clock[0])

    calls = 0

    async def fake_build(event_id, *, hours, chart_range, response, db, fresh):
        nonlocal calls
        calls += 1
        # Game is no longer finished (e.g. mistakenly settled, now reopened/live).
        ehc.mark_finished(False)
        return {"event_id": event_id, "status": "live", "marker": calls}

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(events_route, "get_event_odds_history", fake_build)
    monkeypatch.setattr(
        "app.services.database.async_session_maker",
        lambda: _DummySessionCtx(),
    )

    k = ehc.finished_cache_key(78, "since_start")
    body_stale = events_route._encode_history_payload(
        {"event_id": 78, "status": "completed", "marker": 0}
    )
    ehc.write(
        k,
        body_stale,
        "public, max-age=3600",
        ehc.SETTLED_FINISHED_TTL,
        now=clock[0],
        allow_stale=True,
    )

    # Past 300s fresh TTL, inside stale grace: first read serves `stale_hit` and
    # starts background refresh, which sees `finished=False` and drops `k`'s stale copy.
    clock[0] = 1_400.0
    resp1 = await events_route.get_event_odds_history_cached(
        78, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp1.headers["x-feed-cache"] == "stale_hit"
    assert json.loads(resp1.body)["marker"] == 0

    await asyncio.sleep(0.05)
    assert calls == 1
    assert ehc.read(k, now=clock[0]) is None
    assert ehc.read_stale(k, now=clock[0]) is None

    # Next read cannot serve `stale_hit` from `finished_key`; it runs a fresh build.
    resp2 = await events_route.get_event_odds_history_cached(
        78, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp2.headers["x-feed-cache"] == "miss"
    assert calls == 2
    assert json.loads(resp2.body)["marker"] == 2
    ehc._reset_for_tests()


def test_finished_event_history_default_batch_size_25(monkeypatch):
    from app.services import finished_event_history as feh

    monkeypatch.delenv("FINISHED_EVENT_HISTORY_BATCH_SIZE", raising=False)
    assert feh.DEFAULT_BATCH_SIZE == 25
    assert feh.configured_batch_size() == 25


def test_combined_pg_history_queries_share_single_cte_and_union_all():
    from sqlalchemy.dialects import postgresql

    window_start = NOW - timedelta(hours=3)
    end_cap = NOW

    for builder, kwargs in (
        (
            events_route._build_odds_since_start_combined_query_pg,
            {
                "window_start": window_start,
                "end_cap": end_cap,
                "limit": events_route.EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
            },
        ),
        (
            events_route._build_odds_split_budget_combined_query_pg,
            {
                "split_at": window_start,
                "end_cap": end_cap,
                "pre_limit": events_route.EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP,
                "in_limit": events_route.EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
            },
        ),
        (
            events_route._build_win_prob_since_start_combined_query_pg,
            {"window_start": window_start, "end_cap": end_cap},
        ),
    ):
        stmt = builder(14074, **kwargs)
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        assert sql.count("WITH RECURSIVE") == 1, sql
        assert "UNION ALL" in sql, sql

    since_sql = str(
        events_route._build_odds_since_start_combined_query_pg(
            14074, window_start=window_start, end_cap=end_cap, limit=5
        ).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "AS odds_in_arm" in since_sql and since_sql.count("LIMIT 5") >= 2, since_sql

    split_sql = str(
        events_route._build_odds_split_budget_combined_query_pg(
            14074, split_at=window_start, end_cap=end_cap, pre_limit=5, in_limit=7
        ).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "AS odds_pre_arm" in split_sql and "AS odds_in_arm" in split_sql
    assert split_sql.count("LIMIT 5") >= 2 and split_sql.count("LIMIT 7") >= 2, split_sql


@pytest.mark.asyncio
async def test_durable_miss_skips_small_tables_fingerprint_scan(monkeypatch):
    import contextlib
    from fastapi import Response
    from sqlalchemy import create_engine, event as sa_event
    from sqlalchemy.dialects.sqlite.base import DATETIME as _SQLITE_DATETIME
    from sqlalchemy.orm import Session

    from app.models.models import Base, Event, Sport
    from app.services import finished_event_history as feh

    ehc._reset_for_tests()
    feh._reset_claims_for_tests()

    orig_result_processor = _SQLITE_DATETIME.result_processor

    def _utc_result_processor(self, dialect, coltype):
        base_proc = orig_result_processor(self, dialect, coltype)
        if base_proc is None or not getattr(self, "timezone", False):
            return base_proc

        def _process(value):
            parsed = base_proc(value)
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return _process

    monkeypatch.setattr(_SQLITE_DATETIME, "result_processor", _utc_result_processor)

    wanted_tables = [
        t for t in Base.metadata.sorted_tables if t.name in {"sports", "events"}
    ]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=wanted_tables)
    events_log: list[str] = []
    small_table_version = {"rev": 1}

    class _AsyncShim:
        def __init__(self, sess: Session):
            self._s = sess

        async def execute(self, stmt, *a, **k):
            sql_str = str(stmt)
            if "FROM odds_snapshots" in sql_str and small_table_version["rev"] == 1:
                events_log.append("mid_build")
                small_table_version["rev"] = 2
            return self._s.execute(stmt, *a, **k)

        def add_all(self, objs):
            self._s.add_all(objs)

        async def commit(self):
            self._s.commit()

    @contextlib.asynccontextmanager
    async def _maker():
        session = Session(engine, expire_on_commit=False)

        @sa_event.listens_for(session, "loaded_as_persistent")
        def _reattach_utc(_sess, instance):
            for attr, value in list(instance.__dict__.items()):
                if isinstance(value, datetime) and value.tzinfo is None:
                    instance.__dict__[attr] = value.replace(tzinfo=timezone.utc)

        try:
            yield _AsyncShim(session)
        finally:
            session.close()

    class _AbortAfterDurableCheck(Exception):
        pass

    try:
        kickoff = NOW - timedelta(hours=6)
        completed = kickoff + timedelta(hours=3)
        sport = Sport(
            id=1,
            key="americanfootball_nfl",
            name="NFL",
            group="American Football",
            active=True,
        )
        event = Event(
            id=140741,
            sport_id=1,
            external_id="ext_140741",
            espn_id="espn_140741",
            home_team_name="Home Team",
            away_team_name="Away Team",
            commence_time=kickoff,
            commence_time_source="espn",
            status="completed",
            home_score=24,
            away_score=17,
            completed_at=completed,
            win_probability_sources={},
            box_score_data={},
        )
        async with _maker() as db:
            db.add_all([sport, event])
            await db.commit()

        fp_calls = 0

        async def _spy_small_tables_fp(_db, _event_id, _series_ids):
            nonlocal fp_calls
            fp_calls += 1
            return {"small_tables": "ok"}

        async def _miss_status(_db, _event_id):
            return "miss", None

        async def _stop_before_full_queries(*_a, **_kw):
            raise _AbortAfterDurableCheck()

        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(feh, "compute_small_tables_fingerprint", _spy_small_tables_fp)
        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _miss_status)
        monkeypatch.setattr(events_route, "_is_postgresql_session", lambda _db: True)
        monkeypatch.setattr(events_route, "_read_odds_since_start_pg", _stop_before_full_queries)
        monkeypatch.setattr(events_route, "_read_win_prob_since_start_pg", _stop_before_full_queries)

        async with _maker() as db:
            with pytest.raises(_AbortAfterDurableCheck):
                await events_route.get_event_odds_history(
                    140741,
                    hours=48,
                    chart_range="since_start",
                    response=Response(),
                    db=db,
                    fresh=False,
                )

        assert fp_calls == 0

        async def _hit_status(_db, _event_id):
            fp = feh.build_fingerprint(event, [], [140741], {"small_tables": "ok"})
            return "hit", {
                "v": 1,
                "fingerprint": fp,
                "payload": {
                    "event_id": 140741,
                    "home_team": "Home Team",
                    "away_team": "Away Team",
                    "commence_time": kickoff.isoformat(),
                    "completed_at": completed.isoformat(),
                    "status": "completed",
                    "time_domain": {"mode": "game"},
                    "history": [],
                    "bookmaker_history": {},
                    "score_history": [],
                    "espn_history": [],
                    "win_prob_history": {},
                    "win_prob_sources": {},
                },
            }

        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _hit_status)
        async with _maker() as db:
            payload = await events_route.get_event_odds_history(
                140741,
                hours=48,
                chart_range="since_start",
                response=Response(),
                db=db,
                fresh=False,
            )

        assert payload["event_id"] == 140741
        assert fp_calls == 1
    finally:
        engine.dispose()
        ehc._reset_for_tests()
        feh._reset_claims_for_tests()


@pytest.mark.asyncio
async def test_durable_miss_reads_fingerprint_before_build_so_late_writes_invalidate_14074(
    monkeypatch,
):
    """When stored chart misses on range='all', fingerprint MUST be read before building so concurrent writes invalidate."""
    import contextlib
    from fastapi import Response
    from sqlalchemy import create_engine, event as sa_event
    from sqlalchemy.dialects.sqlite.base import DATETIME as _SQLITE_DATETIME
    from sqlalchemy.orm import Session

    from app.models.models import Base, Event, Sport
    from app.services import finished_event_history as feh

    ehc._reset_for_tests()
    feh._reset_claims_for_tests()

    orig_result_processor = _SQLITE_DATETIME.result_processor

    def _utc_result_processor(self, dialect, coltype):
        base_proc = orig_result_processor(self, dialect, coltype)
        if base_proc is None or not getattr(self, "timezone", False):
            return base_proc

        def _process(value):
            parsed = base_proc(value)
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return _process

    monkeypatch.setattr(_SQLITE_DATETIME, "result_processor", _utc_result_processor)

    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(_t, _c, **_kw):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(_t, _c, **_kw):
        return "TEXT"

    wanted_tables = [
        t
        for t in Base.metadata.sorted_tables
        if t.name
        in {
            "sports",
            "teams",
            "events",
            "odds_snapshots",
            "score_snapshots",
            "espn_snapshots",
            "win_prob_snapshots",
            "scoring_plays",
            "futures_markets",
            "futures_outcomes",
            "game_moments",
        }
    ]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=wanted_tables)
    events_log: list[str] = []
    small_table_version = {"rev": 1}

    class _AsyncShim:
        def __init__(self, sess: Session):
            self._s = sess

        async def execute(self, stmt, *a, **k):
            sql_str = str(stmt)
            if "FROM odds_snapshots" in sql_str and small_table_version["rev"] == 1:
                events_log.append("mid_build")
                small_table_version["rev"] = 2
            return self._s.execute(stmt, *a, **k)

        def add_all(self, objs):
            self._s.add_all(objs)

        async def commit(self):
            self._s.commit()

    @contextlib.asynccontextmanager
    async def _maker():
        session = Session(engine, expire_on_commit=False)

        @sa_event.listens_for(session, "loaded_as_persistent")
        def _reattach_utc(_sess, instance):
            for attr, value in list(instance.__dict__.items()):
                if isinstance(value, datetime) and value.tzinfo is None:
                    instance.__dict__[attr] = value.replace(tzinfo=timezone.utc)

        try:
            yield _AsyncShim(session)
        finally:
            session.close()

    try:
        kickoff = NOW - timedelta(hours=6)
        completed = kickoff + timedelta(hours=3)
        sport = Sport(
            id=1,
            key="americanfootball_nfl",
            name="NFL",
            group="American Football",
            active=True,
        )
        event = Event(
            id=140742,
            sport_id=1,
            external_id="ext_140742",
            espn_id="espn_140742",
            home_team_name="Home Team",
            away_team_name="Away Team",
            commence_time=kickoff,
            commence_time_source="espn",
            status="completed",
            home_score=24,
            away_score=17,
            completed_at=completed,
            win_probability_sources={},
            box_score_data={},
        )
        async with _maker() as db:
            db.add_all([sport, event])
            await db.commit()

        written_rows: list[dict] = []

        async def _spy_small_tables_fp(_db, _event_id, _series_ids):
            events_log.append(f"fp_read:rev={small_table_version['rev']}")
            return {"rev": small_table_version["rev"]}

        async def _status_fn(_db, _event_id):
            if written_rows:
                return "hit", dict(written_rows[-1])
            return "miss", None

        async def _spy_write(_db, _event_id, *, payload, fingerprint, **_kw):
            events_log.append(f"write:fp={fingerprint}")
            written_rows.append({"v": 1, "fingerprint": fingerprint, "payload": payload})
            return True

        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(feh, "compute_small_tables_fingerprint", _spy_small_tables_fp)
        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _status_fn)
        monkeypatch.setattr(feh, "write_finished_event_history", _spy_write)
        monkeypatch.setattr(feh, "cold_miss_mode", lambda: "full_build")
        monkeypatch.setattr(events_route, "_is_postgresql_session", lambda _db: False)

        async with _maker() as db:
            await events_route.get_event_odds_history(
                140742,
                hours=48,
                chart_range="all",
                response=Response(),
                db=db,
                fresh=False,
            )

        pre_build_fp = feh.build_fingerprint(event, [], [140742], {"rev": 1})
        post_build_fp = feh.build_fingerprint(event, [], [140742], {"rev": 2})
        assert pre_build_fp != post_build_fp
        assert events_log.index("fp_read:rev=1") < events_log.index("mid_build")
        assert len(written_rows) == 1
        assert written_rows[0]["fingerprint"] == pre_build_fp

        # Next read observes rev=2, sees mismatch vs pre_build_fp, and rebuilds instead of serving stale!
        async with _maker() as db:
            await events_route.get_event_odds_history(
                140742,
                hours=48,
                chart_range="all",
                response=Response(),
                db=db,
                fresh=False,
            )

        assert len(written_rows) == 2
        assert written_rows[-1]["fingerprint"] == post_build_fp
    finally:
        engine.dispose()
        ehc._reset_for_tests()
        feh._reset_claims_for_tests()


@pytest.mark.asyncio
async def test_durable_hit_fingerprint_failure_treats_store_as_unavailable_14074(
    monkeypatch,
):
    """When a stored chart IS found and small-tables fingerprint read fails, treat store as unavailable (never cold miss)."""
    import contextlib
    from fastapi import Response
    from sqlalchemy import create_engine, event as sa_event
    from sqlalchemy.dialects.sqlite.base import DATETIME as _SQLITE_DATETIME
    from sqlalchemy.orm import Session

    from app.models.models import Base, Event, Sport
    from app.services import finished_event_history as feh

    ehc._reset_for_tests()
    feh._reset_claims_for_tests()

    orig_result_processor = _SQLITE_DATETIME.result_processor

    def _utc_result_processor(self, dialect, coltype):
        base_proc = orig_result_processor(self, dialect, coltype)
        if base_proc is None or not getattr(self, "timezone", False):
            return base_proc

        def _process(value):
            parsed = base_proc(value)
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return _process

    monkeypatch.setattr(_SQLITE_DATETIME, "result_processor", _utc_result_processor)

    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(_t, _c, **_kw):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(_t, _c, **_kw):
        return "TEXT"

    wanted_tables = [
        t
        for t in Base.metadata.sorted_tables
        if t.name
        in {
            "sports",
            "teams",
            "events",
            "odds_snapshots",
            "score_snapshots",
            "espn_snapshots",
            "win_prob_snapshots",
            "scoring_plays",
            "futures_markets",
            "futures_outcomes",
            "game_moments",
        }
    ]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=wanted_tables)
    events_log: list[str] = []
    small_table_version = {"rev": 1}

    class _AsyncShim:
        def __init__(self, sess: Session):
            self._s = sess

        async def execute(self, stmt, *a, **k):
            sql_str = str(stmt)
            if "FROM odds_snapshots" in sql_str and small_table_version["rev"] == 1:
                events_log.append("mid_build")
                small_table_version["rev"] = 2
            return self._s.execute(stmt, *a, **k)

        def add_all(self, objs):
            self._s.add_all(objs)

        async def commit(self):
            self._s.commit()

    @contextlib.asynccontextmanager
    async def _maker():
        session = Session(engine, expire_on_commit=False)

        @sa_event.listens_for(session, "loaded_as_persistent")
        def _reattach_utc(_sess, instance):
            for attr, value in list(instance.__dict__.items()):
                if isinstance(value, datetime) and value.tzinfo is None:
                    instance.__dict__[attr] = value.replace(tzinfo=timezone.utc)

        try:
            yield _AsyncShim(session)
        finally:
            session.close()

    try:
        kickoff = NOW - timedelta(hours=6)
        completed = kickoff + timedelta(hours=3)
        sport = Sport(
            id=1,
            key="americanfootball_nfl",
            name="NFL",
            group="American Football",
            active=True,
        )
        event = Event(
            id=140743,
            sport_id=1,
            external_id="ext_140743",
            espn_id="espn_140743",
            home_team_name="Home Team",
            away_team_name="Away Team",
            commence_time=kickoff,
            commence_time_source="espn",
            status="completed",
            home_score=24,
            away_score=17,
            completed_at=completed,
            win_probability_sources={},
            box_score_data={},
        )
        async with _maker() as db:
            db.add_all([sport, event])
            await db.commit()

        enqueued: list[list[int]] = []
        writes: list[str] = []

        async def _hit_status(_db, _event_id):
            return "hit", {"v": 1, "fingerprint": "any-fp", "payload": {"event_id": 140743}}

        async def _failing_fp(_db, _event_id, _series_ids):
            return None

        async def _spy_write(*_a, **_kw):
            writes.append("wrote")
            return True

        from app import tasks as app_tasks

        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _hit_status)
        monkeypatch.setattr(feh, "compute_small_tables_fingerprint", _failing_fp)
        monkeypatch.setattr(feh, "write_finished_event_history", _spy_write)
        monkeypatch.setattr(feh, "cold_miss_mode", lambda: feh.COLD_MISS_SINCE_START_FALLBACK)
        monkeypatch.setattr(
            app_tasks.materialize_finished_event_charts,
            "apply_async",
            lambda *a, **kw: enqueued.append(list((kw.get("kwargs") or {}).get("event_ids") or [])),
        )
        monkeypatch.setattr(events_route, "_is_postgresql_session", lambda _db: False)

        async with _maker() as db:
            payload = await events_route.get_event_odds_history(
                140743,
                hours=48,
                chart_range="all",
                response=Response(),
                db=db,
                fresh=False,
            )

        assert payload["event_id"] == 140743
        assert payload["pre_window_omitted"] is False
        assert enqueued == []
        assert writes == []
    finally:
        engine.dispose()
        ehc._reset_for_tests()
        feh._reset_claims_for_tests()


def test_lease_and_stale_grace_scheduled_boundaries():
    now = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
    marks = ehc.BuildMarks()
    marks.finished = False

    far_kickoff = (now + timedelta(seconds=1200)).isoformat()
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": far_kickoff}, now_utc=now
    ) == (ehc.SCHEDULED_TTL, True, ehc.SCHEDULED_STALE_GRACE)

    two_min_left = (now + timedelta(seconds=120)).isoformat()
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": two_min_left}, now_utc=now
    ) == (15.0, True, 105.0)

    twenty_left = (now + timedelta(seconds=20)).isoformat()
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": twenty_left}, now_utc=now
    ) == (15.0, True, 5.0)

    eight_left = (now + timedelta(seconds=8)).isoformat()
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": eight_left}, now_utc=now
    ) == (8.0, False, 0.0)

    at_kickoff = now.isoformat()
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": at_kickoff}, now_utc=now
    ) == (0.0, False, 0.0)

    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": None}, now_utc=now
    ) == (ehc.SCHEDULED_TTL, False, 0.0)

    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "live", "commence_time": far_kickoff}, now_utc=now
    ) == (0.0, False, 0.0)

    marks.partial = True
    assert ehc.lease_and_stale_grace_for(
        marks, {"status": "scheduled", "commence_time": far_kickoff}, now_utc=now
    ) == (0.0, False, 0.0)


@pytest.mark.asyncio
async def test_route_caches_scheduled_hit_and_stale_refresh_drops_at_live(monkeypatch):
    ehc._reset_for_tests()
    clock = [1_000.0]
    monkeypatch.setattr(ehc.time, "time", lambda: clock[0])

    calls = 0
    mode = "scheduled"
    future_kickoff = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()

    async def fake_build(event_id, *, hours, chart_range, response, db, fresh):
        nonlocal calls
        calls += 1
        ehc.mark_finished(False)
        if response is not None:
            response.headers["Cache-Control"] = "public, max-age=10"
        return {
            "event_id": event_id,
            "status": mode,
            "commence_time": future_kickoff,
            "marker": calls,
        }

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(events_route, "get_event_odds_history", fake_build)
    monkeypatch.setattr(
        "app.services.database.async_session_maker",
        lambda: _DummySessionCtx(),
    )

    # First read: miss, builds once and caches scheduled payload in memory.
    resp1 = await events_route.get_event_odds_history_cached(
        812, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp1.headers["x-feed-cache"] == "miss"
    assert json.loads(resp1.body)["marker"] == 1
    assert calls == 1

    # Second read within SCHEDULED_TTL (15s): hit with 0 DB builds.
    clock[0] = 1_005.0
    resp2 = await events_route.get_event_odds_history_cached(
        812, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp2.headers["x-feed-cache"] == "hit"
    assert json.loads(resp2.body)["marker"] == 1
    assert calls == 1

    # After 15s fresh TTL, inside 45s stale grace: serves stale_hit immediately & refreshes async.
    clock[0] = 1_025.0
    resp3 = await events_route.get_event_odds_history_cached(
        812, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp3.headers["x-feed-cache"] == "stale_hit"
    assert json.loads(resp3.body)["marker"] == 1
    await asyncio.sleep(0.05)
    assert calls == 2

    key = ehc.cache_key(812, 48, "since_start")
    refreshed = ehc.read(key, now=clock[0])
    assert refreshed is not None
    assert json.loads(refreshed[0])["marker"] == 2

    # Next expiry when status flips to live: stale refresh sees status="live" and drops stale copy.
    mode = "live"
    clock[0] = 1_045.0
    resp4 = await events_route.get_event_odds_history_cached(
        812, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp4.headers["x-feed-cache"] == "stale_hit"
    await asyncio.sleep(0.05)
    assert calls == 3
    assert ehc.read(key, now=clock[0]) is None
    assert ehc.read_stale(key, now=clock[0]) is None

    # Subsequent read rebuilds live directly with no stale entry retained.
    resp5 = await events_route.get_event_odds_history_cached(
        812, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp5.headers["x-feed-cache"] == "miss"
    assert json.loads(resp5.body)["status"] == "live"
    assert calls == 4
    ehc._reset_for_tests()


@pytest.mark.asyncio
async def test_withhold_settled_market_series_reuses_prefetched_markets_and_falls_back_for_missing():
    from types import SimpleNamespace

    from app.utils.settled_chart import withhold_settled_market_series

    class _CountingScalars:
        def __init__(self, items):
            self._items = items

        def unique(self):
            return self

        def all(self):
            return list(self._items)

    class _CountingResult:
        def __init__(self, items):
            self._items = items

        def scalars(self):
            return _CountingScalars(self._items)

    class _CountingDB:
        def __init__(self, extra_rows):
            self.queries = 0
            self.extra_rows = extra_rows

        async def execute(self, stmt):
            self.queries += 1
            return _CountingResult(self.extra_rows)

    now_iso = datetime.now(timezone.utc).isoformat()
    settled_market = SimpleNamespace(
        id=9001,
        status="resolved",
        settled_at=datetime.now(timezone.utc),
        outcomes=[],
    )
    open_market = SimpleNamespace(
        id=9002,
        status="open",
        settled_at=None,
        outcomes=[],
    )

    history = {
        "kalshi": [{"timestamp": now_iso, "home_probability": 0.99, "game_state": {"market_id": 9001}}],
        "polymarket": [{"timestamp": now_iso, "home_probability": 0.55, "game_state": {"market_id": 9002}}],
    }
    meta = {"kalshi": {"snapshot_count": 1}, "polymarket": {"snapshot_count": 1}}
    db = _CountingDB([])
    dropped, withheld = await withhold_settled_market_series(
        db, history, meta, prefetched_markets=[settled_market, open_market]
    )
    assert dropped == 1
    assert withheld == {9001}
    assert db.queries == 0

    # Missing ID falls back to querying DB for the un-prefetched market only.
    missing_settled = SimpleNamespace(
        id=9003,
        status="settled",
        settled_at=None,
        outcomes=[],
    )
    history2 = {
        "kalshi": [{"timestamp": now_iso, "home_probability": 0.98, "game_state": {"market_id": 9003}}],
    }
    meta2 = {"kalshi": {"snapshot_count": 1}}
    db2 = _CountingDB([missing_settled])
    dropped2, withheld2 = await withhold_settled_market_series(
        db2, history2, meta2, prefetched_markets=[open_market]
    )
    assert dropped2 == 1
    assert withheld2 == {9003}
    assert db2.queries == 1


@pytest.mark.asyncio
async def test_pre_kickoff_scheduled_route_loads_linked_futures_markets_once():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from tests.test_history_play_end_not_result_write_1833 import (
        _Session,
        _books,
    )

    now = datetime.now(timezone.utc).replace(microsecond=0)
    tip = now + timedelta(hours=3)
    event = SimpleNamespace(
        id=140744,
        status="scheduled",
        commence_time=tip,
        completed_at=None,
        home_team_name="Harbor Hawks",
        away_team_name="Cedar Owls",
        home_team_id=101,
        away_team_id=102,
        home_score=None,
        away_score=None,
        sport=SimpleNamespace(key="basketball_nba"),
        sport_id=2,
        box_score_data=None,
        win_probability_sources={"kalshi": {"value": 0.55}},
    )
    kalshi_with_market = [
        SimpleNamespace(
            source="kalshi",
            captured_at=now - timedelta(minutes=15),
            home_probability=0.55,
            away_probability=0.45,
            game_state={"market_id": 77101},
        )
    ]

    class _CountingPreKickoffSession(_Session):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.futures_market_queries = 0

        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                self.futures_market_queries += 1
            return await super().execute(stmt, *args, **kwargs)

    session = _CountingPreKickoffSession(event, _books(now - timedelta(minutes=30)), kalshi_with_market, [])
    payload = await events_route.get_event_odds_history(
        event_id=140744,
        hours=24,
        response=MagicMock(headers={}),
        db=session,
    )
    assert payload["event_id"] == 140744
    assert session.futures_market_queries == 1


def test_live_finished_entries_survive_pregame_burst_and_expired_sweep(monkeypatch):
    import hashlib

    ehc._reset_for_tests()
    monkeypatch.setattr(ehc, "_COMPRESS_THRESHOLD_BYTES", 10 * 1024 * 1024)

    def _blob(tag: int, size: int) -> bytes:
        seed = hashlib.sha256(f"ev-{tag}".encode()).digest()
        return (seed * ((size // len(seed)) + 1))[:size]

    # 1. Exact 32 MB scenario: 40 x 300 KB finished charts (12 MB) followed by
    # 120 x 300 KB pre-game charts (36 MB) opened over 60 seconds.
    finished_bodies = {i: _blob(i, 300_000) for i in range(40)}
    for i, body in finished_bodies.items():
        ehc.write(
            ehc.finished_cache_key(1000 + i, "since_start"),
            body,
            "public, max-age=3600",
            ehc.SETTLED_FINISHED_TTL,
            now=0.0,
            allow_stale=True,
            stale_grace=ehc.FINISHED_STALE_GRACE,
            scheduled=False,
        )

    for j in range(120):
        ehc.write(
            ehc.cache_key(2000 + j, 48, "since_start"),
            _blob(2000 + j, 300_000),
            "public, max-age=10",
            ehc.SCHEDULED_TTL,
            now=0.5 * (j + 1),
            allow_stale=True,
            stale_grace=ehc.SCHEDULED_STALE_GRACE,
            scheduled=True,
        )

    for check_now in (59.0, 180.0):
        fresh_hits = sum(
            ehc.read(ehc.finished_cache_key(1000 + i, "since_start"), now=check_now) is not None
            for i in range(40)
        )
        stale_hits = sum(
            ehc.read_stale(ehc.finished_cache_key(1000 + i, "since_start"), now=check_now) is not None
            for i in range(40)
        )
        assert fresh_hits == 40
        assert stale_hits == 40

    # 2. Pure expired-sweep guarantee even with no scheduled sub-budget difference:
    # write a live finished entry, saturate with entries that expire at t=60, then
    # write one more entry at t=180; expired entries must drop before live finished.
    ehc._reset_for_tests()
    monkeypatch.setattr(ehc, "MAX_BYTES", 100_000)
    monkeypatch.setattr(ehc, "MAX_STALE_BYTES", 100_000)
    monkeypatch.setattr(ehc, "MAX_SCHEDULED_BYTES", 100_000)
    monkeypatch.setattr(ehc, "MAX_SCHEDULED_STALE_BYTES", 100_000)

    keep_key = ehc.finished_cache_key(9999, "since_start")
    keep_body = _blob(9999, 30_000)
    ehc.write(
        keep_key,
        keep_body,
        "public, max-age=3600",
        300.0,
        now=0.0,
        allow_stale=True,
        stale_grace=1500.0,
        scheduled=False,
    )
    for k in range(3):
        ehc.write(
            ehc.cache_key(8000 + k, 48, "since_start"),
            _blob(8000 + k, 20_000),
            "public, max-age=10",
            15.0,
            now=1.0,
            allow_stale=True,
            stale_grace=45.0,
            scheduled=True,
        )

    # At t=180 all three pre-game entries (fresh @16s, stale @61s) have expired.
    # Writing another 30 KB entry exceeds 100 KB before sweep and must sweep the
    # expired pre-game keys instead of evicting the still-live finished chart.
    ehc.write(
        ehc.cache_key(8999, 48, "since_start"),
        _blob(8999, 30_000),
        "public, max-age=10",
        15.0,
        now=180.0,
        allow_stale=True,
        stale_grace=45.0,
        scheduled=True,
    )
    assert ehc.read(keep_key, now=180.0) == (keep_body, "public, max-age=3600")
    assert ehc.read_stale(keep_key, now=180.0) == (keep_body, "public, max-age=3600")
    ehc._reset_for_tests()


def test_invalidate_event_and_disable_stale_maintain_scheduled_byte_counters():
    ehc._reset_for_tests()
    try:
        k_sched = ehc.cache_key(501, 48, "since_start")
        k_fin = ehc.finished_cache_key(502, "since_start")
        b1 = b'{"event":501,"v":1}'
        b2 = b'{"event":501,"v":2}'
        bf = b'{"event":502,"v":1}'

        ehc.write(
            k_sched,
            b1,
            "public, max-age=10",
            ehc.SCHEDULED_TTL,
            now=100.0,
            allow_stale=True,
            stale_grace=ehc.SCHEDULED_STALE_GRACE,
            scheduled=True,
        )
        ehc.write(
            k_fin,
            bf,
            "public, max-age=3600",
            ehc.SETTLED_FINISHED_TTL,
            now=100.0,
            allow_stale=True,
            stale_grace=ehc.FINISHED_STALE_GRACE,
            scheduled=False,
        )
        assert ehc._scheduled_bytes == len(b1)
        assert ehc._scheduled_stale_bytes == len(b1)
        assert ehc._total_bytes == len(b1) + len(bf)
        assert ehc._stale_total_bytes == len(b1) + len(bf)

        # Rewriting k_sched with allow_stale=False clears its scheduled stale entry & bytes.
        ehc.write(
            k_sched,
            b2,
            "public, max-age=10",
            ehc.SCHEDULED_TTL,
            now=105.0,
            allow_stale=False,
            stale_grace=0.0,
            scheduled=True,
        )
        assert ehc._scheduled_bytes == len(b2)
        assert ehc._scheduled_stale_bytes == 0
        assert ehc._total_bytes == len(b2) + len(bf)
        assert ehc._stale_total_bytes == len(bf)

        # Re-add stale copy, then invalidate_event(501) clears fresh + stale scheduled bytes cleanly.
        ehc.write(
            k_sched,
            b2,
            "public, max-age=10",
            ehc.SCHEDULED_TTL,
            now=110.0,
            allow_stale=True,
            stale_grace=ehc.SCHEDULED_STALE_GRACE,
            scheduled=True,
        )
        assert ehc.invalidate_event(501) == 1
        assert ehc._scheduled_bytes == 0
        assert ehc._scheduled_stale_bytes == 0
        assert ehc._total_bytes == len(bf)
        assert ehc._stale_total_bytes == len(bf)
        assert ehc.read(k_fin, now=115.0) == (bf, "public, max-age=3600")
    finally:
        ehc._reset_for_tests()


def _make_live_history_test_env(monkeypatch, *, event, odds_pg_rows, wp_pg_rows, split_rows):
    from types import SimpleNamespace

    class _FakeScalarResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        def scalars(self):
            return self

        def unique(self):
            return self

        def all(self):
            return list(self._rows)

        def first(self):
            return self._rows[0] if self._rows else None

    class _FakeRouteDB:
        def get_bind(self):
            return None

        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "events.id, events.home_team_name" in sql:
                return _FakeScalarResult(
                    [(event.id, event.home_team_name, event.away_team_name)]
                )
            if "FROM events" in sql:
                return _FakeScalarResult([event])
            return _FakeScalarResult([])

    calls = {"odds_pg": [], "wp_pg": [], "split": []}

    async def _spy_odds_pg(*args, **kwargs):
        calls["odds_pg"].append((args, kwargs))
        return list(odds_pg_rows)

    async def _spy_wp_pg(*args, **kwargs):
        calls["wp_pg"].append((args, kwargs))
        return list(wp_pg_rows)

    async def _spy_split(*args, **kwargs):
        calls["split"].append((args, kwargs))
        return list(split_rows)

    async def _resolve_event(db, ev_arg, *, requested_id):
        return SimpleNamespace(event=ev_arg, event_id=requested_id)

    async def _fold_series(db, eid, absorbed):
        return [eid]

    async def _folded_sources(db, ev_arg, absorbed):
        return dict(getattr(ev_arg, "win_probability_sources", None) or {}), None

    async def _no_absorbed(db, ev_arg):
        return [], True

    async def _noop_settled(*args, **kwargs):
        return None

    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: True)
    monkeypatch.setattr(events_route, "_read_odds_since_start_pg", _spy_odds_pg)
    monkeypatch.setattr(events_route, "_read_win_prob_since_start_pg", _spy_wp_pg)
    monkeypatch.setattr(events_route, "_snapshots_with_split_budget", _spy_split)
    monkeypatch.setattr(
        "app.utils.serve_fold_absorbed.serve_fold_absorbed_rows_with_completeness",
        _no_absorbed,
    )
    monkeypatch.setattr(events_route, "resolve_served_event", _resolve_event)
    monkeypatch.setattr(
        "app.utils.proven_duplicates.folded_series_event_ids", _fold_series
    )
    monkeypatch.setattr(
        "app.utils.proven_duplicates.folded_probability_sources_with_revision",
        _folded_sources,
    )
    monkeypatch.setattr(events_route, "_settled_hero_result", _noop_settled)
    monkeypatch.setattr(
        "app.utils.winprob_evidence.drop_superseded_estimates", lambda pts: (pts, 0)
    )
    monkeypatch.setattr(
        "app.utils.winprob_evidence.drop_candles_under_live_readings",
        lambda pts: (pts, 0),
    )
    return _FakeRouteDB(), calls


@pytest.mark.asyncio
async def test_live_since_start_pushes_down_on_pg_and_is_not_cached(monkeypatch):
    from app.models.models import Event, OddsSnapshot, Sport, WinProbSnapshot

    ehc._reset_for_tests()
    now_utc = datetime.now(timezone.utc)
    kickoff = (now_utc - timedelta(minutes=30)).replace(second=0, microsecond=0)
    sport = Sport(id=1, key="americanfootball_nfl", name="NFL")
    ev = Event(
        id=9501,
        sport_id=1,
        sport=sport,
        home_team_name="Bears",
        away_team_name="Packers",
        commence_time=kickoff,
        commence_time_source="espn",
        external_id="espn-9501",
        status="live",
        win_probability_sources={"betting": {"home_prob": 0.61, "weight": 3.0}},
        box_score_data={},
    )
    odds_rows = [
        OddsSnapshot(
            id=1,
            event_id=9501,
            bookmaker="draftkings",
            captured_at=kickoff - timedelta(minutes=10),
            home_win_probability=0.52,
            away_win_probability=0.48,
        ),
        OddsSnapshot(
            id=2,
            event_id=9501,
            bookmaker="draftkings",
            captured_at=kickoff + timedelta(minutes=5),
            home_win_probability=0.55,
            away_win_probability=0.45,
        ),
        OddsSnapshot(
            id=3,
            event_id=9501,
            bookmaker="draftkings",
            captured_at=kickoff + timedelta(minutes=15),
            home_win_probability=0.61,
            away_win_probability=0.39,
        ),
    ]
    wp_rows = [
        WinProbSnapshot(
            id=11,
            event_id=9501,
            source="kalshi",
            captured_at=kickoff + timedelta(minutes=10),
            home_win_probability=0.58,
            away_win_probability=0.42,
        ),
        WinProbSnapshot(
            id=12,
            event_id=9501,
            source="kalshi",
            captured_at=kickoff + timedelta(minutes=20),
            home_win_probability=0.62,
            away_win_probability=0.38,
        ),
    ]

    db, calls = _make_live_history_test_env(
        monkeypatch,
        event=ev,
        odds_pg_rows=odds_rows,
        wp_pg_rows=wp_rows,
        split_rows=[],
    )
    payload = await events_route.get_event_odds_history(
        9501,
        hours=168,
        chart_range=events_route.EVENT_HISTORY_RANGE_SINCE_START,
        db=db,
        fresh=False,
    )
    assert len(calls["odds_pg"]) == 1
    assert len(calls["wp_pg"]) == 1
    assert calls["split"] == []
    assert payload["pre_window_omitted"] is True
    assert payload["served_range"] == events_route.EVENT_HISTORY_RANGE_SINCE_START
    assert payload["points"] == 2
    assert ehc.lease_and_stale_grace_for(ehc.BuildMarks(), payload) == (0.0, False, 0.0)


@pytest.mark.asyncio
async def test_live_since_start_falls_back_to_split_budget_when_no_post_start_rows(monkeypatch):
    from app.models.models import Event, OddsSnapshot, Sport

    now_utc = datetime.now(timezone.utc)
    kickoff = (now_utc - timedelta(minutes=20)).replace(second=0, microsecond=0)
    sport = Sport(id=1, key="basketball_nba", name="NBA")
    ev = Event(
        id=9502,
        sport_id=1,
        sport=sport,
        home_team_name="Lakers",
        away_team_name="Celtics",
        commence_time=kickoff,
        commence_time_source="espn",
        external_id="espn-9502",
        status="live",
        win_probability_sources={},
        box_score_data={},
    )
    pre_snaps = [
        OddsSnapshot(
            id=20 + i,
            event_id=9502,
            bookmaker="fanduel",
            captured_at=kickoff - timedelta(hours=3 - i),
            home_win_probability=0.50 + 0.02 * i,
            away_win_probability=0.50 - 0.02 * i,
        )
        for i in range(3)
    ]

    db, calls = _make_live_history_test_env(
        monkeypatch,
        event=ev,
        odds_pg_rows=[pre_snaps[-1]],
        wp_pg_rows=[],
        split_rows=pre_snaps,
    )
    payload = await events_route.get_event_odds_history(
        9502,
        hours=48,
        chart_range=events_route.EVENT_HISTORY_RANGE_SINCE_START,
        db=db,
        fresh=False,
    )
    assert len(calls["odds_pg"]) == 1
    assert len(calls["split"]) == 1
    split_kwargs = calls["split"][0][1]
    assert split_kwargs["split_at"] is not None
    assert split_kwargs["pre_window_extra"] is not None
    assert payload["pre_window_omitted"] is False
    assert payload["points"] == 3


@pytest.mark.asyncio
async def test_live_since_start_pushdown_skips_scheduled_future_and_fresh_true(monkeypatch):
    from app.models.models import Event, Sport

    now_utc = datetime.now(timezone.utc)
    sport = Sport(id=1, key="basketball_nba", name="NBA")
    ev_sched = Event(
        id=9503,
        sport_id=1,
        sport=sport,
        home_team_name="Knicks",
        away_team_name="Spurs",
        commence_time=(now_utc + timedelta(hours=2)).replace(second=0, microsecond=0),
        commence_time_source="espn",
        external_id="espn-9503",
        status="scheduled",
        win_probability_sources={},
        box_score_data={},
    )
    ev_live = Event(
        id=9504,
        sport_id=1,
        sport=sport,
        home_team_name="Bears",
        away_team_name="Packers",
        commence_time=(now_utc - timedelta(minutes=25)).replace(second=0, microsecond=0),
        commence_time_source="espn",
        external_id="espn-9504",
        status="live",
        win_probability_sources={},
        box_score_data={},
    )

    db_sched, calls_sched = _make_live_history_test_env(
        monkeypatch, event=ev_sched, odds_pg_rows=[], wp_pg_rows=[], split_rows=[]
    )
    await events_route.get_event_odds_history(
        9503,
        hours=48,
        chart_range=events_route.EVENT_HISTORY_RANGE_SINCE_START,
        db=db_sched,
        fresh=False,
    )
    assert calls_sched["odds_pg"] == []
    assert calls_sched["wp_pg"] == []
    assert len(calls_sched["split"]) == 1

    db_fresh, calls_fresh = _make_live_history_test_env(
        monkeypatch, event=ev_live, odds_pg_rows=[], wp_pg_rows=[], split_rows=[]
    )
    await events_route.get_event_odds_history(
        9504,
        hours=48,
        chart_range=events_route.EVENT_HISTORY_RANGE_SINCE_START,
        db=db_fresh,
        fresh=True,
    )
    assert calls_fresh["odds_pg"] == []
    assert calls_fresh["wp_pg"] == []
    assert len(calls_fresh["split"]) == 1


@pytest.mark.asyncio
async def test_live_since_start_respects_hours_cutoff_for_omission_and_refill(monkeypatch):
    """Checker #16718: old reading 120h pre-kickoff must not change 24h/48h omission or refill."""
    from app.models.models import Event, Sport, WinProbSnapshot
    from app.tasks import event_chart_backfill as ecb

    now_utc = datetime.now(timezone.utc)
    kickoff = (now_utc - timedelta(hours=2)).replace(second=0, microsecond=0)
    sport = Sport(id=1, key="basketball_nba", name="NBA")
    ev = Event(
        id=9505,
        sport_id=1,
        sport=sport,
        home_team_name="Heat",
        away_team_name="Knicks",
        commence_time=kickoff,
        commence_time_source="espn",
        external_id="espn-9505",
        status="live",
        win_probability_sources={},
        box_score_data={},
    )
    old_row = WinProbSnapshot(
        id=9000,
        event_id=9505,
        source="kalshi",
        captured_at=kickoff - timedelta(hours=120),
        home_win_probability=0.50,
        away_win_probability=0.50,
    )
    in_game_rows = [
        WinProbSnapshot(
            id=9001 + i,
            event_id=9505,
            source="kalshi",
            captured_at=kickoff + timedelta(minutes=i),
            home_win_probability=0.52,
            away_win_probability=0.48,
        )
        for i in range(1, 120)
    ]

    refill_seen: list[int] = []

    async def _stub_plan(db, event, *, served_points, allow_claim=True, prefetched_first_venue_market_at=None):
        refill_seen.append(served_points)
        return {"enqueue": served_points < ecb.THIN_MAX_EXPECTED_POINTS, "served_points": served_points}

    monkeypatch.setattr(ecb, "plan_on_demand_fill", _stub_plan)
    monkeypatch.setattr("app.tasks.backfill_event_chart_history.apply_async", lambda **kw: None)

    for hours, expect_omitted, expect_points in (
        (24, False, 119),
        (48, False, 119),
        (168, True, 120),
    ):
        cutoff_min_seen = []

        async def _spy_wp_pg(*args, min_captured_at=None, **kwargs):
            cutoff_min_seen.append(min_captured_at)
            rows = list(in_game_rows)
            if min_captured_at is None or old_row.captured_at >= min_captured_at:
                rows.insert(0, old_row)
            return rows

        async def _spy_eligible_count(db, event_id, *, before, end_cap=None, min_captured_at=None, limit, **kw):
            if min_captured_at is not None and min_captured_at >= before:
                return len(in_game_rows)
            if min_captured_at is not None and old_row.captured_at < min_captured_at:
                return len(in_game_rows)
            return len(in_game_rows) + (1 if old_row.captured_at < before else 0)

        db, _ = _make_live_history_test_env(
            monkeypatch, event=ev, odds_pg_rows=[], wp_pg_rows=[], split_rows=[]
        )
        monkeypatch.setattr(events_route, "_read_win_prob_since_start_pg", _spy_wp_pg)
        monkeypatch.setattr(events_route, "_count_eligible_venue_win_prob_pg", _spy_eligible_count)
        refill_seen.clear()
        payload = await events_route.get_event_odds_history(
            9505,
            hours=hours,
            chart_range=events_route.EVENT_HISTORY_RANGE_SINCE_START,
            db=db,
            fresh=False,
        )
        assert cutoff_min_seen and cutoff_min_seen[0] is not None
        assert payload["pre_window_omitted"] is expect_omitted, f"hours={hours}"
        assert refill_seen == [expect_points], f"hours={hours}: {refill_seen}"
        assert payload["on_demand_backfill"]["enqueue"] is (not expect_omitted)


def test_certain_since_start_venue_points_excludes_boundary_candles_and_estimates():
    wp_floor = NOW - timedelta(minutes=25)
    win_prob_history = {
        "kalshi": [
            # Boundary row strictly before wp_floor — excluded.
            {"timestamp": (wp_floor - timedelta(minutes=2)).isoformat(), "game_state": {}},
            # Candle inside >= wp_floor — could be dropped by hidden pre-floor live reading.
            {
                "timestamp": (wp_floor + timedelta(minutes=1)).isoformat(),
                "game_state": {"poll_type": "history_backfill", "backfill_source": "kalshi_candlesticks"},
            },
            # Estimated-time backfill row inside >= wp_floor — excluded.
            {
                "timestamp": (wp_floor + timedelta(minutes=2)).isoformat(),
                "game_state": {"backfilled": True, "seconds_left": 120},
            },
            # Genuine observations (plain and observed span) at/after wp_floor — counted.
            {"timestamp": wp_floor.isoformat(), "game_state": {}},
            {"timestamp": (wp_floor + timedelta(minutes=5)).isoformat(), "game_state": {}},
        ],
        "polymarket": [
            {"timestamp": (wp_floor + timedelta(minutes=10)).isoformat(), "game_state": {}},
        ],
        # Non-venue series ignored.
        "espn": [
            {"timestamp": (wp_floor + timedelta(minutes=10)).isoformat(), "game_state": {}},
        ],
    }
    assert events_route._certain_since_start_venue_points(win_prob_history, wp_floor) == 3
