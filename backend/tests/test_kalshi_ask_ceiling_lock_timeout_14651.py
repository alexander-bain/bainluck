"""#14651 — Kalshi WS ``flush_ask_ceilings`` must bind ``ms`` on ``SET_LOCK_TIMEOUT_SQL``.

Guards:
1. AST scan over ``backend/app``: every ``execute(`` call of
   ``SET_LOCK_TIMEOUT_SQL``, ``SET_LOCK_AND_STATEMENT_TIMEOUT_SQL``, or
   ``SET_STATEMENT_TIMEOUT_SQL`` must pass parameters (never omitted or ``None``).
2. Real periodic & final-drain ``_KalshiPriceOwner.flush_ask_ceilings`` drives
   against a SQLite-backed session that enforces SQLAlchemy bind parameters on
   ``SET_LOCK_TIMEOUT_SQL`` and runs ``record_kalshi_ask_ceilings`` against real
   ``FuturesMarket`` / ``FuturesOutcome`` rows to verify the DB write commits.
"""

from __future__ import annotations

import ast
import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import InvalidRequestError, StatementError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as _SASession

from app.models.models import Base, FuturesMarket, FuturesOutcome
from app.tasks.kalshi_ws import (
    ASK_CEILING_LOCK_TIMEOUT_MS,
    PRICE_PHASE_LOCK_TIMEOUT_MS,
    _KalshiPriceOwner,
)
from app.utils.repair_lock_budget import (
    SET_LOCK_TIMEOUT_SQL,
    lock_timeout_value,
)

UTC = timezone.utc
BACKEND_APP = Path(__file__).resolve().parents[1] / "app"
TIMEOUT_SQL_NAMES = frozenset(
    {
        "SET_LOCK_TIMEOUT_SQL",
        "SET_LOCK_AND_STATEMENT_TIMEOUT_SQL",
        "SET_STATEMENT_TIMEOUT_SQL",
    }
)


@compiles(JSONB, "sqlite")
def _jsonb_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


def _first_arg_sql_name(node: ast.Call) -> str | None:
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Name) and arg.id in TIMEOUT_SQL_NAMES:
        return arg.id
    if isinstance(arg, ast.Attribute) and arg.attr in TIMEOUT_SQL_NAMES:
        return arg.attr
    return None


def _execute_has_params(node: ast.Call) -> bool:
    if len(node.args) >= 2:
        second = node.args[1]
        if not (isinstance(second, ast.Constant) and second.value is None):
            return True
    for kw in node.keywords:
        if kw.arg == "params":
            return not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
    return False


def test_timeout_sql_executes_always_pass_params():
    """Class guard: no execute(SET_*_TIMEOUT_SQL) in backend/app may omit bind params."""
    checked: list[tuple[str, int, str]] = []
    violations: list[str] = []

    for py_path in sorted(BACKEND_APP.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        rel = str(py_path.relative_to(BACKEND_APP))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_execute = (
                isinstance(node.func, ast.Attribute) and node.func.attr == "execute"
            ) or (isinstance(node.func, ast.Name) and node.func.id == "execute")
            if not is_execute:
                continue
            sql_name = _first_arg_sql_name(node)
            if sql_name is None:
                continue
            checked.append((rel, node.lineno, sql_name))
            if not _execute_has_params(node):
                violations.append(f"{rel}:{node.lineno} execute({sql_name}) without params")

    assert len(checked) >= 17, f"expected >= 17 timeout SQL executes, saw {len(checked)}"
    assert not violations, "Unbound timeout SQL execute call(s): " + "; ".join(violations)


class _StrictBindSqliteSession:
    """Async session adapter executing real DB writes and validating ``ms`` bindparams."""

    def __init__(self, maker, seen_timeouts: list[str], reranks: list[str]):
        self._maker = maker
        self._s: _SASession | None = None
        self._seen_timeouts = seen_timeouts
        self._reranks = reranks

    async def __aenter__(self):
        self._s = self._maker()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._s.commit()
            else:
                self._s.rollback()
        finally:
            self._s.close()

    async def execute(self, statement, params=None):
        if statement is SET_LOCK_TIMEOUT_SQL:
            required = set(getattr(statement, "_bindparams", {}).keys())
            provided = set(params.keys()) if isinstance(params, dict) else set()
            missing = sorted(required - provided)
            if missing:
                raise StatementError(
                    "A value is required for bind parameter "
                    + ", ".join(repr(name) for name in missing),
                    str(statement),
                    params,
                    InvalidRequestError(
                        f"A value is required for bind parameter {missing[0]!r}"
                    ),
                )
            self._seen_timeouts.append(str(params["ms"]))
            return SimpleNamespace(rowcount=1)

        sql_str = str(statement)
        if "SKIP LOCKED" in sql_str or "rank_todo" in sql_str:
            self._reranks.append("rerank_skip_locked")
            return SimpleNamespace(rowcount=0)

        if params is None:
            return self._s.execute(statement)
        return self._s.execute(statement, params)


def _sqlite_market_factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[FuturesMarket.__table__, FuturesOutcome.__table__])

    def _maker():
        return _SASession(engine, expire_on_commit=False)

    return engine, _maker


class _FakeRefresher:
    def __init__(self):
        self.forgotten: list[int] = []
        self.published: list[object] = []

    def forget_preview_outcomes(self, outcome_ids):
        self.forgotten.extend(outcome_ids)

    async def publish_market_changes(self, session):
        self.published.append(session)


@pytest.mark.anyio
async def test_flush_ask_ceilings_periodic_passes_ms_and_writes_row(monkeypatch):
    """Periodic flush passes ASK_CEILING_LOCK_TIMEOUT_MS (10ms) and commits zero-bid ceiling."""
    import app.tasks.live_blend_refresh as lbr
    import app.utils.market_quote_push as mqp

    engine, maker = _sqlite_market_factory()
    seen_timeouts: list[str] = []
    reranks: list[str] = []
    queued: list[tuple[int, str, dict[int, datetime]]] = []

    monkeypatch.setattr(
        lbr,
        "forget_preview_outcomes",
        lambda refresher, oids: refresher.forgotten.extend(oids),
    )
    monkeypatch.setattr(
        "app.tasks.kalshi_ws.queue_market_change",
        lambda session, *, market_id, source, outcome_observed_at, **_kw: queued.append(
            (market_id, source, dict(outcome_observed_at))
        ),
    )
    monkeypatch.setattr(
        mqp,
        "queue_market_change",
        lambda session, *, market_id, source, outcome_observed_at, **_kw: queued.append(
            (market_id, source, dict(outcome_observed_at))
        ),
    )

    try:
        now = datetime.now(UTC)
        with maker() as seed_db:
            market = FuturesMarket(
                id=914651,
                name="Test Kalshi Market",
                source="kalshi",
                external_id="KXTEST-14651",
                status="open",
                mutually_exclusive=True,
                market_tier=1,
            )
            outcome = FuturesOutcome(
                id=9146511,
                market_id=914651,
                name="Contender A",
                external_id="KXTEST-14651-A",
                current_probability=0.42,
                current_yes_bid=0.40,
                current_yes_ask=0.44,
                probability_change_24h=0.05,
                last_updated=now - timedelta(seconds=60),
                price_changed_at=now - timedelta(seconds=60),
                is_winner=None,
                resolution_source=None,
                calibration_probability=None,
            )
            seed_db.add_all([market, outcome])
            seed_db.commit()

        @asynccontextmanager
        async def _get_task_session():
            async with _StrictBindSqliteSession(maker, seen_timeouts, reranks) as sess:
                yield sess

        prices = _KalshiPriceOwner()
        prices.ask_ceilings[9146511] = (914651, "KXTEST-14651-A", 0.05)
        buffer_lock = asyncio.Lock()
        refresher = _FakeRefresher()
        stats = defaultdict(int)

        await prices.flush_ask_ceilings(
            _get_task_session, buffer_lock, refresher, stats, final_drain=False
        )

        assert stats["errors"] == 0
        assert ASK_CEILING_LOCK_TIMEOUT_MS < PRICE_PHASE_LOCK_TIMEOUT_MS
        assert seen_timeouts == [lock_timeout_value(ASK_CEILING_LOCK_TIMEOUT_MS)]
        assert seen_timeouts == ["10ms"]
        assert reranks == ["rerank_skip_locked"]
        assert prices.ask_ceilings == {}
        assert refresher.forgotten == [9146511]
        assert len(refresher.published) == 1
        assert len(queued) == 1 and queued[0][0] == 914651 and 9146511 in queued[0][2]

        with maker() as verify_db:
            row = verify_db.execute(
                select(FuturesOutcome).where(FuturesOutcome.id == 9146511)
            ).scalar_one()
            assert row.current_yes_bid == 0
            assert float(row.current_yes_ask) == pytest.approx(0.05)
            assert row.current_probability is None
            assert row.current_american_odds is None
            assert row.probability_change_24h is None
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_flush_ask_ceilings_final_drain_skips_lock_timeout_and_writes_row(monkeypatch):
    """Final drain skips SET_LOCK_TIMEOUT_SQL and still commits pending ask ceiling."""
    import app.tasks.live_blend_refresh as lbr

    engine, maker = _sqlite_market_factory()
    seen_timeouts: list[str] = []
    reranks: list[str] = []
    queued: list[int] = []

    monkeypatch.setattr(lbr, "forget_preview_outcomes", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.tasks.kalshi_ws.queue_market_change",
        lambda session, *, market_id, **_kw: queued.append(market_id),
    )

    try:
        now = datetime.now(UTC)
        with maker() as seed_db:
            market = FuturesMarket(
                id=914652,
                name="Test Kalshi Drain",
                source="kalshi",
                external_id="KXTEST-14652",
                status="open",
                mutually_exclusive=True,
                market_tier=1,
            )
            outcome = FuturesOutcome(
                id=9146521,
                market_id=914652,
                name="Contender B",
                external_id="KXTEST-14652-B",
                current_probability=0.35,
                current_yes_bid=0.33,
                current_yes_ask=0.37,
                last_updated=now - timedelta(seconds=60),
                price_changed_at=now - timedelta(seconds=60),
                is_winner=None,
                resolution_source=None,
                calibration_probability=None,
            )
            seed_db.add_all([market, outcome])
            seed_db.commit()

        @asynccontextmanager
        async def _get_task_session():
            async with _StrictBindSqliteSession(maker, seen_timeouts, reranks) as sess:
                yield sess

        prices = _KalshiPriceOwner()
        prices.ask_ceilings[9146521] = (914652, "KXTEST-14652-B", 0.04)
        buffer_lock = asyncio.Lock()
        refresher = _FakeRefresher()
        stats = defaultdict(int)

        await prices.flush_ask_ceilings(
            _get_task_session, buffer_lock, refresher, stats, final_drain=True
        )

        assert stats["errors"] == 0
        assert seen_timeouts == []
        assert prices.ask_ceilings == {}
        assert queued == [914652]

        with maker() as verify_db:
            row = verify_db.execute(
                select(FuturesOutcome).where(FuturesOutcome.id == 9146521)
            ).scalar_one()
            assert row.current_yes_bid == 0
            assert float(row.current_yes_ask) == pytest.approx(0.04)
            assert row.current_probability is None
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_flush_ask_ceilings_isolates_per_market_sessions_and_forwards_skip_locked(monkeypatch):
    """Each market commits in its own short session; skip_locked=not final_drain."""
    import app.tasks.kalshi as kalshi_mod
    import app.tasks.live_blend_refresh as lbr

    sessions_opened = 0
    seen_calls: list[tuple[int, bool]] = []
    seen_timeouts: list[str] = []

    monkeypatch.setattr(lbr, "forget_preview_outcomes", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.tasks.kalshi_ws.queue_market_change", lambda *_a, **_kw: None)

    async def _fake_record(
        session,
        market_id,
        offers,
        *,
        observed_at,
        changed_only=False,
        skip_locked=False,
        locked_outcome_ids=None,
        **_kw,
    ):
        seen_calls.append((market_id, skip_locked))
        oid = market_id * 10 + 1 if market_id in (101, 202, 303) else market_id
        oid_map = {101: 1001, 202: 2001, 303: 3001}
        target_oid = oid_map.get(market_id, oid)
        if locked_outcome_ids is not None:
            locked_outcome_ids.add(target_oid)
        return {target_oid: observed_at}

    monkeypatch.setattr(kalshi_mod, "record_kalshi_ask_ceilings", _fake_record)

    class _CountingSession:
        async def execute(self, statement, params=None):
            if statement is SET_LOCK_TIMEOUT_SQL:
                seen_timeouts.append(str(params["ms"]))
            return SimpleNamespace(rowcount=1)

    @asynccontextmanager
    async def _get_task_session():
        nonlocal sessions_opened
        sessions_opened += 1
        yield _CountingSession()

    prices = _KalshiPriceOwner()
    prices.ask_ceilings[1001] = (101, "KX-101-A", 0.03)
    prices.ask_ceilings[2001] = (202, "KX-202-A", 0.04)
    buffer_lock = asyncio.Lock()
    refresher = _FakeRefresher()
    stats = defaultdict(int)

    await prices.flush_ask_ceilings(
        _get_task_session, buffer_lock, refresher, stats, final_drain=False
    )
    assert sessions_opened == 2
    assert seen_calls == [(101, True), (202, True)]
    assert seen_timeouts == ["10ms", "10ms"]
    assert prices.ask_ceilings == {}
    assert len(refresher.published) == 2

    sessions_opened = 0
    seen_calls.clear()
    seen_timeouts.clear()
    prices.ask_ceilings[3001] = (303, "KX-303-A", 0.02)
    await prices.flush_ask_ceilings(
        _get_task_session, buffer_lock, refresher, stats, final_drain=True
    )
    assert sessions_opened == 1
    assert seen_calls == [(303, False)]
    assert seen_timeouts == []


@pytest.mark.anyio
async def test_flush_ask_ceilings_yields_quietly_on_lock_timeout_for_one_market(monkeypatch):
    """A 55P03 LockNotAvailableError on one market retains only that market and continues."""
    import app.tasks.kalshi as kalshi_mod
    import app.tasks.live_blend_refresh as lbr
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(lbr, "forget_preview_outcomes", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.tasks.kalshi_ws.queue_market_change", lambda *_a, **_kw: None)

    class _LockTimeoutOrig(Exception):
        sqlstate = "55P03"

    async def _fake_record(
        session,
        market_id,
        offers,
        *,
        observed_at,
        locked_outcome_ids=None,
        **_kw,
    ):
        if market_id == 101:
            raise OperationalError("UPDATE", {}, _LockTimeoutOrig("lock not available"))
        if locked_outcome_ids is not None:
            locked_outcome_ids.add(2001)
        return {2001: observed_at}

    monkeypatch.setattr(kalshi_mod, "record_kalshi_ask_ceilings", _fake_record)

    class _NoopSession:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(rowcount=1)

    @asynccontextmanager
    async def _get_task_session():
        yield _NoopSession()

    prices = _KalshiPriceOwner()
    prices.ask_ceilings[1001] = (101, "KX-101-A", 0.03)
    prices.ask_ceilings[2001] = (202, "KX-202-A", 0.04)
    buffer_lock = asyncio.Lock()
    refresher = _FakeRefresher()
    stats = defaultdict(int)

    await prices.flush_ask_ceilings(
        _get_task_session, buffer_lock, refresher, stats, final_drain=False
    )

    assert stats["errors"] == 0
    assert 1001 in prices.ask_ceilings
    assert 2001 not in prices.ask_ceilings
    assert len(refresher.published) == 1


@pytest.mark.anyio
async def test_record_kalshi_ask_ceilings_skip_locked_emits_for_update_skip_locked():
    """skip_locked=True compiles PostgreSQL FOR UPDATE SKIP LOCKED and reports locked IDs."""
    from sqlalchemy.dialects import postgresql

    from app.tasks.kalshi import record_kalshi_ask_ceilings

    captured: list[str] = []

    class _CapturingSession:
        async def execute(self, statement, params=None):
            captured.append(str(statement.compile(dialect=postgresql.dialect())))
            if len(captured) == 1:
                return SimpleNamespace(all=lambda: [(9991,)])
            return SimpleNamespace(all=lambda: [])

    now = datetime(2025, 11, 9, 20, 0, tzinfo=UTC)
    locked: set[int] = set()
    await record_kalshi_ask_ceilings(
        _CapturingSession(),
        999,
        {"KX-999-A": 0.05},
        observed_at=now,
        changed_only=True,
        skip_locked=True,
        locked_outcome_ids=locked,
    )
    assert len(captured) == 2
    assert "FOR UPDATE SKIP LOCKED" in captured[0]
    assert locked == {9991}


@pytest.mark.anyio
async def test_flush_ask_ceilings_retains_skipped_leg_and_clears_locked_unchanged_leg(
    monkeypatch,
):
    """Skipped locked legs remain in ask_ceilings; locked unchanged legs clear cleanly."""
    import app.tasks.kalshi as kalshi_mod
    import app.tasks.live_blend_refresh as lbr

    monkeypatch.setattr(lbr, "forget_preview_outcomes", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.tasks.kalshi_ws.queue_market_change", lambda *_a, **_kw: None)

    async def _partial_record(
        session,
        market_id,
        offers,
        *,
        observed_at,
        locked_outcome_ids=None,
        **_kw,
    ):
        if market_id == 401:
            if locked_outcome_ids is not None:
                locked_outcome_ids.add(4011)
            return {4011: observed_at}
        if locked_outcome_ids is not None:
            locked_outcome_ids.add(4021)
        return {}

    monkeypatch.setattr(kalshi_mod, "record_kalshi_ask_ceilings", _partial_record)

    class _NoopSession:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(rowcount=1)

    @asynccontextmanager
    async def _get_task_session():
        yield _NoopSession()

    prices = _KalshiPriceOwner()
    prices.ask_ceilings[4011] = (401, "KX-401-FREE", 0.03)
    prices.ask_ceilings[4012] = (401, "KX-401-HELD", 0.04)
    prices.ask_ceilings[4021] = (402, "KX-402-SAME", 0.02)
    buffer_lock = asyncio.Lock()
    refresher = _FakeRefresher()
    stats = defaultdict(int)

    await prices.flush_ask_ceilings(
        _get_task_session, buffer_lock, refresher, stats, final_drain=False
    )

    assert stats["errors"] == 0
    assert 4011 not in prices.ask_ceilings
    assert 4012 in prices.ask_ceilings
    assert 4021 not in prices.ask_ceilings
    assert len(refresher.published) == 1
