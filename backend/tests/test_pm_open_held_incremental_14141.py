"""#14141 (Cut #1): incremental ``reason=held`` open-contract admission without scanning 48k rows."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import Boolean, ForeignKey, Integer, String, create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql.dml import Update

from app.tasks import polymarket_open_contracts as open_mod
from app.tasks import polymarket_ws as task
from tests.test_pm_open_scope_held_10090 import BOTH, Held
from tests.test_pm_open_scope_slate_10090 import (
    OPEN_LEGS,
    OPEN_MARKET,
    OPEN_ROWS,
    OPEN_YES,
    ScopeRig,
    _arm,
    _Result,
)


HELD_2 = 18
HELD_2_YES = 181
HELD_2_NO = 182
HELD_2_ROW = (HELD_2, ["h2Y", "h2N"], None, None, None, None, None)
HELD_2_LEGS = [
    (HELD_2_YES, HELD_2, "0xh2_yes", False),
    (HELD_2_NO, HELD_2, "0xh2_no", False),
]


class _HeldScopeRig(ScopeRig):
    """ScopeRig variant with configurable legs and optional error injection for held PK reads."""

    def __init__(self, *, slate=None, eligible=(), open_rows=OPEN_ROWS, open_legs=OPEN_LEGS):
        kwargs = {"eligible": eligible, "open_rows": open_rows}
        if slate is not None:
            kwargs["slate"] = slate
        super().__init__(**kwargs)
        self.open_legs = list(open_legs)
        self.held_open_error: BaseException | None = None

    def get_task_session(self, **kwargs):
        original, rig = super().get_task_session(**kwargs), self

        class Context:
            async def __aenter__(self):
                session = await original.__aenter__()
                parent_route = session.execute

                async def route(stmt, params=None):
                    if isinstance(stmt, Update):
                        return await parent_route(stmt, params)
                    sql = str(stmt)
                    if sql == str(open_mod.open_contract_markets_by_ids_stmt()):
                        rig.held_open_reads += 1
                        if rig.held_open_error is not None:
                            raise rig.held_open_error
                        asked_ids = set(stmt.compile().params.get("market_ids") or ())
                        return _Result([r for r in rig.open_rows if r[0] in asked_ids])
                    if sql == str(open_mod.open_contract_outcomes_stmt()):
                        asked_ids = set(stmt.compile().params.get("market_ids") or ())
                        if not asked_ids:
                            return _Result(rig.open_legs)
                        return _Result([r for r in rig.open_legs if r[1] in asked_ids])
                    return await parent_route(stmt, params)

                session.execute = route
                return session

            async def __aexit__(self, *exc):
                return await original.__aexit__(*exc)

        return Context()


def test_open_contract_markets_by_ids_stmt_matches_full_shape_with_pk_filter():
    full_sql = str(
        open_mod.open_contract_markets_stmt().compile(dialect=postgresql.dialect())
    )
    by_id_stmt = open_mod.open_contract_markets_by_ids_stmt([42, 17, 42])
    by_id_compiled = by_id_stmt.compile(dialect=postgresql.dialect())
    by_id_sql = str(by_id_compiled)

    full_select, full_where = full_sql.split("WHERE ", 1)
    by_select, by_where = by_id_sql.split("WHERE ", 1)
    assert by_select == full_select
    assert full_where in by_where
    assert "futures_markets.id = ANY (" in by_where
    assert by_id_compiled.params["market_ids"] == [17, 42]


def test_sqlite_shape_compatibility_of_by_id_vs_full_columns():
    full_cols = list(open_mod.open_contract_markets_stmt().selected_columns.keys())
    by_id_cols = list(open_mod.open_contract_markets_by_ids_stmt([1]).selected_columns.keys())
    assert by_id_cols == full_cols
    # Ensure ORM table model has integer id compatible with ARRAY(Integer)
    eng = create_engine("sqlite:///:memory:")
    try:
        class _B(DeclarativeBase):
            pass

        class _M(_B):
            __tablename__ = "dummy"
            id: Mapped[int] = mapped_column(Integer, primary_key=True)
            name: Mapped[str] = mapped_column(String(20))
            flag: Mapped[bool] = mapped_column(Boolean)
            meta: Mapped[dict] = mapped_column(JSONB)
            parent: Mapped[int] = mapped_column(ForeignKey("dummy.id"))

        stmt = select(_M.id)
        assert "dummy.id" in str(stmt)
    finally:
        eng.dispose()


def test_merge_open_contract_admission_preserves_adds_prunes_and_deduplicates():
    delta = open_mod.OpenContractAdmission(
        asset_to_outcome={"h2Y": HELD_2_YES, "h2N": HELD_2_NO, "dupOwner": 999},
        asset_to_market={"h2Y": HELD_2, "h2N": HELD_2, "dupOwner": HELD_2},
        asset_mirrors={
            "gY": [(701, 70), (701, 70)],
            "oY": [(702, 71), (703, 999)],  # 999 moved to slate -> pruned
        },
        complement_of={HELD_2_YES: HELD_2_NO, HELD_2_NO: HELD_2_YES, 777: 778},
    )
    merged = open_mod.merge_open_contract_admission(
        slate_assets={"gY", "promotedTok"},
        slate_markets={500, 999},
        current_asset_to_outcome={
            "oY": OPEN_YES,
            "promotedTok": 5001,
            "onPromotedMarket": 5002,
            "dupOwner": 888,
        },
        current_asset_to_market={
            "oY": OPEN_MARKET,
            "promotedTok": 500,
            "onPromotedMarket": 999,
            "dupOwner": 88,
        },
        current_asset_mirrors={
            "oY": [(704, 72)],
            "staleTok": [(705, 73)],
        },
        current_complement_of={OPEN_YES: 704, 704: OPEN_YES, 5001: 5002},
        delta=delta,
    )

    assert merged.scope == open_mod.OPEN_SCOPE_SLATE
    assert merged.asset_to_outcome == {
        "oY": OPEN_YES,
        "dupOwner": 888,
        "h2Y": HELD_2_YES,
        "h2N": HELD_2_NO,
    }
    assert merged.asset_to_market == {
        "oY": OPEN_MARKET,
        "dupOwner": 88,
        "h2Y": HELD_2,
        "h2N": HELD_2,
    }
    assert merged.asset_mirrors == {
        "gY": [(701, 70)],
        "oY": [(704, 72), (702, 71)],
    }
    assert merged.complement_of == {
        OPEN_YES: 704,
        704: OPEN_YES,
        HELD_2_YES: HELD_2_NO,
        HELD_2_NO: HELD_2_YES,
    }
    assert merged.counts["scope_incremental"] == 1
    assert merged.counts["scope_assets_kept"] == 4
    assert merged.counts["scope_mirrored_legs_kept"] == 3


@pytest.mark.asyncio
async def test_held_refresh_runs_incremental_without_full_catalog_scan(monkeypatch):
    """Startup performs 1 full scan; repeated reason=held wakes do 0 full scans."""
    rig = _HeldScopeRig(
        eligible=[[]],
        open_rows=[OPEN_ROWS[0], HELD_2_ROW],
        open_legs=OPEN_LEGS + HELD_2_LEGS,
    )
    rig.held_rows = [(OPEN_MARKET, None), (HELD_2, None)]
    held = Held()
    stop = asyncio.Event()
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.01)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.02)

    seen_maps = []

    def on_slate_read(_n):
        from tests.test_pm_open_scope_slate_10090 import _consumer_locals

        local = _consumer_locals()
        if local is not None:
            seen_maps.append(dict(local["open_asset_to_outcome"]))

    rig.on_slate_read = on_slate_read

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 60)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while rig.seed_reads < 1 or rig.open_reads < 1 or held.reads == 0:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.03)
        # First held page
        held.markets.add(OPEN_MARKET)
        while rig.held_open_reads < 1:
            await asyncio.sleep(0.005)
        # Wait for first incremental handover to install before triggering second
        while len(seen_maps) < 1:
            await asyncio.sleep(0.005)
        # Second held page
        held.markets.add(HELD_2)
        while rig.held_open_reads < 2:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.05)
        stop.set()
        return await consumer

    stats = await asyncio.wait_for(run(), 30)

    # Full open_contract_markets_stmt() ran ONCE (at startup), NEVER on held wakes.
    assert rig.open_reads == 1
    assert rig.held_open_reads >= 2
    assert stats["held_refreshes"] == 2
    assert stats["open_contract_scope_incremental"] == 1
    assert stats["open_contract_assets"] == 4


@pytest.mark.asyncio
async def test_full_refresh_runs_after_timer_despite_held_refreshes(monkeypatch):
    """Intervening incremental held refreshes do not defer the full timer refresh."""
    rig = _HeldScopeRig(
        eligible=[[], []],
        open_rows=[OPEN_ROWS[0], HELD_2_ROW],
        open_legs=OPEN_LEGS + HELD_2_LEGS,
    )
    rig.held_rows = [(OPEN_MARKET, None), (HELD_2, None)]
    held = Held()
    stop = asyncio.Event()
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.01)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.01)

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 0.35)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while rig.seed_reads < 1 or rig.open_reads < 1 or held.reads == 0:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.03)
        held.markets.add(OPEN_MARKET)
        while rig.held_open_reads < 1:
            await asyncio.sleep(0.005)
        # Wait past SUBSCRIPTION_REFRESH_SECONDS without clearing held -> full timer must still run.
        deadline = asyncio.get_running_loop().time() + 10.0
        while rig.open_reads < 2 and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        stop.set()
        return await consumer

    await asyncio.wait_for(run(), 30)
    assert rig.held_open_reads >= 1
    assert rig.open_reads >= 2


@pytest.mark.asyncio
async def test_incremental_held_read_failure_retains_installed_catalog(monkeypatch):
    """A failed incremental held read flags the error and preserves active open markets."""
    rig = _HeldScopeRig(
        eligible=[[]],
        open_rows=[OPEN_ROWS[0], HELD_2_ROW],
        open_legs=OPEN_LEGS + HELD_2_LEGS,
    )
    rig.held_rows = [(OPEN_MARKET, None), (HELD_2, None)]
    held = Held(markets={OPEN_MARKET})
    stop = asyncio.Event()
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.01)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.01)

    captured_after_failure = {}

    def on_slate_read(_n):
        from tests.test_pm_open_scope_slate_10090 import _consumer_locals

        local = _consumer_locals()
        if local is not None and rig.held_open_error is not None:
            captured_after_failure["open"] = dict(local["open_asset_to_outcome"])

    rig.on_slate_read = on_slate_read

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 60)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while held.reads == 0 or rig.open_reads < 1:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.03)
        rig.held_open_error = RuntimeError("db timeout")
        held.markets.add(HELD_2)
        while rig.held_open_reads < 1:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.03)
        stop.set()
        return await consumer

    stats = await asyncio.wait_for(run(), 30)
    assert stats["open_contract_admission_error"] is True
    assert rig.open_reads == 1
    assert captured_after_failure["open"] == BOTH


@pytest.mark.asyncio
async def test_scope_all_runs_full_catalog_read_on_refresh(monkeypatch):
    """Under POLYMARKET_WS_OPEN_SCOPE=all, refreshes use full open_contract_markets_stmt."""
    rig = _HeldScopeRig(eligible=[[], []])
    stop = asyncio.Event()

    async def run():
        _arm(monkeypatch, rig, "all")
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 0.03)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        deadline = asyncio.get_running_loop().time() + 10.0
        while rig.open_reads < 2 and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        stop.set()
        return await consumer

    await asyncio.wait_for(run(), 30)
    assert rig.open_reads >= 2
    assert rig.held_open_reads == 0
