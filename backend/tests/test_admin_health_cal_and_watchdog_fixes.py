"""Regression tests for calibration_prices deadline bounding and #16638 watchdog clock evidence."""

from __future__ import annotations

import ast
import importlib
import os
import re
import shutil
import subprocess
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from app.tasks.data_quality_watchdog import CHECKS

bw = importlib.import_module("app.tasks.backfill_winners")


class QueryCanceledError(Exception):
    """Stands in for asyncpg/psycopg QueryCanceledError."""


class _FakeMappings:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _FakeResult:
    def __init__(self, *, rowcount: int = 0, mapping_row: dict | None = None):
        self.rowcount = rowcount
        self._mapping_row = mapping_row or {"scanned": 0, "updated": 0, "max_id": 0}

    def mappings(self):
        return _FakeMappings(self._mapping_row)


class _RecordingSession:
    """In-memory session recording executed SQL and injecting faults by substring."""

    def __init__(self, *, fail_on: dict[str, Exception] | None = None, rowcounts: dict[str, int] | None = None):
        self.fail_on = dict(fail_on or {})
        self.rowcounts = dict(rowcounts or {})
        self.statements: list[str] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        for marker, exc in self.fail_on.items():
            if marker in sql:
                raise exc
        for marker, rc in self.rowcounts.items():
            if marker in sql:
                return _FakeResult(rowcount=rc)
        return _FakeResult(rowcount=0)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def _fake_session_cm(session: _RecordingSession):
    @asynccontextmanager
    async def _cm():
        yield session

    return _cm


def _timeout_values_ms(statements: list[str]) -> list[int]:
    out = []
    for sql in statements:
        m = re.search(r"SET LOCAL statement_timeout\s*=\s*(\d+)", sql)
        if m:
            out.append(int(m.group(1)))
    return out


class TestComputeCalibrationPricesBounds:
    @pytest.mark.asyncio
    async def test_part_c_runs_bounded_and_contains_statement_timeout(self):
        session = _RecordingSession(
            fail_on={"WITH stuck AS": QueryCanceledError("canceling statement due to statement timeout")}
        )
        with patch.object(bw, "get_task_session", _fake_session_cm(session)):
            stats = await bw._compute_calibration_prices()

        assert stats["terminal"] == "partial"
        assert stats["errors"] == []
        assert stats["stopped_at"] == "part_c"
        assert "part_c" in stats.get("timed_out_parts", [])
        assert session.rollbacks >= 1
        # A statement_timeout must have been armed right before Part C.
        part_c_idx = next(i for i, s in enumerate(session.statements) if "WITH stuck AS" in s)
        assert part_c_idx > 0
        assert "SET LOCAL statement_timeout" in session.statements[part_c_idx - 1]

    @pytest.mark.asyncio
    async def test_part_c_propagates_non_timeout_errors(self):
        session = _RecordingSession(
            fail_on={"WITH stuck AS": RuntimeError("syntax error at or near WITH")}
        )
        with patch.object(bw, "get_task_session", _fake_session_cm(session)):
            stats = await bw._compute_calibration_prices()

        assert stats["terminal"] == "failed"
        assert any("syntax error" in err for err in stats["errors"])
        assert "part_c" not in stats.get("timed_out_parts", [])

    @pytest.mark.asyncio
    async def test_reset_a2_runs_bounded_with_reserve_leaving_slice_for_part_a2(self):
        session = _RecordingSession(
            fail_on={"WITH targets AS": QueryCanceledError("statement timeout")}
        )
        with patch.object(bw, "get_task_session", _fake_session_cm(session)):
            stats = await bw._compute_calibration_prices(deadline=time.monotonic() + 200.0)

        assert stats["terminal"] == "partial"
        assert stats["errors"] == []
        assert stats["stopped_at"] == "reset_a2"
        assert "reset_a2" in stats.get("timed_out_parts", [])
        # reset_a2 must have been preceded by a SET LOCAL statement_timeout leaving the 150s reserve.
        reset_idx = next(i for i, s in enumerate(session.statements) if "WITH targets AS" in s)
        timeout_ms = _timeout_values_ms([session.statements[reset_idx - 1]])[0]
        assert timeout_ms <= 55_000, f"expected reset_a2 to leave ~150s reserve, got {timeout_ms}ms"
        # Part A2 refill still ran after reset_a2 timed out.
        assert any("LEFT JOIN LATERAL" in s and "fm.commence_time" in s or "nc.commence_time" in s for s in session.statements)

    @pytest.mark.asyncio
    async def test_datagolf_direct_timeout_is_contained_and_does_not_abort(self):
        session = _RecordingSession(
            fail_on={"fm.source = 'datagolf'": QueryCanceledError("statement timeout")}
        )
        with patch.object(bw, "get_task_session", _fake_session_cm(session)):
            stats = await bw._compute_calibration_prices()

        assert stats["errors"] == []
        assert stats["datagolf_direct"] == 0
        assert "datagolf_direct" in stats.get("timed_out_parts", [])
        assert stats["terminal"] == "partial"
        # Later Part B / C still executed cleanly.
        assert any("WITH stuck AS" in s for s in session.statements)

    @pytest.mark.asyncio
    async def test_expired_caller_deadline_runs_zero_updates_and_no_5s_tail_query(self):
        session = _RecordingSession()
        with patch.object(bw, "get_task_session", _fake_session_cm(session)):
            stats = await bw._compute_calibration_prices(deadline=time.monotonic() - 1.0)

        assert stats["terminal"] == "partial"
        assert stats["errors"] == []
        assert stats["stopped_at"] == "part_a"
        assert not any("UPDATE futures_outcomes" in s for s in session.statements)
        assert not _timeout_values_ms(session.statements)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "elapsed_before_reset_s,expected_timeout_ms,expect_reset_ran",
        [
            (0.0, 50_000, True),   # 200s left -> 50s allowed above 150s reserve
            (48.0, 2_000, True),   # 152s left -> capped to 2s (never 5s floor!)
            (50.0, None, False),   # 150s left -> skipped cleanly
        ],
    )
    async def test_reset_a2_never_spends_into_150s_refill_reserve(
        self, elapsed_before_reset_s: float, expected_timeout_ms: int | None, expect_reset_ran: bool
    ):
        """#16638 Coordinator #8139843135 / reserve test: 200s -> 48s elapsed -> 152s left."""
        base = 1000.0
        state = {"now": base}

        class _ReserveSession(_RecordingSession):
            async def execute(self, statement, params=None):
                sql = str(statement)
                if "fm.source = 'datagolf'" in sql:
                    state["now"] = base + elapsed_before_reset_s
                    return _FakeResult(rowcount=0)
                if "WITH targets AS" in sql:
                    # Record statement then simulate hitting the armed timeout.
                    self.statements.append(sql)
                    raise QueryCanceledError("statement timeout")
                return await super().execute(statement, params)

        session = _ReserveSession()
        with patch.object(bw, "get_task_session", _fake_session_cm(session)), patch(
            "time.monotonic", side_effect=lambda: state["now"]
        ):
            stats = await bw._compute_calibration_prices(deadline=base + 200.0)

        reset_indices = [i for i, s in enumerate(session.statements) if "WITH targets AS" in s]
        if expect_reset_ran:
            assert reset_indices, "expected reset_a2 to run when remaining > 150s"
            timeout_ms = _timeout_values_ms([session.statements[reset_indices[0] - 1]])[0]
            assert timeout_ms == expected_timeout_ms
            # Simulated timeout consumes at most timeout_ms, leaving >= 150s for refill.
            remaining_after_timeout = (base + 200.0) - (state["now"] + timeout_ms / 1000.0)
            assert remaining_after_timeout >= 150.0
            assert "reset_a2" in stats.get("timed_out_parts", [])
        else:
            assert not reset_indices, "expected reset_a2 to skip when remaining <= 150s"
            assert "reset_a2" not in stats.get("timed_out_parts", [])

    @pytest.mark.asyncio
    async def test_ordinary_path_with_2s_left_skips_instead_of_5s_tail_timeout(self):
        """#16638: with 2s remaining (< 10s ordinary reserve), issue no 5_000 ms timeout."""
        base = 2000.0
        session = _RecordingSession()
        with patch.object(bw, "get_task_session", _fake_session_cm(session)), patch(
            "time.monotonic", return_value=base
        ):
            stats = await bw._compute_calibration_prices(deadline=base + 2.0)

        assert stats["terminal"] == "partial"
        assert stats["errors"] == []
        assert not _timeout_values_ms(session.statements)
        assert not any("UPDATE futures_outcomes" in s for s in session.statements)

    @pytest.mark.asyncio
    async def test_part_d_skipped_when_budget_exhausted_mid_run(self):
        # Advance monotonic clock by 600s once Part C runs so Part D sees remaining <= 0.
        base = 1000.0
        state = {"now": base}

        def _fake_monotonic():
            return state["now"]

        class _ClockAdvancingSession(_RecordingSession):
            async def execute(self, statement, params=None):
                sql = str(statement)
                if "WITH stuck AS" in sql:
                    state["now"] = base + 600.0
                    return _FakeResult(rowcount=0)
                return await super().execute(statement, params)

        session = _ClockAdvancingSession()
        with patch.object(bw, "get_task_session", _fake_session_cm(session)), patch(
            "time.monotonic", side_effect=_fake_monotonic
        ):
            stats = await bw._compute_calibration_prices()

        assert stats["terminal"] == "partial"
        assert stats["errors"] == []
        assert stats["stopped_at"] == "part_d"
        assert not any("fo.opening_probability >= 0.95" in s and "WHERE fo.market_id = fm.id" in s for s in session.statements)

    def test_backfill_all_winners_passes_deadline_to_compute_calibration_prices(self):
        src = Path(bw.__file__).read_text()
        tree = ast.parse(src)
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_compute_calibration_prices"
        ]
        assert calls, "expected _compute_calibration_prices call in backfill_winners.py"
        assert any(any(kw.arg == "deadline" for kw in call.keywords) for call in calls), (
            "_backfill_all_winners must pass deadline= to _compute_calibration_prices"
        )


class TestCalibrationPublishAgeWatchdog16638:
    @staticmethod
    def _check() -> dict:
        return next(c for c in CHECKS if c["name"] == "calibration_publish_age")

    def test_message_matches_49h_daily_threshold(self):
        check = self._check()
        assert check["threshold"] == 49
        assert "49 hours" in check["message"]
        assert "2 daily beats" in check["message"]
        assert "over 2 hours" not in check["message"]

    def test_context_query_includes_both_snapshot_and_ledger_clocks(self):
        ctx = self._check()["context_query"]
        assert "clock:calibration:main" in ctx
        assert "clock:phase_ledger" in ctx
        assert "artifact_generation" in ctx
        assert "generated_at" in ctx
        # Existing contracts preserved.
        assert "calibration:main:phase_ledger" in ctx
        assert "jsonb_array_elements" in ctx
        assert "jsonb_each" in ctx
        assert "'stages'" in ctx
        assert "'complete'" in ctx
        assert "NOT IN" in ctx
        assert "ORDER BY ord, cost DESC" in ctx

    def test_context_query_executes_on_local_postgres(self):
        if not shutil.which("psql") or not shutil.which("createdb") or not shutil.which("dropdb"):
            pytest.skip("PostgreSQL CLI tools unavailable")
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("PG") and k != "DATABASE_URL"
        }
        env["PGHOST"] = "127.0.0.1"
        env["PGPORT"] = "5432"
        ready = subprocess.run(["pg_isready", "-h", "127.0.0.1", "-p", "5432"], env=env, capture_output=True)
        if ready.returncode != 0:
            pytest.skip("local PostgreSQL not running on 127.0.0.1:5432")

        db_name = f"tmp_cal_wd_{uuid.uuid4().hex[:10]}"
        created = False
        try:
            subprocess.run(["createdb", db_name], env=env, check=True, capture_output=True)
            created = True
            check = self._check()
            setup_sql = """
                CREATE TABLE durable_state_snapshots (
                    identity text PRIMARY KEY,
                    generated_at timestamptz NOT NULL,
                    payload jsonb NOT NULL
                );
                INSERT INTO durable_state_snapshots (identity, generated_at, payload) VALUES
                (
                    'calibration:main',
                    NOW() - INTERVAL '50 hours',
                    '{}'::jsonb
                ),
                (
                    'calibration:main:phase_ledger',
                    NOW() - INTERVAL '2 hours',
                    '{
                        "terminal": "complete",
                        "outcome": {"published": true, "artifact_generation": 123456},
                        "phases": [
                            {"name": "futures", "status": "complete", "duration_ms": 1000},
                            {"name": "publish", "status": "deferred", "detail": "held", "duration_ms": 500}
                        ],
                        "stages": {"read:futures_unit": 4200, "serialize": 10}
                    }'::jsonb
                );
            """
            subprocess.run(
                ["psql", "-v", "ON_ERROR_STOP=1", "-d", db_name, "-c", setup_sql],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            age_res = subprocess.run(
                ["psql", "-v", "ON_ERROR_STOP=1", "-tA", "-d", db_name, "-c", check["query"]],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            assert float(age_res.stdout.strip()) >= 49.0

            ctx_res = subprocess.run(
                ["psql", "-v", "ON_ERROR_STOP=1", "-tA", "-F", "|", "-d", db_name, "-c", check["context_query"]],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            lines = [ln for ln in ctx_res.stdout.splitlines() if ln.strip()]
            assert len(lines) == 5, lines
            # Clock rows lead (snapshot cost=1 before ledger cost=0), followed by failing phase, then stages ordered by cost DESC.
            assert "clock:calibration:main" in lines[0] and "age_h=" in lines[0]
            assert "clock:phase_ledger" in lines[1] and "gen=123456" in lines[1]
            assert "publish" in lines[2] and "deferred" in lines[2]
            assert "stage:read:futures_unit" in lines[3]
            assert "stage:serialize" in lines[4]
        finally:
            if created:
                subprocess.run(["dropdb", db_name], env=env, check=False, capture_output=True)
