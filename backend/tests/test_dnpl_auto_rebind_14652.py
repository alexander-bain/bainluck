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


def _generate_loopback_tls_cert(tmp_path, name: str, san_dns: str):
    """Create an ephemeral self-signed CA-capable cert/key pair for loopback TLS tests."""
    import subprocess

    cert_path = tmp_path / f"{name}.pem"
    key_path = tmp_path / f"{name}.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-sha256",
            "-days",
            "1",
            "-subj",
            f"/CN={san_dns}",
            "-addext",
            f"subjectAltName=DNS:{san_dns}",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
        ],
        check=True,
        capture_output=True,
    )
    return cert_path, key_path


async def _read_resp_command(reader: asyncio.StreamReader) -> list[bytes] | None:
    line = await reader.readline()
    if not line:
        return None
    if line.startswith(b"*"):
        count = int(line[1:].strip())
        parts: list[bytes] = []
        for _ in range(count):
            bulk_hdr = await reader.readline()
            if not bulk_hdr.startswith(b"$"):
                return None
            length = int(bulk_hdr[1:].strip())
            data = await reader.readexactly(length)
            await reader.readexactly(2)  # trailing \r\n
            parts.append(data)
        return parts
    return line.strip().split()


def _loopback_redis_tls_server(cert_path, key_path, *, run_id: str, replid: str):
    """Async context manager serving minimal RESP2/RESP3 PING/INFO over loopback TLS."""
    import ssl
    from contextlib import asynccontextmanager

    info_body = (
        f"# Server\r\nrun_id:{run_id}\r\n"
        f"# Replication\r\nrole:master\r\nmaster_replid:{replid}\r\n"
    ).encode("ascii")

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while True:
                cmd = await _read_resp_command(reader)
                if not cmd:
                    break
                op = cmd[0].upper()
                if op == b"PING":
                    writer.write(b"+PONG\r\n")
                elif op == b"HELLO":
                    writer.write(
                        b"%2\r\n$5\r\nproto\r\n:3\r\n$7\r\nversion\r\n$5\r\n7.2.4\r\n"
                    )
                elif op == b"CLIENT":
                    writer.write(b"+OK\r\n")
                elif op == b"INFO":
                    writer.write(f"${len(info_body)}\r\n".encode("ascii") + info_body + b"\r\n")
                elif op == b"QUIT":
                    writer.write(b"+OK\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"-ERR unsupported test command\r\n")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, OSError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, ssl.SSLError, OSError):
                pass

    @asynccontextmanager
    async def _serve():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        server = await asyncio.start_server(_handle, "127.0.0.1", 0, ssl=ctx)
        port = server.sockets[0].getsockname()[1]
        try:
            yield port
        finally:
            server.close()
            await server.wait_closed()

    return _serve()


def _install_stub_pg(monkeypatch, rebind_mod, *, authority=None):
    """Stub only SQLAlchemy PG engine/sessions so owned Redis TLS runs for real."""
    from uuid import uuid4

    from app.services.dnpl_authority import Authority

    class _StubResult:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def one_or_none(self):
            return self._row

    class _StubSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

        async def execute(self, stmt, *_args, **_kwargs):
            sql = str(stmt)
            if "FROM dnpl_authority" in sql and authority is not None:
                return _StubResult(
                    {
                        "protocol": authority.protocol,
                        "incarnation": authority.incarnation,
                        "namespace": authority.namespace,
                        "operation_id": authority.operation_id,
                        "state": authority.state,
                        "redis_run_id": authority.redis_run_id,
                        "redis_master_replid": authority.redis_master_replid,
                        "policy_fingerprint": authority.policy_fingerprint,
                    }
                )
            return _StubResult(None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _StubEngine:
        async def dispose(self):
            return None

    monkeypatch.setattr(rebind_mod, "create_async_engine", lambda *_a, **_kw: _StubEngine())
    monkeypatch.setattr(
        rebind_mod,
        "async_sessionmaker",
        lambda *_a, **_kw: (lambda: _StubSession()),
    )
    return Authority(
        protocol=3,
        incarnation=3,
        namespace=uuid4(),
        operation_id=uuid4(),
        state="ready",
        redis_run_id="a" * 40,
        redis_master_replid="b" * 40,
        policy_fingerprint="test-policy-fp",
    )


async def _feed_cli_payload_to_runner(monkeypatch, rebind_mod, capsys, result):
    def _fake_run(coro):
        coro.close()
        return result

    monkeypatch.setattr(rebind_mod.asyncio, "run", _fake_run)
    assert rebind_mod._cli_main() == 0
    cli_out = capsys.readouterr().out.strip()
    payload = json.loads(cli_out)

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return cli_out.encode(), b""

    monkeypatch.setattr(
        runner.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=_FakeProc()),
    )
    summary = await runner.run_startup_auto_rebind()
    return payload, summary


@pytest.mark.asyncio
async def test_startup_rebind_tls_refuses_untrusted_cert_and_keeps_committed_delivery(
    tmp_path, monkeypatch, capsys
):
    """#14652 / #14866 case 1: cert absent from local trust store fails closed."""
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.services import dnpl_auto_rebind as rebind_mod

    server_cert, server_key = _generate_loopback_tls_cert(tmp_path, "server", "localhost")
    unrelated_ca, _ = _generate_loopback_tls_cert(tmp_path, "unrelated", "other-ca.invalid")
    monkeypatch.setenv("SSL_CERT_FILE", str(unrelated_ca))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
    _install_stub_pg(monkeypatch, rebind_mod)

    async with _loopback_redis_tls_server(
        server_cert, server_key, run_id="a" * 40, replid="b" * 40
    ) as port:
        redis_url = f"rediss://localhost:{port}/0"
        monkeypatch.setenv("REDIS_URL", redis_url)

        with pytest.raises(RedisConnectionError) as exc_info:
            async with rebind_mod._open_rebind_clients(redis_url=redis_url):
                pytest.fail("untrusted self-signed cert must not pass TLS verification")
        assert "certificate verify failed" in str(exc_info.value).lower()

        result = await rebind_mod.maybe_auto_rebind_on_startup(
            redis_url=redis_url, policy_fingerprint="test-policy-fp"
        )
        assert result.status == "error"
        assert result.failed is True
        assert result.reason == "error:ConnectionError"

    payload, summary = await _feed_cli_payload_to_runner(
        monkeypatch, rebind_mod, capsys, result
    )
    assert payload["failed_primary"] == STAY_COMMITTED_SENTINEL
    assert summary is not None and summary["status"] == "error"
    assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
    assert is_stay_committed_latch(runner.os.getenv(FAILED_PRIMARY_ENV)) is True
    # Confirm restart stays suppressed so committed WS delivery continues.
    now = [1000.0]
    with patch("app.utils.dnpl_restart_signal.time.monotonic", lambda: now[0]):
        ctrl, task = runner._arm_identity_changed_restart()
        try:
            now[0] = 1120.0
            assert ctrl is not None and task is not None
            assert ctrl.notify("kalshi", current_primary=("c" * 40, "d" * 40)) is False
            assert not ctrl.restart_event.is_set()
        finally:
            if task is not None:
                task.cancel()
            runner._disarm_identity_changed_restart(ctrl)


@pytest.mark.asyncio
async def test_startup_rebind_tls_passes_with_trusted_cert_and_matching_hostname(
    tmp_path, monkeypatch, capsys
):
    """#14652 / #14866 case 2: independently trusted cert + matching host allows clean startup."""
    from uuid import uuid4

    from app.services import dnpl_auto_rebind as rebind_mod
    from app.services.dnpl_authority import Authority

    run_id, replid = "a" * 40, "b" * 40
    server_cert, server_key = _generate_loopback_tls_cert(tmp_path, "server", "localhost")
    monkeypatch.setenv("SSL_CERT_FILE", str(server_cert))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    # Simulate a prior transport failure latch cleared after repair.
    monkeypatch.setenv(FAILED_PRIMARY_ENV, STAY_COMMITTED_SENTINEL)
    ready_auth = Authority(
        protocol=3,
        incarnation=3,
        namespace=uuid4(),
        operation_id=uuid4(),
        state="ready",
        redis_run_id=run_id,
        redis_master_replid=replid,
        policy_fingerprint="test-policy-fp",
    )
    _install_stub_pg(monkeypatch, rebind_mod, authority=ready_auth)

    async with _loopback_redis_tls_server(
        server_cert, server_key, run_id=run_id, replid=replid
    ) as port:
        redis_url = f"rediss://localhost:{port}/0"
        monkeypatch.setenv("REDIS_URL", redis_url)

        async with rebind_mod._open_rebind_clients(redis_url=redis_url) as (_, client, _):
            assert await client.ping() is True

        result = await rebind_mod.maybe_auto_rebind_on_startup(
            redis_url=redis_url, policy_fingerprint="test-policy-fp"
        )
        assert result.status == "noop"
        assert result.reason == "already_bound"
        assert result.failed is False
        assert result.primary == (run_id, replid)

    payload, summary = await _feed_cli_payload_to_runner(
        monkeypatch, rebind_mod, capsys, result
    )
    assert payload["failed_primary"] is None
    assert summary is not None and summary["status"] == "noop"
    assert runner.os.getenv(FAILED_PRIMARY_ENV) is None


@pytest.mark.asyncio
async def test_startup_rebind_tls_refuses_wrong_hostname_and_keeps_committed_delivery(
    tmp_path, monkeypatch, capsys
):
    """#14652 / #14866 case 3: trusted cert for wrong hostname fails closed."""
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.services import dnpl_auto_rebind as rebind_mod

    wrong_cert, wrong_key = _generate_loopback_tls_cert(
        tmp_path, "wrong-host", "wrong-host.invalid"
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(wrong_cert))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
    _install_stub_pg(monkeypatch, rebind_mod)

    async with _loopback_redis_tls_server(
        wrong_cert, wrong_key, run_id="a" * 40, replid="b" * 40
    ) as port:
        redis_url = f"rediss://localhost:{port}/0"
        monkeypatch.setenv("REDIS_URL", redis_url)

        with pytest.raises(RedisConnectionError) as exc_info:
            async with rebind_mod._open_rebind_clients(redis_url=redis_url):
                pytest.fail("wrong-hostname cert must not pass TLS verification")
        err_text = str(exc_info.value).lower()
        assert "hostname" in err_text or "ip address" in err_text

        result = await rebind_mod.maybe_auto_rebind_on_startup(
            redis_url=redis_url, policy_fingerprint="test-policy-fp"
        )
        assert result.status == "error"
        assert result.failed is True
        assert result.reason == "error:ConnectionError"

    payload, summary = await _feed_cli_payload_to_runner(
        monkeypatch, rebind_mod, capsys, result
    )
    assert payload["failed_primary"] == STAY_COMMITTED_SENTINEL
    assert summary is not None and summary["status"] == "error"
    assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
    assert is_stay_committed_latch(runner.os.getenv(FAILED_PRIMARY_ENV)) is True
    # Confirm restart stays suppressed so committed WS delivery continues.
    now = [1000.0]
    with patch("app.utils.dnpl_restart_signal.time.monotonic", lambda: now[0]):
        ctrl, task = runner._arm_identity_changed_restart()
        try:
            now[0] = 1120.0
            assert ctrl is not None and task is not None
            assert ctrl.notify("kalshi", current_primary=("c" * 40, "d" * 40)) is False
            assert not ctrl.restart_event.is_set()
        finally:
            if task is not None:
                task.cancel()
            runner._disarm_identity_changed_restart(ctrl)


@pytest.mark.asyncio
async def test_startup_rebind_emits_sanitized_failure_signal_on_every_off_path(
    monkeypatch, caplog
):
    """#14866 Call 479: every path leaving previews off emits one sanitized ERROR signal."""
    import logging

    secret_url = "rediss://user:topsecret@bad-host.invalid:6379/0"
    secret_primary = f"{'a' * 40}:{'b' * 40}"
    raw_exc_text = f"boom connecting to {secret_url} for {secret_primary}"

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("REDIS_URL", secret_url)

    cases = [
        (
            "error",
            {"rc": 0, "stdout": json.dumps({"status": "error", "reason": "error:ConnectionError", "failed_primary": STAY_COMMITTED_SENTINEL})},
            "error",
            "error:ConnectionError",
            "stay_committed",
        ),
        (
            "refused",
            {"rc": 0, "stdout": json.dumps({"status": "refused", "reason": "flap_cooldown_300s", "failed_primary": secret_primary})},
            "refused",
            "flap_cooldown_300s",
            "failed_primary",
        ),
        (
            "uncertain",
            {"rc": 0, "stdout": json.dumps({"status": "uncertain", "reason": "uncertain:prepare", "failed_primary": secret_primary})},
            "uncertain",
            "uncertain:prepare",
            "failed_primary",
        ),
        (
            "unknown_status",
            {"rc": 0, "stdout": json.dumps({"status": "mystery", "reason": raw_exc_text, "failed_primary": None})},
            "unknown_status",
            "unspecified",
            "stay_committed",
        ),
        (
            "reason_with_hex40",
            {"rc": 0, "stdout": json.dumps({"status": "refused", "reason": "a" * 40, "failed_primary": secret_primary})},
            "refused",
            "unspecified",
            "failed_primary",
        ),
        ("missing_output", {"rc": 0, "stdout": "\n   \n"}, "missing_output", "empty_stdout", "stay_committed"),
        ("malformed_output", {"rc": 0, "stdout": f"not-json {secret_url}"}, "malformed_output", "invalid_json", "stay_committed"),
        ("abnormal_exit", {"rc": 2, "stdout": secret_url}, "abnormal_exit", "exit_2", "stay_committed"),
        ("timeout", {"timeout": True}, "timeout", "subprocess_timeout", "stay_committed"),
        ("spawn_error", {"spawn_exc": RuntimeError(raw_exc_text)}, "spawn_error", "RuntimeError", "stay_committed"),
    ]

    for label, spec, exp_code, exp_reason, exp_latch in cases:
        caplog.clear()
        monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)

        if "spawn_exc" in spec:
            monkeypatch.setattr(
                runner.asyncio,
                "create_subprocess_exec",
                AsyncMock(side_effect=spec["spawn_exc"]),
            )
        else:
            class _Proc:
                returncode = spec.get("rc", 0)
                killed = False

                def kill(self):
                    self.killed = True

                async def wait(self):
                    return -9 if self.killed else self.returncode

                async def communicate(self):
                    if spec.get("timeout"):
                        raise asyncio.TimeoutError()
                    return spec["stdout"].encode(), b""

            monkeypatch.setattr(
                runner.asyncio,
                "create_subprocess_exec",
                AsyncMock(return_value=_Proc()),
            )

        with caplog.at_level(logging.ERROR, logger="ws_runner"):
            await runner.run_startup_auto_rebind()

        off_records = [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_OFF_PREFIX in rec.getMessage()
        ]
        assert len(off_records) == 1, f"{label}: expected 1 signal, got {off_records}"
        msg = off_records[0].getMessage()
        assert off_records[0].levelno == logging.ERROR
        assert (
            msg
            == f"DNPL_STARTUP_REBIND_OFF code={exp_code} reason={exp_reason} latch={exp_latch} fallback_mode=committed_only"
        ), f"{label}: unexpected msg {msg!r}"
        # Never leak raw URL, credentials, exception text, or 40-hex primary IDs,
        # and never claim committed delivery is already active before children launch.
        joined = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "committed_delivery=active" not in joined
        assert "topsecret" not in joined
        assert "bad-host.invalid" not in joined
        assert secret_url not in joined
        assert "a" * 40 not in joined
        assert "b" * 40 not in joined

    # Missing required configuration emits a sanitized ERROR failure signal and latches stay_committed.
    for db_val, redis_val, exp_reason in (
        (None, secret_url, "missing_database_url"),
        ("postgresql://u:p@localhost/db", None, "missing_redis_url"),
        (None, None, "missing_database_and_redis_url"),
    ):
        caplog.clear()
        monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
        if db_val is None:
            monkeypatch.delenv("DATABASE_URL", raising=False)
        else:
            monkeypatch.setenv("DATABASE_URL", db_val)
        if redis_val is None:
            monkeypatch.delenv("REDIS_URL", raising=False)
        else:
            monkeypatch.setenv("REDIS_URL", redis_val)
        with caplog.at_level(logging.ERROR, logger="ws_runner"):
            res = await runner.run_startup_auto_rebind()
        assert res is None
        assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
        off_records = [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_OFF_PREFIX in rec.getMessage()
        ]
        assert len(off_records) == 1
        assert (
            off_records[0].getMessage()
            == f"DNPL_STARTUP_REBIND_OFF code=missing_config reason={exp_reason} latch=stay_committed fallback_mode=committed_only"
        )
        assert "topsecret" not in off_records[0].getMessage()
        assert "committed_delivery=active" not in off_records[0].getMessage()

    # Restore env for subsequent subprocess checks.
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("REDIS_URL", secret_url)

    # Deliberate disabled mode emits INFO DNPL_STARTUP_REBIND_DISABLED (never ERROR OFF) and latches.
    for dis_status, dis_reason in (
        ("disabled", "disabled"),
        ("refused", "disabled_or_seed"),
    ):
        caplog.clear()
        monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)

        class _DisProc:
            returncode = 0

            async def communicate(self):
                return (
                    json.dumps(
                        {
                            "status": dis_status,
                            "reason": dis_reason,
                            "failed_primary": STAY_COMMITTED_SENTINEL if dis_status == "refused" else None,
                        }
                    ).encode(),
                    b"",
                )

        monkeypatch.setattr(
            runner.asyncio,
            "create_subprocess_exec",
            AsyncMock(return_value=_DisProc()),
        )
        with caplog.at_level(logging.INFO, logger="ws_runner"):
            res = await runner.run_startup_auto_rebind()
        assert res is not None and res["status"] == dis_status
        assert runner.os.getenv(FAILED_PRIMARY_ENV) == STAY_COMMITTED_SENTINEL
        assert not [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_OFF_PREFIX in rec.getMessage()
        ]
        dis_records = [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_DISABLED_PREFIX in rec.getMessage()
        ]
        assert len(dis_records) == 1
        assert dis_records[0].levelno == logging.INFO
        assert (
            dis_records[0].getMessage()
            == f"DNPL_STARTUP_REBIND_DISABLED reason={dis_reason} fallback_mode=committed_only"
        )

    # Healthy bound/noop paths emit ZERO OFF or DISABLED signals and clear latch.
    for ok_status in ("bound", "noop"):
        caplog.clear()
        monkeypatch.setenv(FAILED_PRIMARY_ENV, STAY_COMMITTED_SENTINEL)

        class _OkProc:
            returncode = 0

            async def communicate(self):
                return json.dumps({"status": ok_status, "reason": ok_status, "failed_primary": None}).encode(), b""

        monkeypatch.setattr(
            runner.asyncio,
            "create_subprocess_exec",
            AsyncMock(return_value=_OkProc()),
        )
        with caplog.at_level(logging.INFO, logger="ws_runner"):
            res = await runner.run_startup_auto_rebind()
        assert res is not None and res["status"] == ok_status
        assert runner.os.getenv(FAILED_PRIMARY_ENV) is None
        assert not [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_OFF_PREFIX in rec.getMessage()
        ]
        assert not [
            rec for rec in caplog.records if runner.DNPL_STARTUP_REBIND_DISABLED_PREFIX in rec.getMessage()
        ]


@pytest.mark.asyncio
async def test_supervise_venues_two_children_drain_once_on_primary_change_and_survive_refusal(
    tmp_path, monkeypatch
):
    """#14866 Call 479: real 2-child supervise_venues() drains once on switch & survives refusal."""
    import os
    from pathlib import Path
    import signal

    backend_dir = str(Path(__file__).resolve().parents[1])
    child_script = tmp_path / "supervised_venue_child.py"
    child_script.write_text(
        f"""
import argparse, asyncio, json, os, signal, sys
from pathlib import Path
sys.path.insert(0, {backend_dir!r})
from app.utils.dnpl_restart_signal import (
    FAILED_PRIMARY_ENV,
    IdentityChangedRestartController,
    is_stay_committed_latch,
    parse_failed_primary,
)

def record(log_path, event):
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\\n")
        f.flush()

async def run(venue, state_dir, mode):
    log_path = Path(state_dir) / f"{{venue}}.jsonl"
    raw_latch = os.getenv(FAILED_PRIMARY_ENV)
    now = [1000.0]
    ctrl = IdentityChangedRestartController(
        min_uptime_s=60.0,
        clock=lambda: now[0],
        latched_failed_primary=parse_failed_primary(raw_latch),
        stay_committed=is_stay_committed_latch(raw_latch),
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    record(log_path, {{"venue": venue, "event": "started", "pid": os.getpid()}})
    (Path(state_dir) / f"{{venue}}.ready").write_text("ok")

    # Wait until both sibling children have started.
    for _ in range(100):
        if (Path(state_dir) / "kalshi.ready").exists() and (Path(state_dir) / "polymarket.ready").exists():
            break
        await asyncio.sleep(0.02)

    now[0] = 1120.0
    if mode == "switch":
        if venue == "kalshi":
            triggered = ctrl.notify("kalshi", current_primary=("c" * 40, "d" * 40))
            record(log_path, {{"venue": venue, "event": "notify", "triggered": triggered}})
            assert triggered is True
        else:
            await asyncio.wait_for(stop.wait(), timeout=5.0)
    else:
        for i in range(3):
            triggered = ctrl.notify(venue, current_primary=("c" * 40, "d" * 40))
            record(log_path, {{"venue": venue, "event": "committed", "seq": i, "triggered": triggered}})
            await asyncio.sleep(0.05)
        (Path(state_dir) / f"{{venue}}.refused_survived").write_text("ok")
        await asyncio.wait_for(stop.wait(), timeout=5.0)

    record(log_path, {{"venue": venue, "event": "drained"}})

parser = argparse.ArgumentParser()
parser.add_argument("--venue", required=True)
args = parser.parse_args()
asyncio.run(run(args.venue, os.environ["TEST_STATE_DIR"], os.environ["TEST_MODE"]))
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(runner, "__file__", str(child_script))

    # Case 1: primary change triggers clean drain-once on both children and parent returns 0.
    state_switch = tmp_path / "switch"
    state_switch.mkdir()
    monkeypatch.setenv("TEST_STATE_DIR", str(state_switch))
    monkeypatch.setenv("TEST_MODE", "switch")
    monkeypatch.delenv(FAILED_PRIMARY_ENV, raising=False)
    rc_switch = await runner.supervise_venues()
    assert rc_switch == 0
    for venue in ("kalshi", "polymarket"):
        events = [json.loads(line) for line in (state_switch / f"{venue}.jsonl").read_text().splitlines()]
        assert [e["event"] for e in events].count("drained") == 1
        assert [e["event"] for e in events].count("started") == 1
    k_events = [json.loads(line) for line in (state_switch / "kalshi.jsonl").read_text().splitlines()]
    assert any(e["event"] == "notify" and e["triggered"] is True for e in k_events)

    # Case 2: startup refusal latches stay_committed; both children keep committed delivery without restart loop.
    state_refused = tmp_path / "refused"
    state_refused.mkdir()
    monkeypatch.setenv("TEST_STATE_DIR", str(state_refused))
    monkeypatch.setenv("TEST_MODE", "refused")
    monkeypatch.setenv(FAILED_PRIMARY_ENV, STAY_COMMITTED_SENTINEL)

    sup_task = asyncio.create_task(runner.supervise_venues())
    try:
        for _ in range(150):
            if (state_refused / "kalshi.refused_survived").exists() and (state_refused / "polymarket.refused_survived").exists():
                break
            await asyncio.sleep(0.02)
        assert (state_refused / "kalshi.refused_survived").exists()
        assert (state_refused / "polymarket.refused_survived").exists()
        assert not sup_task.done(), "supervisor must not restart-loop on latched refusal"
        # Cleanly stop the supervisor with SIGTERM (same path as Heroku dyno shutdown).
        os.kill(os.getpid(), signal.SIGTERM)
        rc_refused = await asyncio.wait_for(sup_task, timeout=5.0)
    finally:
        if not sup_task.done():
            sup_task.cancel()
            await asyncio.gather(sup_task, return_exceptions=True)

    assert rc_refused == 0
    for venue in ("kalshi", "polymarket"):
        events = [json.loads(line) for line in (state_refused / f"{venue}.jsonl").read_text().splitlines()]
        committed = [e for e in events if e["event"] == "committed"]
        assert len(committed) == 3 and all(e["triggered"] is False for e in committed)
        assert [e["event"] for e in events].count("drained") == 1
