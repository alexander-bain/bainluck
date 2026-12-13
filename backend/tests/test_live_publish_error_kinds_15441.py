"""Guard tests for #15441: committed-frame publish_errors three-way split."""

from __future__ import annotations

import ast
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from redis.exceptions import ConnectionError, ResponseError

from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils.live_push import build_frame

BACKEND = Path(__file__).resolve().parents[1]


def _sample_frames(n: int) -> list[dict]:
    return [
        build_frame(
            event_id=i + 1,
            probability=0.55,
            source="polymarket",
            source_value=0.6,
            updated_at="2026-10-07T07:00:00+00:00",
            status="live",
            rev=i + 1,
        )
        for i in range(n)
    ]


class _ProtoRedis:
    def __init__(self, replies=None, *, send_side_effect=None) -> None:
        self.commands: list = []
        self.send_count = 0
        self.replies = iter(replies) if replies is not None else iter([])
        self.connection = SimpleNamespace(
            pack_commands=Mock(side_effect=list),
            send_packed_command=AsyncMock(side_effect=send_side_effect or self._send),
            read_response=AsyncMock(side_effect=self._read),
            disconnect=AsyncMock(),
        )
        self.connection_pool = SimpleNamespace(
            get_connection=AsyncMock(return_value=self.connection),
            release=AsyncMock(),
        )

    async def _send(self, cmds) -> None:
        self.send_count += 1
        self.commands.extend(cmds)

    async def _read(self):
        reply = next(self.replies)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def _make_refresher(client) -> LiveBlendRefresher:
    r = LiveBlendRefresher("polymarket")
    r._redis = client
    return r


@pytest.mark.asyncio
async def test_not_sent_only_on_pre_send_client_or_frame_failures(monkeypatch):
    # 1. Client/checkout failure before any command is sent.
    r = _make_refresher(None)
    monkeypatch.setattr(r, "_client", Mock(side_effect=RuntimeError("no redis")))
    await r._publish(_sample_frames(3))
    assert r.stats["publish_errors"] == 3
    assert r.stats["publish_errors_not_sent"] == 3
    assert r.stats["publish_errors_keep_failed"] == 0
    assert r.stats["publish_errors_unanswered"] == 0
    assert r.stats["published"] == 0

    # 2. Frame build failure raises only not_sent; healthy siblings publish cleanly.
    client = _ProtoRedis([0, 0])
    r2 = _make_refresher(client)
    batch = _sample_frames(3)
    batch[1]["bad"] = object()
    await r2._publish(batch)
    assert r2.stats["published"] == 2
    assert r2.stats["publish_errors"] == 1
    assert r2.stats["publish_errors_not_sent"] == 1
    assert r2.stats["publish_errors_keep_failed"] == 0
    assert r2.stats["publish_errors_unanswered"] == 0


@pytest.mark.asyncio
async def test_keep_failed_only_on_retention_error_after_publish():
    client = _ProtoRedis(
        [
            0,
            ResponseError("normal price replay retention failed after PUBLISH"),
            0,
        ]
    )
    r = _make_refresher(client)
    await r._publish(_sample_frames(3))
    assert client.send_count == 1
    assert r.stats["published"] == 2
    assert r.stats["publish_errors"] == 1
    assert r.stats["publish_errors_keep_failed"] == 1
    assert r.stats["publish_errors_not_sent"] == 0
    assert r.stats["publish_errors_unanswered"] == 0
    # Connection stays healthy when only keep-for-replay failed after PUBLISH.
    assert r._redis is client


@pytest.mark.asyncio
async def test_unanswered_after_send_does_not_retry_and_splits_unsent_chunks():
    # Batch of 40 frames splits into chunk 1 (32) and chunk 2 (8).
    # Chunk 1 sends all 32; 1st reply succeeds, 2nd reply raises TimeoutError.
    # Chunk 1's remaining 31 commands were sent and unanswered; chunk 2's 8 were never sent;
    # send_packed_command is called once (no retry).
    client = _ProtoRedis([0, TimeoutError("read timed out")])
    r = _make_refresher(client)
    await r._publish(_sample_frames(40))
    assert client.send_count == 1
    assert r.stats["published"] == 1
    assert r.stats["publish_errors_unanswered"] == 31
    assert r.stats["publish_errors_not_sent"] == 8
    assert r.stats["publish_errors_keep_failed"] == 0
    assert r.stats["publish_errors"] == 39
    assert (
        r.stats["publish_errors"]
        == r.stats["publish_errors_not_sent"]
        + r.stats["publish_errors_keep_failed"]
        + r.stats["publish_errors_unanswered"]
    )
    client.connection.disconnect.assert_awaited_once()

    # Pure send transport error on single chunk: every frame in that chunk is unanswered, no retry.
    broken = _ProtoRedis(send_side_effect=ConnectionError("reset by peer"))
    r2 = _make_refresher(broken)
    await r2._publish(_sample_frames(5))
    assert broken.connection.send_packed_command.await_count == 1
    assert r2.stats["publish_errors"] == 5
    assert r2.stats["publish_errors_unanswered"] == 5
    assert r2.stats["publish_errors_not_sent"] == 0
    assert r2.stats["publish_errors_keep_failed"] == 0


def test_ws_minute_lines_emit_publish_error_sum_and_three_kinds(caplog):
    from app.tasks import polymarket_ws as pm

    stats = {
        "price_updates": 1,
        "trade_updates": 0,
        "resolutions": 0,
        "errors": 0,
        "repeats_skipped": 0,
    }
    blend = {
        "stamped": 10,
        "no_reading": 2,
        "throttled": 0,
        "errors": 0,
        "publish_errors": 6,
        "publish_errors_not_sent": 1,
        "publish_errors_keep_failed": 2,
        "publish_errors_unanswered": 3,
    }
    with caplog.at_level(logging.INFO, logger=pm.logger.name):
        pm._log_stats_line(stats, {}, blend)
    (line,) = [r.getMessage() for r in caplog.records if "Polymarket WS:" in r.getMessage()]
    assert (
        "publish_errors=6 publish_not_sent=1 publish_keep_failed=2 publish_unanswered=3"
        in line
    )

    # Verify Kalshi WS minute log format carries the exact same four keys & args.
    tree = ast.parse((BACKEND / "app/tasks/kalshi_ws.py").read_text())
    (call,) = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
        and node.args[0].value.startswith("Kalshi WS: %d updates")
    ]
    fmt = call.args[0].value
    assert (
        "publish_errors=%d publish_not_sent=%d publish_keep_failed=%d publish_unanswered=%d"
        in fmt
    )
    unparsed = ast.unparse(call)
    for key in (
        "publish_errors",
        "publish_errors_not_sent",
        "publish_errors_keep_failed",
        "publish_errors_unanswered",
    ):
        assert key in unparsed
