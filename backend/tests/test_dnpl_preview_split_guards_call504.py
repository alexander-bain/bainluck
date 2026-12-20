"""Call 504 regression tests for the two Call 501 preview chunk-split guards.

Covers Coordinator #14652 comment 7881620933:
- Both feeds (kalshi, polymarket), first and last targets, asc/desc orders, and
  unsplittable oversized single-event tail groups (8 and 16 expired + 1 target)
  driven through real `refresh()` -> `_refresh_batch()` -> `_read_groups()` ->
  `_preview_before_stamp()` -> SQL `UPDATE` using `_RecordingSession`.
- One stamped update (and zero stamps when UPDATE returns no row).
- Direct `_prepare_ledger_previews` and `_publish_previews` oversized tails.
- Cached vs uncached retry clock (`RECEIPT_STAMP_FLOOR_S=20.0s` when live graph
  retained AND receipt arm is on vs `failed_retry_interval_s=5.0s` otherwise).
- Independent ordered committed `_publish()` acknowledgments (including zero
  subscribers and lost reply).
- Lost third preview reply compared against a nonrecursive control through
  expiry and the next eligible preview: no duplicate or stale send, newer work
  preserved, locks released.

Residual uncertainty (intentionally documented, not masked):
- When a preview command reply times out on the socket, the client cannot tell
  whether Redis executed that single in-flight frame before the disconnect.
  The split guard prevents `RecursionError` and replay; it does not prove
  server-side delivery of the dropped frame.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.dnpl_authority import Authority
from app.tasks import base as tasks_base
from app.tasks import live_blend_refresh as lbr
from app.tasks import prediction_market_matching as pmm
from app.tasks import snapshots as snaps
from app.tasks.live_blend_refresh import PREVIEW_PUBLISH_CHUNK, LiveBlendRefresher
from app.utils import blend_preview, live_blend
from app.utils.dnpl_authority_registry import AuthorityLedgerRegistry, AuthorityTicket
from app.utils.preview_reservations import ReservationPolicy
from app.utils.priority_lock import PriorityLock
from tests.test_live_blend_refresh import _InversionDecision, _RecordingSession


def _make_reg(src: str, clock_box: list[float]) -> AuthorityLedgerRegistry:
    now = datetime.now(timezone.utc)
    auth = Authority(
        3,
        4,
        uuid4(),
        uuid4(),
        "ready",
        "a" * 40,
        "b" * 40,
        ReservationPolicy().fingerprint,
    )
    reg = AuthorityLedgerRegistry(
        authority=auth,
        observed_after=now - timedelta(seconds=2),
        sources=frozenset({"kalshi", "polymarket"}),
        clock=lambda: clock_box[0],
    )
    reg.claim_lock = PriorityLock()
    reg.claims[src] = 1
    return reg


def _make_event_and_market(eid: int, src: str, now_dt: datetime, *, prob: float = 0.65):
    older = now_dt - timedelta(seconds=10)
    base_src = {
        s: {"value": 0.5, "updated_at": older.isoformat()}
        for s in ("kalshi", "polymarket")
    }
    event = SimpleNamespace(
        id=eid,
        status="live",
        sport_key="basketball_nba",
        home_team_name="Home Team",
        away_team_name="Away Team",
        commence_time=now_dt,
        completed_at=None,
        win_probability_sources=base_src,
        win_probability_sources_rev=1,
        preview_sources=base_src,
        preview_rev=1,
        preview_context_at=now_dt,
        aggregate_win_prob_home=0.5,
        home_score=10,
        away_score=10,
        espn_win_prob_home=None,
        opening_home_probability=None,
    )
    market = SimpleNamespace(
        id=eid * 100,
        event_id=eid,
        source=src,
        market_type="moneyline",
        name="Home Team win",
        external_id=f"ext-{eid}",
        market_tier=1,
        status="open",
        is_active=True,
        last_updated=now_dt,
    )
    outcome = SimpleNamespace(
        id=eid,
        market_id=eid * 100,
        name="Yes",
        probability=prob,
        implied_prob=prob,
        last_updated=now_dt,
        is_active=True,
        bid=round(prob - 0.01, 2),
        ask=round(prob + 0.01, 2),
    )
    return (market, event), outcome


def _decode_dnpl3_pending_value(raw_arg: object, src: str) -> float | None:
    """Decode a wire `DNPL3 <json>` publish payload and return preview.pending[src]."""
    text = str(raw_arg)
    if not text.startswith("DNPL3 "):
        return None
    body = json.loads(text.removeprefix("DNPL3 "))
    frame = body.get("frame") or {}
    pending = (frame.get("preview") or {}).get("pending") or {}
    val = pending.get(src)
    return float(val) if val is not None else None


def _make_fake_redis_client(
    state: dict,
    *,
    base_json: str = "{}",
    settle_sibling_entry: bool = False,
    fail_on_publish_index: int | None = None,
    fail_on_command_index: int | None = None,
    propose_value_override: float | None = None,
    fail_committed_index: int | None = None,
    committed_subscribers: int = 1,
):
    """Async fake Redis supporting guarded ledger EVALs and committed PUBLISH."""
    replies: asyncio.Queue = asyncio.Queue()

    class _FakeConn:
        def pack_commands(self, cmds):
            return list(cmds)

        async def send_packed_command(self, packed):
            for _ in packed:
                state["committed_sends"] += 1
                idx = state["committed_sends"]
                if fail_committed_index is not None and idx == fail_committed_index:
                    await replies.put(("timeout", "committed"))
                else:
                    await replies.put(("committed", committed_subscribers))

        async def send_command(self, *args):
            op = "unknown"
            eid = 0
            payload_val = None
            seq = None
            if len(args) >= 10:
                for idx, a in enumerate(args):
                    if a in (
                        "propose",
                        "settle",
                        "publish",
                        "revoke",
                        "read_ticket",
                        "retire_idle",
                        "terminal",
                    ):
                        op = str(a)
                        if idx + 3 < len(args) and str(args[idx + 3]).isdigit():
                            eid = int(args[idx + 3])
                        if op == "propose":
                            for tok in args[idx + 4 :]:
                                s = str(tok)
                                if s.startswith("{") and '"value"' in s:
                                    try:
                                        payload_val = json.loads(s).get("value")
                                    except ValueError:
                                        pass
                                    break
                        elif op == "publish" and idx + 8 < len(args):
                            seq = str(args[idx + 6])
                            payload_val = _decode_dnpl3_pending_value(
                                args[idx + 8], state["src"]
                            )
                        break
            state["sends"].append((op, eid, seq, payload_val))
            state["command_calls"] = state.get("command_calls", 0) + 1
            if (
                fail_on_command_index is not None
                and op in ("propose", "settle", "publish", "revoke", "retire_idle", "terminal")
                and state["command_calls"] == fail_on_command_index
            ):
                await replies.put(("timeout", op))
                return
            now_ms = int(state["clock"][0] * 1000)
            exp_ms = now_ms + 60_000
            if op == "publish":
                state["publish_calls"] = state.get("publish_calls", 0) + 1
                if (
                    fail_on_publish_index is not None
                    and state["publish_calls"] == fail_on_publish_index
                ):
                    await replies.put(("timeout", "publish"))
                    return
                await replies.put(("ledger", ["published", 1]))
            elif op == "propose":
                val = 0.6 if payload_val is None else payload_val
                if propose_value_override is not None:
                    val = propose_value_override
                payload = json.dumps(
                    {
                        "value": val,
                        "stamped_at": state["now_dt"].isoformat(),
                    }
                )
                state["seq_counter"] = state.get("seq_counter", 1) + 1
                s_num = str(state["seq_counter"])
                # _compose_readset reads JSON base from slot [5] and "0" at slot [6].
                await replies.put(
                    (
                        "ledger",
                        [
                            "ok",
                            "1",
                            s_num,
                            str(now_ms),
                            "1",
                            base_json,
                            "0",
                            state["src"],
                            "1",
                            str(exp_ms),
                            payload,
                            "0",
                            "0",
                            "0",
                        ],
                    )
                )
            elif op == "settle":
                state["seq_counter"] = state.get("seq_counter", 1) + 1
                s_num = str(state["seq_counter"])
                if settle_sibling_entry and base_json != "{}":
                    # Own source expired in Redis; sibling remains live so _compose_readset emits a real publish frame.
                    other_src = "polymarket" if state["src"] == "kalshi" else "kalshi"
                    sib_payload = json.dumps(
                        {
                            "value": 0.55,
                            "stamped_at": state["now_dt"].isoformat(),
                        }
                    )
                    await replies.put(
                        (
                            "ledger",
                            [
                                "ok",
                                "1",
                                s_num,
                                str(now_ms),
                                "1",
                                base_json,
                                "0",
                                other_src,
                                "1",
                                str(exp_ms),
                                sib_payload,
                                "0",
                                "0",
                                "0",
                            ],
                        )
                    )
                else:
                    await replies.put(
                        (
                            "ledger",
                            [
                                "ok",
                                "1",
                                s_num,
                                str(now_ms),
                                "1",
                                "live",
                                "{}",
                                "0",
                                "0",
                                "0",
                            ],
                        )
                    )
            else:
                await replies.put(("ledger", ["ok", "1"]))

        async def read_response(self):
            kind, val = await replies.get()
            if kind == "timeout":
                raise TimeoutError(f"injected lost {val} reply")
            if kind == "ledger":
                state["replies"].append(val[0])
            return val

        async def disconnect(self):
            state["disconnects"] += 1

    conn = _FakeConn()
    pool = SimpleNamespace(
        get_connection=AsyncMock(return_value=conn),
        release=AsyncMock(),
    )
    return SimpleNamespace(connection_pool=pool)


async def _seed_pending(
    reg: AuthorityLedgerRegistry,
    src: str,
    eids: list[int],
    clock_box: list[float],
    now_dt: datetime,
    *,
    value: float = 0.6,
) -> dict[int, tuple]:
    ticket = AuthorityTicket(reg.authority, src, reg.claims[src], 1)
    base = {
        s: {"value": 0.5, "updated_at": (now_dt - timedelta(seconds=10)).isoformat()}
        for s in ("kalshi", "polymarket")
    }
    grouped = {}

    async def _seed_call(*_args):
        now_ms = int(clock_box[0] * 1000)
        exp_ms = now_ms + 60_000
        payload = json.dumps({"value": value, "stamped_at": now_dt.isoformat()})
        return [
            "ok",
            "1",
            "1",
            str(now_ms),
            "1",
            "live",
            "{}",
            src,
            "1",
            str(exp_ms),
            payload,
            "0",
            "0",
            "0",
        ]

    for eid in eids:
        ev = SimpleNamespace(
            status="live",
            sport_key="basketball_nba",
            commence_time=now_dt,
            completed_at=None,
            preview_context_at=now_dt,
            preview_read_ticket=ticket,
            espn_win_prob_home=None,
            opening_home_probability=None,
            preview_sources=base,
            preview_rev=1,
        )
        grouped[eid] = (ev, None)
        ops = reg.propose(
            eid,
            src,
            value=value,
            event=ev,
            row_sources=base,
            row_rev=1,
            observed_basis={"1": (now_dt - timedelta(seconds=1)).timestamp()},
            stamped_at=now_dt,
        )
        for op in ops:
            await reg._mutate(op, _seed_call, {})
    return grouped


def _wire_worker(
    monkeypatch,
    src: str,
    reg: AuthorityLedgerRegistry,
    clock_box: list[float],
    mono_box: list[float],
    session: _RecordingSession,
    outcome,
    client,
    committed_seen: list[dict],
    *,
    prob: float = 0.65,
) -> LiveBlendRefresher:
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(lbr, "_mono", lambda: mono_box[0])

    @asynccontextmanager
    async def _fake_session():
        yield session

    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)
    monkeypatch.setattr(
        live_blend,
        "compute_source_home_probability",
        lambda *_a, **_k: SimpleNamespace(
            home_probability=prob,
            away_probability=None,
            draw_probability=None,
            eligibility=None,
            outcome=outcome,
            contributing_outcomes=[outcome],
        ),
    )

    async def _fake_inv(_sess, _event_id, home_prob, _source):
        return _InversionDecision(home_prob)

    async def _fake_snap(_sess, **_kw):
        return object(), False

    monkeypatch.setattr(pmm, "_inversion_decision", _fake_inv)
    monkeypatch.setattr(snaps, "_create_or_update_win_prob_snapshot", _fake_snap)

    worker = LiveBlendRefresher(src)
    worker._session_factory = _fake_session
    worker.preview_events = {outcome.id}
    worker._redis = client
    worker._client = lambda: worker._redis or client

    async def _ticket(*, include_candidates: bool = False):
        tk = AuthorityTicket(reg.authority, src, reg.claims[src], 1)
        if include_candidates:
            return tk, [], [], clock_box[0]
        return tk, []

    worker._preview_ticket = _ticket

    async def _cap_committed(frames):
        committed_seen.extend(frames)
        return {
            (f["event_id"], f["rev"][str(f["event_id"])])
            for f in frames
            if isinstance(f.get("rev"), dict) and str(f["event_id"]) in f["rev"]
        }

    worker._publish = _cap_committed
    return worker


def _chunk_items(items: list, event_of) -> list[list]:
    chunks: list[list] = []
    chunk: list = []
    for item in items:
        if len(chunk) >= PREVIEW_PUBLISH_CHUNK and event_of(item) != event_of(chunk[-1]):
            chunks.append(chunk)
            chunk = []
        chunk.append(item)
    if chunk:
        chunks.append(chunk)
    return chunks


@pytest.mark.asyncio
@pytest.mark.parametrize("src", ["kalshi", "polymarket"])
@pytest.mark.parametrize("n_pending", [8, 16])
@pytest.mark.parametrize("order", ["asc", "desc"])
@pytest.mark.parametrize("target", ["first", "last"])
async def test_refresh_unsplittable_tail_completes_once_and_updates(
    monkeypatch, src: str, n_pending: int, order: str, target: str
):
    clock_box = [1000.0]
    mono_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg(src, clock_box)
    eids = list(range(1, n_pending + 1)) if order == "asc" else list(range(n_pending, 0, -1))
    await _seed_pending(reg, src, eids, clock_box, now_dt)
    clock_box[0] += 200.0  # past max_uncommitted_s=180.0
    target_eid = eids[0] if target == "first" else eids[-1]

    pair, outcome = _make_event_and_market(target_eid, src, now_dt)
    session = _RecordingSession(
        [pair], [outcome], {src: {"value": 0.65, "updated_at": now_dt.isoformat()}}
    )
    session.returned_rev = 2
    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": src,
        "now_dt": now_dt,
    }
    client = _make_fake_redis_client(state)
    committed_seen: list[dict] = []
    worker = _wire_worker(
        monkeypatch, src, reg, clock_box, mono_box, session, outcome, client, committed_seen
    )

    await worker.refresh([target_eid])
    assert len(session.updates) == 1
    assert len(committed_seen) == 1
    assert sum(len(st.pending) for st in reg._events.values()) == 0
    assert worker.stats["errors"] == 0
    assert worker.preview_stats.get("publish_errors", 0) == 0
    assert not reg.claim_lock.locked()
    assert not worker._failed_hold_until
    assert not worker._throttle_deferred

    # Empty ticks do not retry or re-send.
    sends_after_t0 = len(state["sends"])
    selects_after_t0 = session._selects
    for offset in (4.9, 5.1, 10.2):
        mono_box[0] = 1000.0 + offset
        await worker.refresh([])
        assert session._selects == selects_after_t0
        assert len(session.updates) == 1
        assert len(state["sends"]) == sends_after_t0
        assert sum(len(st.pending) for st in reg._events.values()) == 0
        assert not reg.claim_lock.locked()


@pytest.mark.asyncio
async def test_no_row_returned_emits_no_stamp_and_unlocks(monkeypatch):
    clock_box = [1000.0]
    mono_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg("kalshi", clock_box)
    await _seed_pending(reg, "kalshi", list(range(1, 9)), clock_box, now_dt)
    clock_box[0] += 200.0

    pair, outcome = _make_event_and_market(8, "kalshi", now_dt)
    session = _RecordingSession([pair], [outcome], None)
    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "kalshi",
        "now_dt": now_dt,
    }
    client = _make_fake_redis_client(state)
    committed_seen: list[dict] = []
    worker = _wire_worker(
        monkeypatch, "kalshi", reg, clock_box, mono_box, session, outcome, client, committed_seen
    )

    await worker.refresh([8])
    assert len(session.updates) == 1
    assert committed_seen == []
    assert worker.stats["errors"] == 0
    assert not reg.claim_lock.locked()


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [9, 17])
async def test_direct_prepare_ledger_previews_oversized_tail(monkeypatch, total: int):
    clock_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg("kalshi", clock_box)
    grouped = await _seed_pending(reg, "kalshi", list(range(1, total)), clock_box, now_dt)
    clock_box[0] += 200.0
    exp_ops = reg.expire()
    ev = grouped[total - 1][0]
    new_ops = reg.propose(
        total - 1,
        "kalshi",
        value=0.65,
        event=ev,
        row_sources=ev.preview_sources,
        row_rev=1,
        observed_basis={"1": (now_dt - timedelta(seconds=1)).timestamp()},
        stamped_at=now_dt,
    )
    ops = exp_ops + new_ops
    assert len(ops) == total and ops[-1]["event_id"] == ops[-2]["event_id"]

    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "kalshi",
        "now_dt": now_dt,
    }
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    worker = LiveBlendRefresher("kalshi")
    client = _make_fake_redis_client(state)
    worker._redis = client
    worker._client = lambda: worker._redis or client

    await worker._prepare_ledger_previews(ops)
    expected_order = [(op["ledger_op"], op["event_id"]) for op in ops]
    actual_order = [(op, eid) for op, eid, _seq, _val in state["sends"]]
    assert actual_order == expected_order
    assert len(state["replies"]) == total
    assert not reg.claim_lock.locked()


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [9, 17])
async def test_direct_publish_previews_oversized_tail(monkeypatch, total: int):
    clock_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg("polymarket", clock_box)
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)

    def _frame(eid: int, seq: int = 1) -> dict:
        return {
            "event_id": eid,
            "source": "polymarket",
            "p": 0.61,
            "preview": {"kind": "blend", "epoch": 1, "ttl": "@@TTL@@"},
            "_ledger": {
                "gen": 1,
                "seq": seq,
                "contributors": [("polymarket", 1, 9999999999)],
            },
            "_dnpl_source": "polymarket",
            "_dnpl_authority": reg.authority,
            "_dnpl_owner": 1,
        }

    frames = [_frame(i) for i in range(1, total - 1)] + [
        _frame(total - 1, 1),
        _frame(total - 1, 2),
    ]
    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "polymarket",
        "now_dt": now_dt,
    }
    worker = LiveBlendRefresher("polymarket")
    client = _make_fake_redis_client(state)
    worker._redis = client
    worker._client = lambda: worker._redis or client

    await worker._publish_previews(frames)
    sent_eids = [eid for op, eid, _seq, _val in state["sends"] if op == "publish"]
    assert sent_eids == [f["event_id"] for f in frames]
    assert worker.preview_stats.get("publish_errors", 0) == 0
    assert not reg.claim_lock.locked()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("graph_retained", "receipt_arm", "expected_attempts"),
    [
        (True, True, [0.0, 20.1, 40.2]),
        (True, False, [0.0, 5.1, 10.2, 19.9, 24.9, 39.9]),
        (False, True, [0.0, 5.1, 10.2, 19.9, 24.9, 39.9]),
        (False, False, [0.0, 5.1, 10.2, 19.9, 24.9, 39.9]),
    ],
)
async def test_retry_clock_cached_vs_uncached_matrix(
    monkeypatch,
    graph_retained: bool,
    receipt_arm: bool,
    expected_attempts: list[float],
):
    clock_box = [1000.0]
    mono_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg("kalshi", clock_box)
    pair, outcome = _make_event_and_market(8, "kalshi", now_dt)
    session = _RecordingSession(
        [pair], [outcome], {"kalshi": {"value": 0.65, "updated_at": now_dt.isoformat()}}
    )
    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "kalshi",
        "now_dt": now_dt,
    }
    client = _make_fake_redis_client(state)
    committed_seen: list[dict] = []
    worker = _wire_worker(
        monkeypatch, "kalshi", reg, clock_box, mono_box, session, outcome, client, committed_seen
    )
    monkeypatch.setattr(lbr, "_preview_at_receipt", lambda _src, _eid: receipt_arm)

    async def _boom(*_a, **_k):
        raise RuntimeError("injected preview failure")

    worker._preview_before_stamp = _boom

    ticks = (0.0, 4.9, 5.1, 10.2, 19.9, 20.1, 24.9, 25.2, 39.9, 40.2)
    attempted_at: list[float] = []
    for off in ticks:
        mono_box[0] = 1000.0 + off
        if not graph_retained:
            worker._preview_graphs.pop(8, None)
        sel_before = session._selects
        await worker.refresh([8] if off == 0.0 else [])
        if session._selects > sel_before:
            attempted_at.append(off)
        assert not reg.claim_lock.locked()

    assert attempted_at == expected_attempts
    assert len(session.updates) == 0


@pytest.mark.asyncio
async def test_committed_publish_independent_ordered_acks_and_lost_reply(monkeypatch):
    clock_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    # 1) Ordered acknowledgments succeed even with 0 subscribers.
    s1 = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "kalshi",
        "now_dt": now_dt,
    }
    w1 = LiveBlendRefresher("kalshi")
    c1 = _make_fake_redis_client(s1, committed_subscribers=0)
    w1._redis = c1
    w1._client = lambda: w1._redis or c1
    acks = await w1._publish(
        [
            {"event_id": 8, "rev": {"8": 1}, "probability": 0.61},
            {"event_id": 8, "rev": {"8": 2}, "probability": 0.62},
        ]
    )
    assert sorted(acks) == [(8, 1), (8, 2)]
    assert s1["committed_sends"] == 2
    assert s1["disconnects"] == 0

    # 2) Lost reply on second revision acknowledges only first, disconnects, no replay.
    s2 = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": "kalshi",
        "now_dt": now_dt,
    }
    w2 = LiveBlendRefresher("kalshi")
    c2 = _make_fake_redis_client(s2, fail_committed_index=2)
    w2._redis = c2
    w2._client = lambda: w2._redis or c2
    acks2 = await w2._publish(
        [
            {"event_id": 8, "rev": {"8": 1}, "probability": 0.61},
            {"event_id": 8, "rev": {"8": 2}, "probability": 0.62},
        ]
    )
    assert sorted(acks2) == [(8, 1)]
    assert s2["committed_sends"] == 2
    assert s2["disconnects"] == 1


async def _run_lost_third_reply_scenario(
    monkeypatch,
    *,
    src: str,
    n_pending: int,
    loss_point: str,
    nonrecursive_control: bool,
    followup_propose_override: float | None = None,
) -> dict:
    clock_box = [1000.0]
    mono_box = [1000.0]
    now_dt = datetime.now(timezone.utc)
    reg = _make_reg(src, clock_box)
    eids = list(range(1, n_pending + 1))
    await _seed_pending(reg, src, eids, clock_box, now_dt, value=0.60)
    clock_box[0] += 200.0  # past max_uncommitted_s=180.0

    pair, outcome = _make_event_and_market(n_pending, src, now_dt, prob=0.65)
    session = _RecordingSession(
        [pair], [outcome], {src: {"value": 0.65, "updated_at": now_dt.isoformat()}}
    )
    session.returned_rev = 2
    base_json = json.dumps(
        {
            "status": "live",
            "sources": {
                s: {
                    "value": 0.5,
                    "updated_at": (now_dt - timedelta(seconds=10)).isoformat(),
                }
                for s in ("kalshi", "polymarket")
            },
        }
    )
    state = {
        "sends": [],
        "replies": [],
        "committed_sends": 0,
        "disconnects": 0,
        "clock": clock_box,
        "src": src,
        "now_dt": now_dt,
        "publish_calls": 0,
        "command_calls": 0,
    }
    client = _make_fake_redis_client(
        state,
        base_json=base_json,
        settle_sibling_entry=True,
        fail_on_publish_index=3 if loss_point == "publish_3" else None,
        fail_on_command_index=3 if loss_point == "command_3" else None,
    )
    committed_seen: list[dict] = []
    worker = _wire_worker(
        monkeypatch,
        src,
        reg,
        clock_box,
        mono_box,
        session,
        outcome,
        client,
        committed_seen,
        prob=0.65,
    )

    if nonrecursive_control:
        orig_pub = worker._publish_previews

        async def _iterative_control(frames, *, prepare_frames=None, refused=None):
            if prepare_frames is None and len(frames) > PREVIEW_PUBLISH_CHUNK:
                for part in _chunk_items(frames, lbr._frame_event):
                    await orig_pub(part)
                return
            await orig_pub(frames, prepare_frames=prepare_frames, refused=refused)

        worker._publish_previews = _iterative_control

    # T0: lost 3rd preview reply during expired-batch flush + target event.
    await worker.refresh([n_pending])
    pending_after_loss = sum(len(st.pending) for st in reg._events.values())
    updates_after_loss = len(session.updates)
    errors_after_loss = worker.preview_stats.get("publish_errors", 0)
    disconnects_after_loss = state["disconnects"]
    sends_after_loss = list(state["sends"])
    assert not reg.claim_lock.locked()

    # Empty ticks must not replay the failed chunk.
    for offset in (4.9, 5.1, 10.2):
        mono_box[0] = 1000.0 + offset
        await worker.refresh([])
        assert not reg.claim_lock.locked()
    assert len(state["sends"]) == len(sends_after_loss)

    # Advance past expiry again and present a NEWER eligible preview (0.77).
    newer_dt = now_dt + timedelta(seconds=210)
    clock_box[0] += 210.0
    mono_box[0] = 1210.0
    state["now_dt"] = newer_dt
    outcome.probability = 0.77
    outcome.implied_prob = 0.77
    outcome.last_updated = newer_dt
    pair[1].preview_context_at = newer_dt
    pair[0].last_updated = newer_dt
    session._returned = {src: {"value": 0.77, "updated_at": newer_dt.isoformat()}}
    session.returned_rev = 3
    monkeypatch.setattr(
        live_blend,
        "compute_source_home_probability",
        lambda *_a, **_k: SimpleNamespace(
            home_probability=0.77,
            away_probability=None,
            draw_probability=None,
            eligibility=None,
            outcome=outcome,
            contributing_outcomes=[outcome],
        ),
    )
    state_next_client = _make_fake_redis_client(
        state,
        base_json=base_json,
        settle_sibling_entry=True,
        propose_value_override=followup_propose_override,
    )
    worker._redis = state_next_client
    worker._client = lambda: worker._redis or state_next_client

    pre_followup = len(state["sends"])
    await worker.refresh([n_pending])
    followup_sends = state["sends"][pre_followup:]
    followup_target_wire_values = [
        val
        for op, eid, _seq, val in followup_sends
        if op == "publish" and eid == n_pending
    ]
    all_pub_keys = [
        (eid, seq) for op, eid, seq, _val in state["sends"] if op == "publish"
    ]
    return {
        "updates_after_loss": updates_after_loss,
        "total_updates": len(session.updates),
        "pending_after_loss": pending_after_loss,
        "pending_final": sum(len(st.pending) for st in reg._events.values()),
        "errors_after_loss": errors_after_loss,
        "disconnects_after_loss": disconnects_after_loss,
        "publish_calls_loss": sum(
            1 for op, *_ in sends_after_loss if op == "publish"
        ),
        "dup_publish_keys": len(all_pub_keys) - len(set(all_pub_keys)),
        "followup_target_wire_values": followup_target_wire_values,
        "batch_errors": worker.stats["errors"],
        "lock_unlocked": not reg.claim_lock.locked(),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("loss_point", ["publish_3", "command_3"])
@pytest.mark.parametrize("src", ["kalshi", "polymarket"])
@pytest.mark.parametrize("n_pending", [8, 16])
async def test_lost_third_preview_reply_matches_nonrecursive_control_through_expiry_and_next_preview(
    monkeypatch, loss_point: str, src: str, n_pending: int
):
    """Compare patched 2-hunk split guards against an iterative nonrecursive control.

    Covers both loss points (`publish_3` and `command_3`) with JSON base in slot
    [5] and decoded `DNPL3 ` wire `frame.preview.pending[src]` assertions so
    stale values (0.60/0.65) cannot pass.
    """
    patched = await _run_lost_third_reply_scenario(
        monkeypatch,
        src=src,
        n_pending=n_pending,
        loss_point=loss_point,
        nonrecursive_control=False,
    )
    control = await _run_lost_third_reply_scenario(
        monkeypatch,
        src=src,
        n_pending=n_pending,
        loss_point=loss_point,
        nonrecursive_control=True,
    )

    assert patched == control
    assert patched["updates_after_loss"] == 1
    assert patched["total_updates"] == 2
    assert patched["errors_after_loss"] == 1
    assert patched["disconnects_after_loss"] == 1
    assert patched["batch_errors"] == 0
    assert patched["pending_after_loss"] >= 1
    assert patched["pending_final"] == 0
    assert patched["dup_publish_keys"] == 0
    assert patched["followup_target_wire_values"] == [0.77, None]
    assert patched["lock_unlocked"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("loss_point", ["publish_3", "command_3"])
async def test_stale_propose_payload_fails_wire_freshness_check(
    monkeypatch, loss_point: str
):
    """Negative control (Checker #16283 7881878597): stale 0.65 in propose reply is caught on wire."""
    mutated = await _run_lost_third_reply_scenario(
        monkeypatch,
        src="kalshi",
        n_pending=8,
        loss_point=loss_point,
        nonrecursive_control=False,
        followup_propose_override=0.65,
    )
    assert mutated["followup_target_wire_values"] == [0.65, None]
    assert mutated["followup_target_wire_values"] != [0.77, None]
