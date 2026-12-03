"""#12031 — 90-day retention and daily aggregation for search_query_logs."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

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


def test_env_flag_cannot_trigger_deletion_on_default_or_scheduled_task(monkeypatch):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)
    monkeypatch.setenv("SEARCH_LOG_RETENTION_ENABLED", "1")

    res = asyncio.run(
        search_query_retention._enforce_search_log_retention(now=NOW)
    )
    assert res["dry_run"] is True
    assert res["terminal"] == "complete"
    assert res["eligible_rows"] == 2
    assert res["deleted_rows"] == 0
    assert verdict_for("enforce_search_log_retention", res).verdict == COMPLETE

    with Session(engine) as s:
        assert len(s.execute(select(SearchQueryLog)).scalars().all()) == 3


def test_explicit_apply_aggregates_and_deletes_only_over_90d_idempotently(monkeypatch):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)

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


def test_celery_task_scheduled_daily_dry_run_only_with_limits_and_partial_verdict(monkeypatch):
    from types import SimpleNamespace
    from app.tasks import celery_app, enforce_search_log_retention

    assert enforce_search_log_retention.soft_time_limit == 180
    assert enforce_search_log_retention.time_limit == 210
    entry = (celery_app.conf.beat_schedule or {}).get("enforce-search-log-retention-daily")
    assert entry is not None
    assert entry["task"] == "app.tasks.enforce_search_log_retention"
    assert entry["kwargs"] == {"retention_days": 90, "max_days": 14}
    assert verdict_for(
        "enforce_search_log_retention",
        {"terminal": "partial", "deleted_rows": 5},
    ).verdict == PARTIAL

    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)
    monkeypatch.setenv("SEARCH_LOG_RETENTION_ENABLED", "1")
    monkeypatch.setattr("app.tasks._tracked_run", lambda _name, coro: asyncio.run(coro))
    # Bound scheduled Celery entry point cannot delete regardless of env vars.
    task_res = enforce_search_log_retention.run(retention_days=90, max_days=14)
    assert task_res["dry_run"] is True
    assert task_res["deleted_rows"] == 0
    with Session(engine) as s:
        assert len(s.execute(select(SearchQueryLog)).scalars().all()) == 3
    _ = SimpleNamespace


def test_default_beat_invocation_logs_dry_run(monkeypatch, caplog):
    engine = _make_engine()
    _seed(engine)
    _patch_session(monkeypatch, engine)

    with caplog.at_level("INFO", logger=search_query_retention.logger.name):
        dry = asyncio.run(search_query_retention._enforce_search_log_retention(now=NOW))

    assert dry["dry_run"] is True
    assert dry["terminal"] == "complete"
    assert dry["eligible_rows"] == 2
    assert dry["eligible_days"] == 1
    assert dry["deleted_rows"] == 0
    assert "eligible_rows=2 eligible_days=1" in caplog.text

    with Session(engine) as s:
        assert len(s.execute(select(SearchQueryLog)).scalars().all()) == 3


def test_admin_recent_search_queries_excludes_aggregate_rows(monkeypatch):
    from types import SimpleNamespace
    from app.routes.admin_engagement import list_recent_search_queries

    engine = _make_engine()
    recent_ts = datetime.now(timezone.utc) - timedelta(minutes=5)
    with Session(engine) as s:
        s.add_all(
            [
                SearchQueryLog(
                    id=1,
                    user_id=None,
                    session_id=None,
                    query="__agg__:2025-01-01:user:total=10:zero=2:distinct=8",
                    result_count=0,
                    top_result_id=None,
                    origin=search_query_retention.SEARCH_LOG_AGGREGATE_ORIGIN,
                    top_result_kind="aggregate",
                    created_at=recent_ts,
                ),
                SearchQueryLog(
                    id=2,
                    user_id=7,
                    session_id="sess-1",
                    query="Celtics",
                    result_count=3,
                    top_result_id=10,
                    origin="user",
                    created_at=recent_ts,
                ),
            ]
        )
        s.commit()

    monkeypatch.setattr("app.routes.admin_engagement._check_admin_secret", lambda *_a, **_k: True)
    req = SimpleNamespace(headers={}, method="GET", url=SimpleNamespace(path="/api/admin/search-log/recent", query=""))
    with Session(engine) as s:
        res = asyncio.run(list_recent_search_queries(req, secret=None, limit=50, zero_only=False, db=_AsyncShim(s)))
    assert res["count"] == 1
    assert res["total_24h"] == 1
    assert res["zero_result_24h"] == 0
    assert [q["query"] for q in res["queries"]] == ["Celtics"]


def test_bounded_select_only_reads_oldest_max_days_without_loading_later_days(monkeypatch):
    engine = _make_engine()
    base_old = NOW - timedelta(days=120)
    with Session(engine) as s:
        for idx in range(16):
            label = f"never-loaded-day{idx}" if idx >= 14 else f"query-day{idx}"
            s.add(
                SearchQueryLog(
                    id=idx + 1,
                    user_id=None,
                    session_id=f"s-{idx}",
                    query=label,
                    result_count=1,
                    top_result_id=None,
                    origin="user",
                    created_at=base_old + timedelta(days=idx),
                )
            )
        s.commit()

    loaded_values: list[str] = []

    @asynccontextmanager
    async def _ctx():
        with Session(engine) as s:
            orig_exec = s.execute

            def _tracked(stmt, *a, **kw):
                res = orig_exec(stmt, *a, **kw)
                # Inspect columns returned on any raw-row query without draining non-tuple scalars.
                sql = str(stmt)
                if "search_query_logs.query" in sql:
                    rows = res.all()
                    for r in rows:
                        loaded_values.append(str(r[1]))
                    # Re-execute cleanly so caller receives unread cursor.
                    return orig_exec(stmt, *a, **kw)
                return res

            s.execute = _tracked  # type: ignore[method-assign]
            yield _AsyncShim(s)

    monkeypatch.setattr(search_query_retention, "get_task_session", _ctx)

    res = asyncio.run(
        search_query_retention._enforce_search_log_retention(dry_run=False, max_days=14, now=NOW)
    )
    assert res["terminal"] == "partial"
    assert res["reason"] == "max_days_cap_reached"
    assert res["aggregated_days"] == 14
    assert res["deleted_rows"] == 14
    assert "never-loaded-day14" not in loaded_values
    assert "never-loaded-day15" not in loaded_values

    with Session(engine) as s:
        remaining = {
            r.query
            for r in s.execute(select(SearchQueryLog)).scalars().all()
            if r.origin != search_query_retention.SEARCH_LOG_AGGREGATE_ORIGIN
        }
    assert remaining == {"never-loaded-day14", "never-loaded-day15"}
