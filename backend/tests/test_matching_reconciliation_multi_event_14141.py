"""#14141 (Cut #2): verify uq_futures_source_external in pg_catalog instead of scanning open rows."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.tasks  # noqa: F401 — ensure package init does not shadow module binding
import app.tasks.matching_reconciliation as mrec


def _pg_createdb_available() -> bool:
    return shutil.which("psql") is not None and shutil.which("createdb") is not None


class _RecordingSession:
    """Mock session with no SQLAlchemy bind (mirrors unit tests)."""

    def __init__(self, rows):
        self.rows = rows
        self.queries: list[str] = []

    async def execute(self, stmt, params=None):
        self.queries.append(str(stmt))

        class _R:
            def __init__(self, rows):
                self._rows = rows

            def all(self):
                return self._rows

            def first(self):
                return self._rows[0] if self._rows else None

        return _R(self.rows)


def test_non_pg_session_falls_back_to_open_scoped_scan():
    session = _RecordingSession([])
    out = asyncio.run(mrec.check_market_multi_event(session))
    assert out["red"] is False and out["count"] == 0
    assert len(session.queries) == 1
    assert "FROM futures_markets" in session.queries[0]
    assert "status = 'open'" in session.queries[0]


def test_non_pg_session_still_reports_collision():
    session = _RecordingSession([("kalshi", "KX-1", 2)])
    out = asyncio.run(mrec.check_market_multi_event(session))
    assert out["red"] is True and out["count"] == 1
    assert out["rows"] == [{"source": "kalshi", "external_id": "KX-1", "events": 2}]


@pytest.mark.asyncio
async def test_pg_catalog_proof_skips_scan_and_guards_negative_shapes():
    if not _pg_createdb_available():
        pytest.skip("psql/createdb not available")

    db_name = f"bl14141_mrec_{uuid.uuid4().hex[:10]}"
    try:
        res = subprocess.run(["createdb", db_name], capture_output=True, text=True)
        if res.returncode != 0:
            pytest.skip(f"createdb unavailable: {res.stderr.strip()}")
    except OSError as exc:
        pytest.skip(f"createdb error: {exc}")

    engine = create_async_engine(f"postgresql+asyncpg:///{db_name}")
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(
                """
                CREATE TABLE futures_markets (
                    id integer PRIMARY KEY,
                    source varchar(50) NOT NULL,
                    external_id varchar(200) NOT NULL,
                    event_id integer,
                    status varchar(20) NOT NULL,
                    CONSTRAINT uq_futures_source_external UNIQUE (source, external_id)
                )
                """
            ))
            await conn.execute(text(
                "INSERT INTO futures_markets VALUES (1, 'kalshi', 'M-1', 10, 'open')"
            ))

        # 1. Valid non-partial 2-col unique index -> index proof succeeds without scanning futures_markets
        executed: list[str] = []

        async with Session() as session:
            orig_exec = session.execute

            async def wrapped(stmt, *args, **kwargs):
                executed.append(str(stmt))
                return await orig_exec(stmt, *args, **kwargs)

            session.execute = wrapped
            out = await mrec.check_market_multi_event(session)
        assert out["red"] is False and out["count"] == 0
        assert len(executed) == 1
        assert "pg_index" in executed[0]
        assert not any("GROUP BY" in q for q in executed)

        # 2. Drop unique constraint + insert duplicate open market on two events -> falls back & flags RED
        async with engine.begin() as conn:
            await conn.execute(text(
                "ALTER TABLE futures_markets DROP CONSTRAINT uq_futures_source_external"
            ))
            await conn.execute(text(
                "INSERT INTO futures_markets VALUES (2, 'kalshi', 'M-1', 20, 'open')"
            ))

        async with Session() as session:
            assert await mrec._has_valid_source_external_unique_index(session) is False
            out = await mrec.check_market_multi_event(session)
        assert out["red"] is True and out["count"] == 1
        assert out["rows"] == [{"source": "kalshi", "external_id": "M-1", "events": 2}]

        # 3. Negative catalog guards: delete dup row and test partial / 3-col / expression unique indexes
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM futures_markets WHERE id = 2"))
            await conn.execute(text(
                "CREATE UNIQUE INDEX ix_partial_test ON futures_markets (source, external_id) "
                "WHERE status = 'open'"
            ))
        async with Session() as session:
            assert await mrec._has_valid_source_external_unique_index(session) is False

        async with engine.begin() as conn:
            await conn.execute(text("DROP INDEX ix_partial_test"))
            await conn.execute(text(
                "CREATE UNIQUE INDEX ix_3col_test ON futures_markets (source, external_id, id)"
            ))
        async with Session() as session:
            assert await mrec._has_valid_source_external_unique_index(session) is False

        async with engine.begin() as conn:
            await conn.execute(text("DROP INDEX ix_3col_test"))
            await conn.execute(text(
                "CREATE UNIQUE INDEX ix_expr_test ON futures_markets (lower(source), external_id)"
            ))
        async with Session() as session:
            assert await mrec._has_valid_source_external_unique_index(session) is False
    finally:
        await engine.dispose()
        subprocess.run(["dropdb", "--if-exists", db_name], capture_output=True)
