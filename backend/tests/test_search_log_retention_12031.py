"""#12031 — 90-day retention and daily aggregation for search_query_logs."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


from app.models.models import Base, SearchQueryLog  # noqa: E402
from app.tasks import search_query_retention  # noqa: E402
from app.utils.task_verdict import COMPLETE, PARTIAL, UNKNOWN, verdict_for  # noqa: E402

NOW = datetime(2025, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_test_clock(monkeypatch):
    monkeypatch.setattr("datetime.datetime", datetime, raising=False)  # noqa: ERA001 — pin for #12252/#14091


def _make_engine():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _connect(conn, _record):
        conn.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    return engine


class _AsyncShim:
    def __init__(self, s: Session):
        self._s = s

    def add(self, obj):
        self._s.add(obj)

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def commit(self):
        self._s.commit()

    @asynccontextmanager
    async def begin_nested(self):
        with self._s.begin_nested():
            yield


def _seed(engine):
    old_day = NOW - timedelta(days=95)
    recent_day = NOW - timedelta(days=10)
    with Session(engine) as s:
        s.add_all(
            [
                SearchQueryLog(
                    id=1,
                    user_id=42,
                    session_id="sess-a",
                    query="Celtics",
                    result_count=3,
                    top_result_id=10,
                    origin="user",
                    created_at=old_day,
                ),
                SearchQueryLog(
                    id=2,
                    user_id=None,
                    session_id="sess-b",
                    query="celtics",
                    result_count=0,
                    top_result_id=None,
                    origin="user",
                    created_at=old_day + timedelta(hours=2),
                ),
                SearchQueryLog(
                    id=3,
                    user_id=7,
                    session_id="sess-c",
                    query="Jokic",
                    result_count=5,
                    top_result_id=20,
                    origin="user",
                    created_at=recent_day,
                ),
            ]
        )
        s.commit()


def _patch_session(monkeypatch, engine):
    @asynccontextmanager
    async def _ctx():
        with Session(engine) as s:
            yield _AsyncShim(s)

    monkeypatch.setattr(search_query_retention, "get_task_session", _ctx)


def test_dry_run_counts_old_rows_without_deleting(monkeypatch):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)

    res = asyncio.run(
        search_query_retention._enforce_search_log_retention(dry_run=True, now=NOW)
    )
    assert res["terminal"] == "complete"
    assert res["eligible_rows"] == 2
    assert res["eligible_days"] == 1
    assert res["deleted_rows"] == 0

    with Session(engine) as s:
        assert len(s.execute(select(SearchQueryLog)).scalars().all()) == 3


def test_delete_refused_until_env_flag_enabled(monkeypatch):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)
    monkeypatch.delenv(search_query_retention.SEARCH_LOG_RETENTION_ENV, raising=False)

    res = asyncio.run(
        search_query_retention._enforce_search_log_retention(dry_run=False, now=NOW)
    )
    assert res["terminal"] == "skipped"
    assert res["deleted_rows"] == 0
    assert verdict_for("enforce_search_log_retention", res).verdict == UNKNOWN

    with Session(engine) as s:
        assert len(s.execute(select(SearchQueryLog)).scalars().all()) == 3


def test_enabled_run_aggregates_and_deletes_only_over_90d_idempotently(monkeypatch):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)
    monkeypatch.setenv(search_query_retention.SEARCH_LOG_RETENTION_ENV, "1")

    res = asyncio.run(
        search_query_retention._enforce_search_log_retention(dry_run=False, now=NOW)
    )
    assert res["terminal"] == "complete"
    assert res["deleted_rows"] == 2
    assert res["aggregated_days"] == 1
    assert res["aggregate_rows_written"] == 1
    assert verdict_for("enforce_search_log_retention", res).verdict == COMPLETE

    with Session(engine) as s:
        rows = s.execute(select(SearchQueryLog).order_by(SearchQueryLog.id.asc())).scalars().all()
        assert len(rows) == 2
        recent, agg = rows[0], rows[1]
        assert recent.query == "Jokic"
        assert agg.origin == search_query_retention.SEARCH_LOG_AGGREGATE_ORIGIN
        assert agg.user_id is None
        assert agg.session_id is None
        assert agg.top_result_kind == "aggregate"
        assert agg.result_count == 2
        assert "total=2:zero=1:distinct=1" in agg.query
        assert "Celtics" not in agg.query

    # Repeat run finds no remaining raw >90d rows.
    again = asyncio.run(
        search_query_retention._enforce_search_log_retention(dry_run=False, now=NOW)
    )
    assert again["terminal"] == "no_work"
    assert again["deleted_rows"] == 0
    assert verdict_for("enforce_search_log_retention", again).verdict == UNKNOWN


def test_celery_task_unscheduled_with_limits_and_partial_verdict():
    from app.tasks import celery_app, enforce_search_log_retention

    assert enforce_search_log_retention.soft_time_limit == 180
    assert enforce_search_log_retention.time_limit == 210
    scheduled = {
        entry.get("task")
        for entry in (celery_app.conf.beat_schedule or {}).values()
    }
    assert "app.tasks.enforce_search_log_retention" not in scheduled
    assert verdict_for(
        "enforce_search_log_retention",
        {"terminal": "partial", "deleted_rows": 5},
    ).verdict == PARTIAL
