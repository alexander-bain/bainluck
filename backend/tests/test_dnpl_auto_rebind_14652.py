"""#14652: Unit tests for DNPL startup bind hooks, restart controller, and health fields."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import health as health_route
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils.dnpl_restart_signal import (
    FAILED_PRIMARY_ENV,
    STAY_COMMITTED_SENTINEL,
    IdentityChangedRestartController,
    format_primary,
    get_identity_changed_controller,
    is_stay_committed_latch,
    notify_preview_identity_changed,
    parse_failed_primary,
    register_identity_changed_controller,
)
import run_kalshi_ws as runner


def test_identity_changed_controller_enforces_uptime_single_fire_and_latch():
    now = [1000.0]
    failed = ("a" * 40, "b" * 40)
    ctrl = IdentityChangedRestartController(
        min_uptime_s=60.0,
        clock=lambda: now[0],
        latched_failed_primary=failed,
    )

    assert not ctrl.notify("kalshi")
    assert not ctrl.restart_event.is_set()

    now[0] = 1059.9
    assert not ctrl.notify("kalshi")
    assert not ctrl.restart_event.is_set()

    now[0] = 1070.0
    # Caller passing no current_primary (live_blend_refresh hook path) still stays suppressed.
    assert not ctrl.notify("kalshi")
    assert not ctrl.restart_event.is_set()
    assert not ctrl.notify("kalshi", current_primary=failed)
    assert not ctrl.restart_event.is_set()

    assert ctrl.notify("kalshi", current_primary=("c" * 40, "d" * 40))
    assert ctrl.restart_event.is_set()
    assert ctrl.triggered is True
    assert ctrl.trigger_source == "kalshi"

    assert not ctrl.notify("polymarket", current_primary=("e" * 40, "f" * 40))


def test_live_blend_refresher_notifies_restart_hook_only_on_identity_changed():
    now = [0.0]
    ctrl = IdentityChangedRestartController(min_uptime_s=60.0, clock=lambda: now[0])
    register_identity_changed_controller(ctrl)
    try:
        refresher = LiveBlendRefresher("kalshi")
        refresher._schedule_preview_authority_marker = lambda _reason: None
        now[0] = 120.0

        other = SimpleNamespace(halt_reason="guard_refused")
        refresher._note_preview_authority_stopped("claim", other)
        assert not ctrl.restart_event.is_set()

        changed = SimpleNamespace(halt_reason="identity_changed")
        refresher._note_preview_authority_stopped("publish", changed)
        assert ctrl.restart_event.is_set()
        assert ctrl.trigger_source == "kalshi"
    finally:
        register_identity_changed_controller(None)


@pytest.mark.asyncio
async def test_run_venue_cleanly_drains_and_exits_on_identity_changed(monkeypatch):
    callbacks = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        loop, "add_signal_handler", lambda sig, cb: callbacks.update({sig: cb})
    )
    monkeypatch.setattr(
        loop, "remove_signal_handler", lambda sig: callbacks.pop(sig, None)
    )

    now = [0.0]
    ctrl = IdentityChangedRestartController(min_uptime_s=60.0, clock=lambda: now[0])
    monkeypatch.setattr(
        "app.utils.dnpl_restart_signal.IdentityChangedRestartController",
        lambda **_kw: ctrl,
    )

    drained = []
    ready = asyncio.Event()
    count = [0]

    def arm(name):
        async def _run():
            count[0] += 1
            if count[0] == 3:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                drained.append(name)

        return _run

    monkeypatch.setattr(runner, "run_kalshi", arm("kalshi"))
    monkeypatch.setattr(runner, "run_kalshi_shadow", arm("kalshi_shadow"))

    async def beat(arms):
        await arm("heartbeat")()

    monkeypatch.setattr(runner, "heartbeat", beat)
    task = asyncio.create_task(runner.run_venue("kalshi"))
    await asyncio.wait_for(ready.wait(), 2.0)

    now[0] = 65.0
    assert notify_preview_identity_changed("kalshi") is True
    await asyncio.wait_for(task, 2.0)
    assert sorted(drained) == ["heartbeat", "kalshi", "kalshi_shadow"]
    assert get_identity_changed_controller() is None


@pytest.mark.asyncio
async def test_main_drains_and_exits_on_identity_changed(monkeypatch):
    now = [0.0]
    ctrl = IdentityChangedRestartController(min_uptime_s=60.0, clock=lambda: now[0])
    monkeypatch.setattr(
        "app.utils.dnpl_restart_signal.IdentityChangedRestartController",
        lambda **_kw: ctrl,
    )

    drained = []
    ready = asyncio.Event()
    count = [0]

    def arm(name):
        async def _run():
            count[0] += 1
            if count[0] == 5:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                drained.append(name)

        return _run

    for name in (
        "kalshi",
        "polymarket",
        "kalshi_shadow",
        "polymarket_shadow",
        "heartbeat",
    ):
        target = f"run_{name}" if name != "heartbeat" else "heartbeat"
        monkeypatch.setattr(runner, target, arm(name))

    task = asyncio.create_task(runner.main())
    await asyncio.wait_for(ready.wait(), 2.0)
    now[0] = 65.0
    assert notify_preview_identity_changed("polymarket") is True
    await asyncio.wait_for(task, 2.0)
    assert len(drained) == 5
    assert get_identity_changed_controller() is None


@pytest.mark.asyncio
async def test_supervise_venues_exits_zero_on_clean_child_restart(monkeypatch):
    callbacks = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        loop, "add_signal_handler", lambda sig, cb: callbacks.update({sig: cb})
    )
    monkeypatch.setattr(
        loop, "remove_signal_handler", lambda sig: callbacks.pop(sig, None)
    )

    children = []
    ready = asyncio.Event()

    class _Child:
        def __init__(self, pid):
            self.pid = pid
            self.returncode = None
            self.terms = 0
            self.exited = asyncio.Event()

        def exit(self, code):
            self.returncode = code
            self.exited.set()

        def terminate(self):
            self.terms += 1
            self.exit(0)

        def kill(self):
            self.exit(-9)

        async def wait(self):
            await self.exited.wait()
            return self.returncode

    async def spawn(*_cmd):
        child = _Child(100 + len(children))
        children.append(child)
        if len(children) == 2:
            ready.set()
        return child

    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(runner.supervise_venues())
    await asyncio.wait_for(ready.wait(), 2.0)
    children[0].exit(0)
    assert await asyncio.wait_for(task, 2.0) == 0
    assert children[1].terms == 1


@pytest.mark.asyncio
async def test_entrypoint_invokes_startup_rebind_and_propagates_latch(monkeypatch):
    called = []

    async def fake_rebind():
        called.append("rebind")

    async def fake_supervise():
        called.append("supervise")
        return 0

    monkeypatch.setenv("WS_VENUE_PROCESSES", "1")
    monkeypatch.setattr(runner, "run_startup_auto_rebind", fake_rebind)
    monkeypatch.setattr(runner, "supervise_venues", fake_supervise)
    assert await runner.entrypoint() == 0
    assert called == ["rebind", "supervise"]

    assert parse_failed_primary(f"{'a' * 40}:{'b' * 40}") == ("a" * 40, "b" * 40)
    assert parse_failed_primary("not-a-primary") is None
    assert FAILED_PRIMARY_ENV == "_DNPL_FAILED_PRIMARY"


@pytest.mark.asyncio
async def test_api_health_exposes_auto_rebind_fields_without_breaking_on_failure():
    class _Conn:
        async def execute(self, *_args, **_kwargs):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _Engine:
        def connect(self):
            return _Conn()

    fake_redis = SimpleNamespace(ping=lambda: True)
    fake_preview_health = {
        "stop_reported": False,
        "window_s": 300,
        "bound": True,
        "sources": {},
    }

    with (
        patch("app.services.database.engine", _Engine()),
        patch("app.tasks.redis_state.get_redis_client", return_value=fake_redis),
        patch(
            "app.utils.dnpl_authority_registry.read_preview_authority_health",
            return_value=dict(fake_preview_health),
        ),
        patch(
            "app.services.dnpl_auto_rebind.read_auto_rebind_health",
            AsyncMock(return_value=("2025-01-15T22:00:00+00:00", 2)),
        ),
    ):
        resp = await health_route.api_health_check()

    body = json.loads(resp.body)
    assert (
        body["preview_authority"]["last_auto_rebind_at"] == "2025-01-15T22:00:00+00:00"
    )
    assert body["preview_authority"]["auto_rebind_count_24h"] == 2
    assert body["dnpl_all_preview_sources_bound"] is True

    # Only one source bound -> preview_authority.bound is False -> top-level False.
    partial_health = dict(fake_preview_health, bound=False)
    with (
        patch("app.services.database.engine", _Engine()),
        patch("app.tasks.redis_state.get_redis_client", return_value=fake_redis),
        patch(
            "app.utils.dnpl_authority_registry.read_preview_authority_health",
            return_value=partial_health,
        ),
        patch(
            "app.services.dnpl_auto_rebind.read_auto_rebind_health",
            AsyncMock(return_value=(None, 0)),
        ),
    ):
        resp_partial = await health_route.api_health_check()
    assert json.loads(resp_partial.body)["dnpl_all_preview_sources_bound"] is False

    # Redis / preview health unavailable -> top-level None.
    with (
        patch("app.services.database.engine", _Engine()),
        patch("app.tasks.redis_state.get_redis_client", return_value=fake_redis),
        patch(
            "app.utils.dnpl_authority_registry.read_preview_authority_health",
            return_value=None,
        ),
    ):
        resp_none = await health_route.api_health_check()
    assert json.loads(resp_none.body)["dnpl_all_preview_sources_bound"] is None

    # DB down -> auto_rebind_count_24h is None (not 0).
    class _BrokenConn:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("db down")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _BrokenEngine:
        def connect(self):
            return _BrokenConn()

    with (
        patch("app.services.database.engine", _BrokenEngine()),
        patch("app.tasks.redis_state.get_redis_client", return_value=fake_redis),
        patch(
            "app.utils.dnpl_authority_registry.read_preview_authority_health",
            return_value=dict(fake_preview_health),
        ),
    ):
        resp_db_down = await health_route.api_health_check()
    body_db_down = json.loads(resp_db_down.body)
    assert body_db_down["preview_authority"]["last_auto_rebind_at"] is None
    assert body_db_down["preview_authority"]["auto_rebind_count_24h"] is None

    # read_auto_rebind_health raises -> auto_rebind_count_24h is None (not 0).
    with (
        patch("app.services.database.engine", _Engine()),
        patch("app.tasks.redis_state.get_redis_client", return_value=fake_redis),
        patch(
            "app.utils.dnpl_authority_registry.read_preview_authority_health",
            return_value=dict(fake_preview_health),
        ),
        patch(
            "app.services.dnpl_auto_rebind.read_auto_rebind_health",
            AsyncMock(side_effect=RuntimeError("health read failed")),
        ),
    ):
        resp_err = await health_route.api_health_check()
    body_err = json.loads(resp_err.body)
    assert body_err["preview_authority"]["last_auto_rebind_at"] is None
    assert body_err["preview_authority"]["auto_rebind_count_24h"] is None


@pytest.mark.asyncio
async def test_read_auto_rebind_health_bounds_slow_db_and_caches_30s():
    import time
    from datetime import datetime, timezone
    from app.services.dnpl_auto_rebind import (
        read_auto_rebind_health,
        reset_auto_rebind_health_cache_for_tests,
    )

    reset_auto_rebind_health_cache_for_tests()
    slow_calls = [0]

    class _CountingSlowConn:
        async def execute(self, *_args, **_kwargs):
            slow_calls[0] += 1
            await asyncio.sleep(1.0)
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _CountingSlowEngine:
        def connect(self):
            return _CountingSlowConn()

    t0 = time.monotonic()
    with patch("app.services.database.engine", _CountingSlowEngine()):
        res = await read_auto_rebind_health(timeout_s=0.05)
        res_cached = await read_auto_rebind_health(timeout_s=0.05)
    assert res == (None, None)
    assert res_cached == (None, None)
    assert slow_calls[0] == 1
    assert time.monotonic() - t0 < 0.3

    calls = [0]
    ts = datetime(2025, 1, 15, 22, 0, 0, tzinfo=timezone.utc)

    class _FastRes:
        def mappings(self):
            return self

        def one_or_none(self):
            return {"last_at": ts, "count_24h": 3}

    class _FastConn:
        async def execute(self, *_args, **_kwargs):
            calls[0] += 1
            return _FastRes()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _FastEngine:
        def connect(self):
            return _FastConn()

    reset_auto_rebind_health_cache_for_tests()
    with patch("app.services.database.engine", _FastEngine()):
        assert await read_auto_rebind_health() == (ts.isoformat(), 3)
        assert await read_auto_rebind_health() == (ts.isoformat(), 3)
    assert calls[0] == 1
    reset_auto_rebind_health_cache_for_tests()


def test_cli_main_latches_stay_committed_on_error_and_uncertain_without_primary(
    capsys, monkeypatch
):
    from app.services import dnpl_auto_rebind as rebind_mod

    for res, expected_latch in (
        (
            rebind_mod.AutoRebindResult(
                status="error", reason="error:TimeoutError", primary=None
            ),
            STAY_COMMITTED_SENTINEL,
        ),
        (
            rebind_mod.AutoRebindResult(
                status="uncertain", reason="uncertain:prepare", primary=None
            ),
            STAY_COMMITTED_SENTINEL,
        ),
        (
            rebind_mod.AutoRebindResult(
                status="uncertain",
                reason="uncertain:arm",
                primary=("a" * 40, "b" * 40),
            ),
            format_primary(("a" * 40, "b" * 40)),
        ),
    ):
        async def _fake_startup(_res=res):
            return _res

        monkeypatch.setattr(rebind_mod, "maybe_auto_rebind_on_startup", _fake_startup)
        assert rebind_mod._cli_main() == 0
        payload = json.loads(capsys.readouterr().out.strip())
        assert payload["failed_primary"] == expected_latch


@pytest.mark.asyncio
async def test_startup_error_timeout_and_nonzero_exit_suppress_restart_after_uptime(
    monkeypatch,
):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)

    class _FakeProc:
        def __init__(self, stdout: bytes, returncode: int = 0, hang: bool = False):
            self._stdout = stdout
            self.returncode = returncode
            self._hang = hang
            self.killed = False

        async def communicate(self):
            if self._hang:
                await asyncio.sleep(30.0)
            return self._stdout, b""

        def kill(self):
            self.killed = True
            self.returncode = -9

        async def wait(self):
            return self.returncode

    # 1. Error startup JSON with failed_primary=None latches stay_committed.
    error_payload = json.dumps(
        {"status": "error", "reason": "error:TimeoutError", "failed_primary": None}
    ).encode()
    monkeypatch.setattr(
        runner.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=_FakeProc(error_payload, returncode=0)),
    )
    summary = await runner.run_startup_auto_rebind()
    assert summary is not None and summary["status"] == "error"
    assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
    assert is_stay_committed_latch(runner.os.getenv(FAILED_PRIMARY_ENV)) is True

    now = [1000.0]
    with patch("app.utils.dnpl_restart_signal.time.monotonic", lambda: now[0]):
        ctrl, task = runner._arm_identity_changed_restart()
        try:
            assert ctrl is not None and task is not None
            now[0] = 1120.0
            assert (
                ctrl.notify("kalshi", current_primary=("c" * 40, "d" * 40)) is False
            )
            assert not ctrl.restart_event.is_set()
        finally:
            if task is not None:
                task.cancel()
            runner._disarm_identity_changed_restart(ctrl)

    # 2. Subprocess timeout latches stay_committed and suppresses exit.
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
    hanging = _FakeProc(b"", hang=True)
    real_wait_for = asyncio.wait_for

    async def _fast_timeout(coro, timeout):
        return await real_wait_for(coro, timeout=0.01)

    monkeypatch.setattr(
        runner.asyncio, "create_subprocess_exec", AsyncMock(return_value=hanging)
    )
    monkeypatch.setattr(runner.asyncio, "wait_for", _fast_timeout)
    assert await runner.run_startup_auto_rebind() is None
    assert hanging.killed is True
    assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL

    # 3. Non-zero exit latches stay_committed even if stdout looked healthy.
    monkeypatch.setattr(runner.asyncio, "wait_for", real_wait_for)
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
    ok_payload = json.dumps(
        {"status": "bound", "reason": "bound", "failed_primary": None}
    ).encode()
    monkeypatch.setattr(
        runner.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=_FakeProc(ok_payload, returncode=1)),
    )
    assert await runner.run_startup_auto_rebind() is None
    assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
