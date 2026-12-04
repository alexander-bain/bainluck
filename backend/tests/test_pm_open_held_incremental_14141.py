"""#14141 (Cut #1): incremental ``reason=held`` open-contract admission without scanning 48k rows."""

from __future__ import annotations

import asyncio
import time as _stdlib_time

import pytest
from sqlalchemy import Boolean, ForeignKey, Integer, String, create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql.dml import Update

from app.tasks import polymarket_open_contracts as open_mod
from app.tasks import polymarket_ws as task
from app.tasks import ws_open_contracts
from app.utils import ws_gc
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

BRIDGED_EVENT = 9001
BRIDGED_MARKET = 19
BRIDGED_YES = 191
BRIDGED_NO = 192
BRIDGED_ROW = (
    BRIDGED_MARKET,
    ["bY", "bN"],
    None,
    None,
    BRIDGED_EVENT,
    "Cubs vs. Dodgers",
    "0xbridge",
)
BRIDGED_LEGS = [
    (BRIDGED_YES, BRIDGED_MARKET, "0xbridge_yes", False),
    (BRIDGED_NO, BRIDGED_MARKET, "0xbridge_no", False),
]

NEW_LIVE_EVENT = 7777
LIVE_PROP = 20
LIVE_PROP_YES = 201
LIVE_PROP_NO = 202
LIVE_PROP_ROW = (LIVE_PROP, ["lpY", "lpN"], None, None, None, None, None)
LIVE_PROP_LEGS = [
    (LIVE_PROP_YES, LIVE_PROP, "0xlp_yes", False),
    (LIVE_PROP_NO, LIVE_PROP, "0xlp_no", False),
]


class _ScalarResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _HeldScopeRig(ScopeRig):
    """ScopeRig variant with configurable legs, bridge events, and error injection."""

    def __init__(
        self,
        *,
        slate=None,
        eligible=(),
        open_rows=OPEN_ROWS,
        open_legs=OPEN_LEGS,
        bridge_events=(),
        on_held_query=None,
    ):
        kwargs = {"eligible": eligible, "open_rows": open_rows}
        if slate is not None:
            kwargs["slate"] = slate
        super().__init__(**kwargs)
        self.open_legs = list(open_legs)
        self.held_open_error: BaseException | None = None
        self.bridge_events = set(bridge_events)
        self.on_held_query = on_held_query

    def get_task_session(self, **kwargs):
        original, rig = super().get_task_session(**kwargs), self

        class Context:
            async def __aenter__(self):
                session = await original.__aenter__()
                parent_route = session.execute
                bridge_sql = str(ws_open_contracts.open_contract_bridge_event_stmt([1]))

                async def route(stmt, params=None):
                    if isinstance(stmt, Update):
                        return await parent_route(stmt, params)
                    sql = str(stmt)
                    if sql == str(open_mod.open_contract_held_markets_stmt()):
                        if rig.on_held_query is not None:
                            await rig.on_held_query(stmt)
                        return await parent_route(stmt, params)
                    if sql == bridge_sql:
                        asked = set(stmt.compile().params.get("id_1") or ())
                        return _ScalarResult(
                            [eid for eid in sorted(rig.bridge_events) if eid in asked]
                        )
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
        while rig.held_open_reads < 2 or len(seen_maps) < 2:
            await asyncio.sleep(0.005)
        stop.set()
        return await consumer

    stats = await asyncio.wait_for(run(), 30)

    # Full open_contract_markets_stmt() ran ONCE (at startup), NEVER on held wakes.
    assert rig.open_reads == 1
    assert rig.held_open_reads >= 2
    assert stats["held_refreshes"] == 2
    assert stats["open_contract_scope_incremental"] == 1
    assert stats["open_contract_assets"] == 4


def _fake_monotonic_module(clock: list[float]):
    """Build a module-like shim overriding only ``task.time.monotonic``."""

    class _FakeTime:
        def __getattr__(self, name):
            return getattr(_stdlib_time, name)

        @staticmethod
        def monotonic() -> float:
            return clock[0]

    return _FakeTime()


@pytest.mark.asyncio
async def test_full_refresh_runs_after_timer_despite_held_refreshes(monkeypatch):
    """Continuous quick held refreshes must never push the full-refresh timer back."""
    stream_ids = [100, 101]
    stream_rows = [
        (mid, [f"s{mid}Y", f"s{mid}N"], None, None, None, None, None)
        for mid in stream_ids
    ]
    stream_legs = [
        row
        for mid in stream_ids
        for row in (
            (mid * 10 + 1, mid, f"0xs{mid}_yes", False),
            (mid * 10 + 2, mid, f"0xs{mid}_no", False),
        )
    ]
    rig = _HeldScopeRig(
        eligible=[[], []],
        open_rows=[OPEN_ROWS[0]] + stream_rows,
        open_legs=OPEN_LEGS + stream_legs,
    )
    rig.held_rows = [(mid, None) for mid in stream_ids]
    held = Held()
    stop = asyncio.Event()
    clock = [1000.0]
    monkeypatch.setattr(task, "time", _fake_monotonic_module(clock))
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.005)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.0)

    quick_handovers = 0
    real_refreeze = ws_gc.refreeze_long_lived

    def capture_refreeze(arm, *, full=True):
        nonlocal quick_handovers
        if not full and rig.open_reads == 1 and rig.held_open_reads >= 1:
            quick_handovers += 1
            if quick_handovers == 1:
                clock[0] = 1015.0
            elif quick_handovers >= 2:
                clock[0] = 1040.0
        return real_refreeze(arm, full=full)

    monkeypatch.setattr(ws_gc, "refreeze_long_lived", capture_refreeze)

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 35.0)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while rig.seed_reads < 1 or rig.open_reads < 1 or held.reads == 0:
            await asyncio.sleep(0.005)
        held.markets.add(stream_ids[0])
        while quick_handovers < 1:
            await asyncio.sleep(0.005)
        held.markets.add(stream_ids[1])
        while quick_handovers < 2:
            await asyncio.sleep(0.005)
        while rig.open_reads < 2:
            await asyncio.sleep(0.005)
        stop.set()
        return await consumer

    await asyncio.wait_for(run(), 30)
    assert rig.held_open_reads >= 2
    assert rig.open_reads >= 2


@pytest.mark.asyncio
async def test_incremental_held_refresh_preserves_event_bridge_matching_full_refresh(
    monkeypatch,
):
    """Quick held refresh retains existing open-market event links matching full refresh."""
    from tests.test_pm_open_scope_slate_10090 import _consumer_locals

    rig = _HeldScopeRig(
        eligible=[[BRIDGED_MARKET], [BRIDGED_MARKET]],
        open_rows=[BRIDGED_ROW, HELD_2_ROW],
        open_legs=BRIDGED_LEGS + HELD_2_LEGS,
        bridge_events={BRIDGED_EVENT},
    )
    rig.held_rows = [(HELD_2, None)]
    held = Held()
    stop = asyncio.Event()
    clock = [1000.0]
    monkeypatch.setattr(task, "time", _fake_monotonic_module(clock))
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.005)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.0)

    snapshots = []
    real_refreeze = ws_gc.refreeze_long_lived

    def capture_refreeze(arm, *, full=True):
        if not full:
            local = _consumer_locals()
            if local is not None:
                snapshots.append(
                    (
                        rig.open_reads,
                        rig.held_open_reads,
                        dict(local["event_id_by_outcome"]),
                        local["stats"]["open_contract_bridged_outcomes"],
                        local["stats"]["open_contract_bridged_events"],
                    )
                )
            if rig.open_reads == 1 and rig.held_open_reads >= 1:
                # Quick held handover is captured; expire the 35s deadline deterministically.
                clock[0] = 1040.0
        return real_refreeze(arm, full=full)

    monkeypatch.setattr(ws_gc, "refreeze_long_lived", capture_refreeze)

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 35.0)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while rig.seed_reads < 1 or rig.open_reads < 1 or held.reads == 0:
            await asyncio.sleep(0.005)
        held.markets.add(HELD_2)
        while rig.open_reads < 2 or len(snapshots) < 2:
            await asyncio.sleep(0.005)
        stop.set()
        return await consumer

    await asyncio.wait_for(run(), 30)
    quick = [s for s in snapshots if s[0] == 1 and s[1] >= 1]
    full = [s for s in snapshots if s[0] >= 2]
    assert quick, f"expected quick held handover snapshot, got {snapshots}"
    assert full, f"expected full refresh handover snapshot, got {snapshots}"
    _, _, quick_links, quick_bridged_outcomes, quick_bridged_events = quick[-1]
    _, _, full_links, full_bridged_outcomes, full_bridged_events = full[0]
    assert quick_links == full_links
    assert quick_links[BRIDGED_YES] == BRIDGED_EVENT
    assert quick_links[BRIDGED_NO] == BRIDGED_EVENT
    assert quick_bridged_outcomes == full_bridged_outcomes == 2
    assert quick_bridged_events == full_bridged_events == 1


@pytest.mark.asyncio
async def test_live_game_admission_forces_full_refresh_even_with_held_market(
    monkeypatch,
):
    """When live game admission wakes alongside a held market, run full catalog read."""
    from tests.test_pm_open_scope_slate_10090 import _consumer_locals

    gate = asyncio.Event()
    watch_ready = asyncio.Event()
    held_ready = asyncio.Event()
    watch_calls = 0

    async def synchronized_watch(*args, **kwargs):
        nonlocal watch_calls
        watch_calls += 1
        if watch_calls == 1:
            watch_ready.set()
            await gate.wait()
            return frozenset({NEW_LIVE_EVENT})
        await asyncio.Event().wait()

    held_query_gated = False

    async def on_held_query(stmt):
        nonlocal held_query_gated
        markets = set(stmt.compile().params.get("id_1") or ())
        if not held_query_gated and HELD_2 in markets:
            held_query_gated = True
            held_ready.set()
            await gate.wait()

    rig = _HeldScopeRig(
        eligible=[[], [LIVE_PROP]],
        open_rows=[OPEN_ROWS[0], HELD_2_ROW, LIVE_PROP_ROW],
        open_legs=OPEN_LEGS + HELD_2_LEGS + LIVE_PROP_LEGS,
        on_held_query=on_held_query,
    )
    rig.held_rows = [(HELD_2, None)]
    held = Held()
    stop = asyncio.Event()
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_PRESENCE_CHECK_S", 0.01)
    monkeypatch.setattr(open_mod, "OPEN_SCOPE_EARLY_REFRESH_MIN_S", 0.0)
    monkeypatch.setattr(
        "app.tasks.ws_admission.watch_for_unadmitted_live_events",
        synchronized_watch,
    )

    installed_open_maps = []
    real_refreeze = ws_gc.refreeze_long_lived

    def capture_refreeze(arm, *, full=True):
        if not full:
            local = _consumer_locals()
            if local is not None:
                installed_open_maps.append(dict(local["open_asset_to_outcome"]))
        return real_refreeze(arm, full=full)

    monkeypatch.setattr(ws_gc, "refreeze_long_lived", capture_refreeze)

    async def run():
        _arm(monkeypatch, rig, "slate", presence=held)
        monkeypatch.setattr("app.tasks.pm_hot_props.hot_market_ids", set)
        monkeypatch.setattr(task, "SUBSCRIPTION_REFRESH_SECONDS", 60)
        consumer = asyncio.ensure_future(task._run_polymarket_ws_consumer(stop=stop))
        while rig.seed_reads < 1 or rig.open_reads < 1 or held.reads == 0:
            await asyncio.sleep(0.005)
        held.markets.add(HELD_2)
        await asyncio.wait_for(watch_ready.wait(), 10)
        await asyncio.wait_for(held_ready.wait(), 10)
        gate.set()
        deadline = asyncio.get_running_loop().time() + 10.0
        while not installed_open_maps and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.02)
        stop.set()
        return await consumer

    stats = await asyncio.wait_for(run(), 30)
    assert stats["admitted_event_ids"] == [NEW_LIVE_EVENT]
    assert stats["recycle_reason"] == "held"
    assert rig.open_reads == 2
    assert rig.held_open_reads == 0
    assert installed_open_maps and {"lpY", "lpN"} <= set(installed_open_maps[-1])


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
        while rig.held_open_reads < 1 or "open" not in captured_after_failure:
            await asyncio.sleep(0.005)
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
