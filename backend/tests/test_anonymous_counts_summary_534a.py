"""Tests for 534: A — GET /api/telemetry/anonymous-counts/summary and allowlist (#14106).

Verifies:
- Planting count rows (through POST /api/telemetry/anonymous-counts and table rows)
  and reading them back via GET /api/telemetry/anonymous-counts/summary with ADMIN_TOKEN
- Only aggregate columns (day, app_version, event, count) are returned
- Missing or invalid admin credentials are refused (403) before touching DB
- `days` query parameter bounds (1..365, default 30) and 500-row cap enforcement
- `tools/admin/readonly_allowlist.json` includes /api/telemetry/anonymous-counts/summary
"""

from __future__ import annotations

from datetime import date, timedelta
import importlib.util
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.main import app
from app.models.models import AnonymousInstallCount
from app.routes.telemetry import MAX_ANONYMOUS_SUMMARY_ROWS
from app.services import get_db, get_db_rw

INGEST = "/api/telemetry/anonymous-counts"
SUMMARY = "/api/telemetry/anonymous-counts/summary"
ADMIN_SECRET = "test-admin-secret-534a"
FIXED_TODAY = date(2026, 6, 15)

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ADMIN = REPO_ROOT / "tools" / "admin"


def _load_readonly_read():
    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_534a", TOOLS_ADMIN / "readonly_read.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _SqliteResult:
    """Minimal AsyncSession result shim supporting scalar(), rowcount, and mappings()."""

    def __init__(self, cursor: sqlite3.Cursor):
        self.rowcount = cursor.rowcount
        self._columns = (
            [desc[0] for desc in cursor.description]
            if cursor.description is not None
            else []
        )
        self._rows = cursor.fetchall() if cursor.description is not None else []

    def scalar(self):
        return self._rows[0][0] if self._rows else None

    def mappings(self):
        return [dict(zip(self._columns, row)) for row in self._rows]


class _SqliteAsyncSession:
    """In-memory sqlite3 session executing the route's compiled SQL statements."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self.execute_count = 0

    async def execute(self, statement, params=None):
        self.execute_count += 1
        sql_str = statement.text if hasattr(statement, "text") else str(statement)
        bound = {
            k: (v.isoformat() if isinstance(v, date) else v)
            for k, v in (params or {}).items()
        }
        cur = self._conn.execute(sql_str, bound)
        return _SqliteResult(cur)

    async def commit(self):
        self._conn.commit()

    async def rollback(self):
        self._conn.rollback()


@pytest_asyncio.fixture
async def sqlite_client_and_db(monkeypatch):
    conn = sqlite3.connect(":memory:")
    ddl = str(
        CreateTable(AnonymousInstallCount.__table__).compile(
            dialect=postgresql.dialect()
        )
    )
    conn.execute(ddl)
    conn.commit()

    session = _SqliteAsyncSession(conn)

    async def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_db_rw] = _override_get_db
    monkeypatch.setattr("app.routes.telemetry._utc_today", lambda: FIXED_TODAY)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_SECRET)

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client, conn, session

    app.dependency_overrides.clear()
    conn.close()


@pytest.mark.asyncio
async def test_plant_and_read_back_anonymous_counts_with_admin_secret(
    sqlite_client_and_db,
):
    client, conn, _ = sqlite_client_and_db

    # Plant current-day counts via the real ingest route.
    for _ in range(2):
        r1 = await client.post(
            INGEST,
            json={
                "event": "first_open",
                "app_version": "1.0.8",
                "day": FIXED_TODAY.isoformat(),
            },
        )
        assert r1.status_code == 202
    r2 = await client.post(
        INGEST,
        json={
            "event": "first_run_finished",
            "app_version": "1.0.8",
            "day": FIXED_TODAY.isoformat(),
        },
    )
    assert r2.status_code == 202

    # Plant one in-window older row and one outside the default 30-day window.
    within_30 = (FIXED_TODAY - timedelta(days=29)).isoformat()
    outside_30 = (FIXED_TODAY - timedelta(days=30)).isoformat()
    conn.execute(
        "INSERT INTO anonymous_install_counts (day, app_version, event, count) VALUES (?, ?, ?, ?)",
        (within_30, "1.0.7", "previous_session_crashed", 4),
    )
    conn.execute(
        "INSERT INTO anonymous_install_counts (day, app_version, event, count) VALUES (?, ?, ?, ?)",
        (outside_30, "1.0.6", "first_open", 9),
    )
    conn.commit()

    resp = await client.get(
        SUMMARY,
        headers={"Authorization": f"Bearer {ADMIN_SECRET}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 30
    assert body["cutoff_day"] == within_30
    assert body["row_count"] == 3
    assert body["truncated"] is False
    assert body["rows"] == [
        {
            "day": within_30,
            "app_version": "1.0.7",
            "event": "previous_session_crashed",
            "count": 4,
        },
        {
            "day": FIXED_TODAY.isoformat(),
            "app_version": "1.0.8",
            "event": "first_open",
            "count": 2,
        },
        {
            "day": FIXED_TODAY.isoformat(),
            "app_version": "1.0.8",
            "event": "first_run_finished",
            "count": 1,
        },
    ]
    for row in body["rows"]:
        assert set(row.keys()) == {"day", "app_version", "event", "count"}

    # days=1 narrows to today only; days=31 includes day-30 row.
    resp_today = await client.get(
        SUMMARY,
        params={"days": 1},
        headers={"Authorization": f"Bearer {ADMIN_SECRET}"},
    )
    assert resp_today.status_code == 200
    assert [r["day"] for r in resp_today.json()["rows"]] == [
        FIXED_TODAY.isoformat(),
        FIXED_TODAY.isoformat(),
    ]

    resp_31 = await client.get(
        SUMMARY,
        params={"days": 31},
        headers={"Authorization": f"Bearer {ADMIN_SECRET}"},
    )
    assert resp_31.status_code == 200
    assert resp_31.json()["row_count"] == 4
    assert resp_31.json()["rows"][0]["app_version"] == "1.0.6"


@pytest.mark.asyncio
async def test_summary_refuses_missing_or_invalid_admin_secret(
    sqlite_client_and_db,
):
    client, conn, session = sqlite_client_and_db
    conn.execute(
        "INSERT INTO anonymous_install_counts (day, app_version, event, count) VALUES (?, ?, ?, ?)",
        (FIXED_TODAY.isoformat(), "1.0.8", "first_open", 1),
    )
    conn.commit()

    r_missing = await client.get(SUMMARY)
    assert r_missing.status_code == 403

    r_wrong_bearer = await client.get(
        SUMMARY,
        headers={"Authorization": "Bearer wrong-secret"},
    )
    assert r_wrong_bearer.status_code == 403

    r_wrong_query = await client.get(SUMMARY, params={"secret": "wrong-secret"})
    assert r_wrong_query.status_code == 403

    # Must refuse before running any SQL statement.
    assert session.execute_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_days", [0, -1, 366])
async def test_summary_rejects_out_of_range_days(sqlite_client_and_db, bad_days):
    client, _, session = sqlite_client_and_db
    resp = await client.get(
        SUMMARY,
        params={"days": bad_days},
        headers={"Authorization": f"Bearer {ADMIN_SECRET}"},
    )
    assert resp.status_code == 422
    assert session.execute_count == 0


@pytest.mark.asyncio
async def test_summary_caps_output_at_500_rows(sqlite_client_and_db):
    client, conn, _ = sqlite_client_and_db
    # Seed 505 distinct (day, app_version, event) rows within 365 days.
    for idx in range(505):
        day_str = (FIXED_TODAY - timedelta(days=idx // 3)).isoformat()
        event = ("first_open", "first_run_finished", "previous_session_crashed")[
            idx % 3
        ]
        conn.execute(
            "INSERT INTO anonymous_install_counts (day, app_version, event, count) VALUES (?, ?, ?, ?)",
            (day_str, "1.0.8", event, idx + 1),
        )
    conn.commit()

    resp = await client.get(
        SUMMARY,
        params={"days": 365},
        headers={"Authorization": f"Bearer {ADMIN_SECRET}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["row_count"] == MAX_ANONYMOUS_SUMMARY_ROWS == 500
    assert len(body["rows"]) == 500
    assert body["truncated"] is True


def test_readonly_allowlist_permits_anonymous_counts_summary_get():
    rr = _load_readonly_read()
    path, query = rr.validate_request("/api/telemetry/anonymous-counts/summary?days=7")
    assert path == SUMMARY
    assert query == "days=7"

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request("/api/telemetry/anonymous-counts/summary", method="POST")

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request("/api/telemetry/anonymous-counts/summary?secret=leak")
