"""#15267: `preview-receipt` carries `error_at=` breakdown and admission read drops dead Redis."""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.dnpl_authority import Authority
from app.tasks import live_blend_refresh, redis_state
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.preview_receipt import PreviewReceipt
from app.utils.preview_reservations import ReservationPolicy
from app.utils.priority_lock import PriorityLock

RECEIPT_LOGGER = "app.utils.preview_receipt"
T0 = 1_700_000_040.0


class _Clock:
    def __init__(self) -> None:
        self.mono = 100.0
        self.wall = T0

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.wall += seconds


def _fields(line: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", line.split(": preview-receipt ", 1)[1]))


def _make_authority() -> Authority:
    return Authority(
        3,
        1,
        uuid4(),
        uuid4(),
        "ready",
        "a" * 40,
        "b" * 40,
        ReservationPolicy().fingerprint,
    )


def _make_client(*, fail_send: bool = False) -> tuple[SimpleNamespace, SimpleNamespace]:
    send_mock = AsyncMock(side_effect=ConnectionError("broken pipe")) if fail_send else AsyncMock()
    connection = SimpleNamespace(
        send_command=send_mock,
        read_response=AsyncMock(return_value=[1, []]),
        disconnect=AsyncMock(),
    )
    pool = SimpleNamespace(
        get_connection=AsyncMock(return_value=connection),
        release=AsyncMock(),
    )
    return SimpleNamespace(connection_pool=pool), connection


@pytest.mark.asyncio
async def test_admission_read_dead_connection_drops_client_and_emits_error_at_admission(
    caplog, monkeypatch
):
    caplog.set_level(logging.INFO, logger=RECEIPT_LOGGER)
    clock = _Clock()
    worker = LiveBlendRefresher("polymarket")
    worker._owns_preview_maintenance = False
    worker.preview_receipt = PreviewReceipt(
        "polymarket",
        worker._preview_receipt_counters,
        mono=lambda: clock.mono,
        wall=lambda: clock.wall,
    )

    bad_client, bad_conn = _make_client(fail_send=True)
    good_client, good_conn = _make_client(fail_send=False)
    clients = [bad_client, good_client]
    monkeypatch.setattr(redis_state, "get_async_redis_client", lambda: clients.pop(0))

    async def fake_read_ticket(call, source):
        await call("EVAL", "fake_sha", 0, source)
        return 42, []

    reg = SimpleNamespace(
        claim_lock=PriorityLock(),
        ledger=True,
        authority=_make_authority(),
        is_halted=False,
        halt_reason=None,
        unclaimed=lambda _source: False,
        read_ticket=fake_read_ticket,
    )
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)

    worker._roll_preview_receipt()  # opens minute at T0

    # Tick 1: admission read hits a dead Redis connection -> resets _redis, records error_at=admission
    first_ticket = await worker._preview_admission_read()
    assert first_ticket is None
    assert worker._redis is None
    bad_conn.disconnect.assert_awaited_once()

    # Tick 2: next tick gets a fresh client via get_async_redis_client() and succeeds
    second_ticket = await worker._preview_admission_read()
    assert second_ticket == 42
    assert worker._redis is good_client
    good_conn.disconnect.assert_not_awaited()

    clock.advance(60.0)
    worker._roll_preview_receipt()

    lines = [
        r.getMessage()
        for r in caplog.records
        if r.name == RECEIPT_LOGGER and "preview-receipt" in r.getMessage()
    ]
    assert len(lines) == 1
    f = _fields(lines[0])
    assert f["publish_errors"] == "1"
    assert f["capacity_error"] == "0"
    assert f["error_at"] == "admission:1"


def test_receipt_emits_sorted_error_at_pairs_and_dash_on_clean_minute(caplog):
    caplog.set_level(logging.INFO, logger=RECEIPT_LOGGER)
    clock = _Clock()
    worker = LiveBlendRefresher("kalshi")
    receipt = PreviewReceipt(
        "kalshi",
        worker._preview_receipt_counters,
        mono=lambda: clock.mono,
        wall=lambda: clock.wall,
    )
    receipt.roll()

    worker._record_preview_error("publish")
    worker._record_preview_error("admission")
    worker._record_preview_error("capacity")
    worker._record_preview_error("admission")
    clock.advance(60.0)
    receipt.roll()

    # Next minute has zero errors -> error_at=-
    clock.advance(60.0)
    receipt.roll()

    lines = [
        r.getMessage()
        for r in caplog.records
        if r.name == RECEIPT_LOGGER and "preview-receipt" in r.getMessage()
    ]
    assert len(lines) == 2
    first = _fields(lines[0])
    assert first["publish_errors"] == "4"
    assert first["error_at"] == "admission:2,capacity:1,publish:1"

    second = _fields(lines[1])
    assert second["publish_errors"] == "0"
    assert second["error_at"] == "-"


def test_all_preview_publish_errors_route_through_record_preview_error():
    """Guard: every preview_stats['publish_errors'] increment declares an error_at step."""
    path = Path(live_blend_refresh.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))

    direct_mutations: list[int] = []
    recorded_steps: set[str] = set()

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.fn: str | None = None

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            prev, self.fn = self.fn, node.name
            self.generic_visit(node)
            self.fn = prev

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            prev, self.fn = self.fn, node.name
            self.generic_visit(node)
            self.fn = prev

        def _is_preview_publish_errors_sub(self, node: ast.AST) -> bool:
            if not isinstance(node, ast.Subscript):
                return False
            attr = node.value
            if not (isinstance(attr, ast.Attribute) and attr.attr == "preview_stats"):
                return False
            sl = node.slice
            return isinstance(sl, ast.Constant) and sl.value == "publish_errors"

        def visit_AugAssign(self, node: ast.AugAssign) -> None:
            if self.fn != "_record_preview_error" and self._is_preview_publish_errors_sub(node.target):
                direct_mutations.append(node.lineno)
            self.generic_visit(node)

        def visit_Assign(self, node: ast.Assign) -> None:
            if self.fn != "_record_preview_error" and any(
                self._is_preview_publish_errors_sub(t) for t in node.targets
            ):
                # Allow dict initialization, disallow post-init mutations outside __init__
                if self.fn != "__init__":
                    direct_mutations.append(node.lineno)
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "_record_preview_error"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                recorded_steps.add(node.args[0].value)
            self.generic_visit(node)

    _Visitor().visit(tree)
    assert direct_mutations == []
    assert recorded_steps == {
        "admission",
        "capacity",
        "claim",
        "compose",
        "ledger_settle",
        "observation",
        "publish",
        "retire",
        "settle",
    }
