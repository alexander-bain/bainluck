"""Offline tests for the independent DNPL preview alert monitor (#14652, Call 477).

Covers:
1. ``ping_heartbeat_fail`` contract (unset, invalid scheme, ``/fail`` suffix,
   no secret URL logging, network errors swallowed).
2. ``read_preview_authority_health`` rejecting a 299-second frozen marker while
   accepting fresh markers (180s live expiry vs separate 300s stop marker).
3. ``PreviewReceipt._emit()`` safe snapshot payload & ``on_emit`` hook.
4. One stopped feed, both stopped, failed reconnect, committed-only fallback,
   fresh receipt errors (``published=0`` and ``published=1``), missing receipt,
   stale 250s receipt, frozen counter, 299s frozen marker, unavailable evidence,
   counter reset, newer recovery after stop, old marker refused as recovery,
   ``conflict_stop_outlasts_live``, confirmed quiet period, and loss of the
   monitor's own signal (dead-man's switch simulator).
5. Delivery-ack retry semantics: failed ``/fail`` retries on next tick until
   acknowledged, then deduplicates; recovery before ack leaves an explicit
   ``unacked_fail_delivery`` / ``last_unacked_outage`` record + WARNING log.
6. ``DNPL_STARTUP_REBIND_OFF`` parent log parser & Redis-independent handler
   (exact `#14866` `ad9e63ee65` format, all 10 codes, ``DISABLED`` non-alarm).
7. Real loopback ``HTTPServer`` end-to-end delivery test (startup failure with
   no Redis, stalled worker, unavailable Redis) with separate detection, send,
   and confirmed delivery timings.
8. Separation invariants (``reader_delivery_verified=False``,
   ``ordinary_site_health_coupled=False``, separate Celery beat task & env var).
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import tasks as tasks_mod
from app.tasks import redis_state as redis_state_mod
from app.utils import heartbeat as hb_mod
from app.utils.dnpl_alert_monitor import (
    BETTERSTACK_GRACE_S,
    BETTERSTACK_PERIOD_S,
    BETTERSTACK_STARTUP_REBIND_LOG_QUERY,
    FROZEN_COUNTER_WINDOW_S,
    HEARTBEAT_ENV_VAR,
    MONITOR_INTERVAL_S,
    MONITOR_STATE_REDIS_KEY,
    MONITOR_UNCERTAIN_OK_REDIS_KEY,
    STARTUP_REBIND_HEARTBEAT_ENV_VAR,
    STARTUP_REBIND_OFF_CODES,
    STATE_CONTINUITY_GAP_S,
    UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR,
    _MONITOR_STATE_ATOMIC_SET_LUA,
    _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA,
    _UNCERTAIN_OK_ATOMIC_CLEAR_LUA,
    _healthy_clears_active_outage,
    _healthy_proves_post_outage,
    _max_iso_str,
    _merge_acked_outage_state,
    _persist_monitor_state_monotonic,
    _ratchet_active_outage_evidence,
    evaluate_dnpl_alert,
    handle_startup_rebind_log_line,
    install_startup_rebind_alert_handler,
    matches_betterstack_startup_rebind_filter,
    parse_startup_rebind_log_line,
    reset_dnpl_alert_monitor_fallback_state,
    run_dnpl_alert_check,
)
from app.utils.dnpl_authority_registry import (
    PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX,
    PREVIEW_AUTHORITY_HEALTH_TTL_S,
    PREVIEW_AUTHORITY_LIVE_KEY_PREFIX,
    PREVIEW_AUTHORITY_LIVE_TTL_S,
    read_preview_authority_health,
)
from app.utils.preview_receipt import (
    PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
    PREVIEW_RECEIPT_REDIS_KEY_PREFIX,
    PREVIEW_RECEIPT_REDIS_TTL_S,
    PreviewReceipt,
    _PREVIEW_RECEIPT_ATOMIC_SET_LUA,
    _snapshot_fail_flag,
    _write_preview_receipt_snapshot,
    should_replace_preview_receipt,
    should_replace_preview_receipt_failure,
)

# Fixed far-past clock so wall-clock fixture guards always pass.
T0 = datetime(2025, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


class _FakeResp:
    def __init__(self, status: int = 200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


@pytest.fixture(autouse=True)
def _reset_monitor_fallback():
    reset_dnpl_alert_monitor_fallback_state()
    yield
    reset_dnpl_alert_monitor_fallback_state()


class _FakeRedis:
    def __init__(
        self,
        data: dict[str, str] | None = None,
        *,
        fail_mget: bool = False,
        fail_set: bool = False,
    ):
        self.data: dict[str, str] = dict(data or {})
        self.fail_mget = fail_mget
        self.fail_set = fail_set
        self.writes: list[tuple[str, str, int | None]] = []

    def mget(self, keys):
        if self.fail_mget:
            raise RuntimeError("redis down")
        return [self.data.get(k) for k in keys]

    def set(self, key, value, ex=None):
        if self.fail_set:
            raise RuntimeError("redis write down")
        self.data[key] = value
        self.writes.append((key, value, ex))


def _live_src(
    now: datetime,
    *,
    count: int = 100,
    age_s: float = 10.0,
    bound: bool = True,
    state: str = "ready",
    reason: str | None = None,
    reported_at: datetime | None = None,
) -> dict:
    pub = now - timedelta(seconds=age_s)
    d = {
        "bound": bound,
        "authority_state": state,
        "incarnation": 4,
        "frames_published_total": count,
        "last_frame_published_at": pub.isoformat(),
        "last_frame_age_s": age_s,
        "dyno": "worker-ws.1",
    }
    if reason is not None:
        d["reason"] = reason
    if reported_at is not None:
        d["reported_at"] = reported_at.isoformat()
    return d


def _receipt(
    source: str,
    now: datetime,
    *,
    published: int = 50,
    committed: int = 40,
    preview_errors: int = 0,
    authority_refused: int = 0,
    age_s: float = 15.0,
) -> dict:
    emitted = now - timedelta(seconds=age_s)
    return {
        "source": source,
        "window_start": (emitted - timedelta(seconds=60)).isoformat(),
        "window_end": emitted.isoformat(),
        "window_s": 60.0,
        "published": published,
        "committed": committed,
        "preview_errors": preview_errors,
        "authority_refused": authority_refused,
        "revoked": 0,
        "unpreviewed": 0,
        "emitted_at": emitted.isoformat(),
        "dyno": "worker-ws.1",
    }


def _health(now: datetime, *, kalshi=None, polymarket=None, stop_reported: bool = False) -> dict:
    return {
        "stop_reported": stop_reported,
        "window_s": 300,
        "bound": bool((kalshi or {}).get("bound") and (polymarket or {}).get("bound")),
        "sources": {
            "kalshi": kalshi if kalshi is not None else _live_src(now, count=100),
            "polymarket": polymarket if polymarket is not None else _live_src(now, count=200),
        },
    }


def _seed_redis(
    now: datetime,
    *,
    kalshi_live: dict | None = None,
    poly_live: dict | None = None,
    kalshi_stop: dict | None = None,
    poly_stop: dict | None = None,
    kalshi_receipt: dict | None = None,
    poly_receipt: dict | None = None,
) -> _FakeRedis:
    store: dict[str, str] = {}
    if kalshi_live is not None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps(kalshi_live)
    if poly_live is not None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps(poly_live)
    if kalshi_stop is not None:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps(kalshi_stop)
    if poly_stop is not None:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}polymarket"] = json.dumps(poly_stop)
    if kalshi_receipt is not None:
        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(kalshi_receipt)
    if poly_receipt is not None:
        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(poly_receipt)
    return _FakeRedis(store)


def _start_loopback_receiver(*, delay_s: float = 0.0):
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if delay_s > 0:
                time.sleep(delay_s)
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}/api/v1/heartbeat/invented-tok-477"
    return server, thread, base_url, hits


def test_ping_heartbeat_fail_contract(monkeypatch, caplog):
    monkeypatch.delenv("HEARTBEAT_FAIL_UNIT_UNSET", raising=False)
    seen: list[str] = []

    def fake_urlopen(req, timeout=5.0):
        seen.append(req.full_url)
        return _FakeResp(200)

    monkeypatch.setattr(hb_mod._NO_REDIRECT_OPENER, "open", fake_urlopen)
    assert hb_mod.ping_heartbeat_fail("HEARTBEAT_FAIL_UNIT_UNSET") is False
    assert seen == []

    secret_url = "https://uptime.betterstack.com/api/v1/heartbeat/tok-unit-secret-477/"
    monkeypatch.setenv("HEARTBEAT_FAIL_UNIT_OK", secret_url)
    assert hb_mod.ping_heartbeat_fail("HEARTBEAT_FAIL_UNIT_OK") is True
    assert seen == ["https://uptime.betterstack.com/api/v1/heartbeat/tok-unit-secret-477/fail"]

    monkeypatch.setenv("HEARTBEAT_FAIL_UNIT_BAD", "ftp://uptime.betterstack.com/tok-bad")
    with caplog.at_level("WARNING"):
        assert hb_mod.ping_heartbeat_fail("HEARTBEAT_FAIL_UNIT_BAD") is False
    assert "tok-bad" not in caplog.text

    def boom(_req, timeout=5.0):
        raise RuntimeError(f"failed {secret_url}")

    monkeypatch.setattr(hb_mod._NO_REDIRECT_OPENER, "open", boom)
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert hb_mod.ping_heartbeat_fail("HEARTBEAT_FAIL_UNIT_OK") is False
    assert "tok-unit-secret-477" not in caplog.text
    assert "uptime.betterstack.com" not in caplog.text


def test_read_preview_authority_health_rejects_299s_frozen_marker():
    stale_pub = (T0 - timedelta(seconds=299)).isoformat()
    fresh_pub = (T0 - timedelta(seconds=15)).isoformat()
    r = _seed_redis(
        T0,
        kalshi_live={
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": 500,
            "last_frame_published_at": stale_pub,
            "dyno": "worker-ws.1",
        },
        poly_live={
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": 800,
            "last_frame_published_at": fresh_pub,
            "dyno": "worker-ws.1",
        },
    )
    assert PREVIEW_AUTHORITY_LIVE_TTL_S == 180
    assert PREVIEW_AUTHORITY_HEALTH_TTL_S == 300
    health = read_preview_authority_health(r, now=T0)
    assert health is not None
    assert health["bound"] is False
    assert health["window_s"] == 300
    assert health["sources"]["kalshi"]["bound"] is False
    assert health["sources"]["kalshi"]["authority_state"] == "unknown"
    assert health["sources"]["kalshi"]["incarnation"] is None
    assert health["sources"]["kalshi"]["frames_published_total"] == 0
    assert health["sources"]["kalshi"]["last_frame_published_at"] is None
    assert health["sources"]["kalshi"]["last_frame_age_s"] is None
    assert health["sources"]["kalshi"]["dyno"] is None
    assert health["sources"]["polymarket"]["bound"] is True
    assert health["sources"]["polymarket"]["authority_state"] == "ready"


def test_preview_receipt_emits_safe_snapshot(monkeypatch):
    monkeypatch.setenv("DYNO", "worker-ws.1")
    wall_t = T0.timestamp()
    mono_t = 100.0
    counts = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
    emitted: list[dict] = []

    rec = PreviewReceipt(
        "kalshi",
        lambda: counts,
        mono=lambda: mono_t,
        wall=lambda: wall_t,
        on_emit=emitted.append,
    )
    rec.roll()
    counts["published"] = 12
    counts["publish_errors"] = 1
    counts["authority_refused"] = 2
    wall_t += 60.0
    mono_t += 60.0
    rec.roll()

    assert len(emitted) == 1
    snap = emitted[0]
    assert snap["source"] == "kalshi"
    assert snap["published"] == 12
    assert snap["preview_errors"] == 1
    assert snap["authority_refused"] == 2
    assert snap["dyno"] == "worker-ws.1"
    assert snap["window_s"] == 60.0


def test_fresh_receipt_errors_missing_and_stale_always_alert():
    h = _health(T0)

    # 1. published=0, committed=0, preview_errors=1 with fresh bound markers -> alert!
    r_err_zero = {
        "kalshi": _receipt("kalshi", T0, published=0, committed=0, preview_errors=1),
        "polymarket": _receipt("polymarket", T0),
    }
    res1 = evaluate_dnpl_alert(h, r_err_zero, {}, now=T0)
    assert res1["status"] == "alert"
    assert res1["category"] == "preview_errors"
    assert res1["sources"]["kalshi"]["ok"] is False

    # 2. published=1, committed=1, preview_errors=1 with fresh bound markers -> alert!
    r_err_pub = {
        "kalshi": _receipt("kalshi", T0, published=1, committed=1, preview_errors=1),
        "polymarket": _receipt("polymarket", T0),
    }
    res2 = evaluate_dnpl_alert(h, r_err_pub, {}, now=T0)
    assert res2["status"] == "alert"
    assert res2["category"] == "preview_errors"

    # 3. Missing receipt with fresh bound markers -> alert!
    r_missing = {"polymarket": _receipt("polymarket", T0)}
    res3 = evaluate_dnpl_alert(h, r_missing, {}, now=T0)
    assert res3["status"] == "alert"
    assert res3["category"] == "missing_receipt"
    assert res3["sources"]["kalshi"]["ok"] is False

    # 4. 250-second-old receipt with fresh bound markers -> alert!
    r_stale = {
        "kalshi": _receipt("kalshi", T0, age_s=250.0),
        "polymarket": _receipt("polymarket", T0),
    }
    res4 = evaluate_dnpl_alert(h, r_stale, {}, now=T0)
    assert res4["status"] == "alert"
    assert res4["category"] == "stale_receipt"
    assert res4["sources"]["kalshi"]["ok"] is False


def test_old_marker_cannot_clear_active_outage():
    opened_at = T0
    prev_state = {
        "active_outage": True,
        "outage_opened_at": opened_at.isoformat(),
        "outage_category": "explicit_stop",
        "fail_acknowledged": True,
        "fail_attempts": 1,
        "sources": {},
    }
    t_later = T0 + timedelta(seconds=80)
    # Live marker published at T0 - 10s (before outage_opened_at) must NOT clear outage.
    h_old = _health(
        t_later,
        kalshi=_live_src(t_later, count=100, age_s=90.0),
        polymarket=_live_src(t_later, count=200, age_s=90.0),
    )
    r_fresh = {
        "kalshi": _receipt("kalshi", t_later, age_s=10.0),
        "polymarket": _receipt("polymarket", t_later, age_s=10.0),
    }
    res_still = evaluate_dnpl_alert(h_old, r_fresh, prev_state, now=t_later)
    assert res_still["status"] == "alert"
    assert res_still["category"] == "stale_recovery_marker"

    # Strictly newer post-outage live marker + post-outage receipt clears outage.
    h_new = _health(
        t_later,
        kalshi=_live_src(t_later, count=120, age_s=10.0),
        polymarket=_live_src(t_later, count=220, age_s=10.0),
    )
    res_clear = evaluate_dnpl_alert(h_new, r_fresh, prev_state, now=t_later)
    assert res_clear["status"] == "ok"


def test_one_stopped_feed_and_both_stopped():
    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    h_one = _health(
        T0,
        kalshi=_live_src(T0, bound=False, state="stopped", reason="authority_stopped", reported_at=T0),
        stop_reported=True,
    )
    res_one = evaluate_dnpl_alert(h_one, receipts, {}, now=T0)
    assert res_one["status"] == "alert"
    assert res_one["category"] == "explicit_stop"
    assert res_one["sources"]["kalshi"]["ok"] is False
    assert res_one["sources"]["polymarket"]["ok"] is True

    h_both = _health(
        T0,
        kalshi=_live_src(T0, bound=False, state="stopped", reason="authority_stopped", reported_at=T0),
        polymarket=_live_src(T0, bound=False, state="stopped", reason="authority_stopped", reported_at=T0),
        stop_reported=True,
    )
    res_both = evaluate_dnpl_alert(h_both, receipts, {}, now=T0)
    assert res_both["status"] == "alert"
    assert res_both["category"] == "both_sources_stopped"


def test_failed_automatic_reconnect_pages_immediately():
    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    h = _health(
        T0,
        kalshi=_live_src(T0, bound=False, state="stopped", reason="identity_changed", reported_at=T0),
        stop_reported=True,
    )
    res = evaluate_dnpl_alert(h, receipts, {}, now=T0)
    assert res["status"] == "alert"
    assert res["category"] == "failed_reconnect"
    assert res["immediate_page"] is True


def test_committed_only_fallback_caught_even_when_bound():
    receipts = {
        "kalshi": _receipt("kalshi", T0, published=0, committed=18, preview_errors=0),
        "polymarket": _receipt("polymarket", T0, published=45, committed=30),
    }
    res = evaluate_dnpl_alert(_health(T0), receipts, {}, now=T0)
    assert res["status"] == "alert"
    assert res["category"] == "committed_only_fallback"
    assert res["sources"]["kalshi"]["ok"] is False
    assert res["sources"]["polymarket"]["ok"] is True


def test_frozen_counter_and_299s_frozen_marker():
    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    # Raw 299s frozen marker with bound=True must fail immediately.
    h_299 = _health(T0, kalshi=_live_src(T0, count=500, age_s=299.0, bound=True, state="ready"))
    res_299 = evaluate_dnpl_alert(h_299, receipts, {}, now=T0)
    assert res_299["status"] == "alert"
    assert res_299["category"] == "frozen_counter"

    # Counter unchanged across ticks beyond FROZEN_COUNTER_WINDOW_S (180s).
    res_t0 = evaluate_dnpl_alert(_health(T0), receipts, {}, now=T0)
    assert res_t0["status"] == "ok"
    state = res_t0["next_state"]

    detected_at_s: int | None = None
    for elapsed_s in (60, 120, 180, 240):
        now_t = T0 + timedelta(seconds=elapsed_s)
        r_t = {
            "kalshi": _receipt("kalshi", now_t, published=1, committed=5),
            "polymarket": _receipt("polymarket", now_t, published=50, committed=40),
        }
        h_t = _health(
            now_t,
            kalshi=_live_src(now_t, count=100, age_s=10.0),
            polymarket=_live_src(now_t, count=200 + elapsed_s, age_s=10.0),
        )
        res_t = evaluate_dnpl_alert(h_t, r_t, state, now=now_t)
        state = res_t["next_state"]
        if res_t["status"] == "alert" and detected_at_s is None:
            detected_at_s = elapsed_s
    assert detected_at_s == int(FROZEN_COUNTER_WINDOW_S + MONITOR_INTERVAL_S)


def test_unavailable_evidence_alerts():
    res_none = evaluate_dnpl_alert(None, {}, {}, now=T0)
    assert res_none["status"] == "alert"
    assert res_none["category"] == "unavailable_evidence"
    assert res_none["immediate_page"] is True

    r_err = _FakeRedis(fail_mget=True)
    pings_ok: list[str] = []
    pings_fail: list[str] = []
    out = run_dnpl_alert_check(
        r_err,
        now=T0,
        ping_ok=lambda v: pings_ok.append(v) or True,
        ping_fail=lambda v: pings_fail.append(v) or True,
    )
    assert out["status"] == "alert"
    assert out["category"] == "unavailable_evidence"
    assert pings_ok == []
    assert pings_fail == [HEARTBEAT_ENV_VAR]


def test_counter_reset_with_newer_timestamp_is_not_false_page():
    receipts0 = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    res0 = evaluate_dnpl_alert(
        _health(T0, kalshi=_live_src(T0, count=25000, age_s=5.0)),
        receipts0,
        {},
        now=T0,
    )
    assert res0["status"] == "ok"

    t1 = T0 + timedelta(seconds=60)
    receipts1 = {"kalshi": _receipt("kalshi", t1, published=42), "polymarket": _receipt("polymarket", t1)}
    res1 = evaluate_dnpl_alert(
        _health(t1, kalshi=_live_src(t1, count=42, age_s=5.0), polymarket=_live_src(t1, count=260, age_s=5.0)),
        receipts1,
        res0["next_state"],
        now=t1,
    )
    assert res1["status"] == "ok"
    assert res1["category"] == "counter_reset_ok"
    assert res1["sources"]["kalshi"]["counter_reset"] is True


def test_newer_recovery_after_stop_and_conflict_stop_outlasts_live():
    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    h_recovered = _health(
        T0,
        kalshi=_live_src(
            T0,
            count=300,
            age_s=10.0,
            bound=True,
            state="ready",
            reason="identity_changed",
            reported_at=T0 - timedelta(seconds=120),
        ),
        stop_reported=True,
    )
    res_rec = evaluate_dnpl_alert(h_recovered, receipts, {}, now=T0)
    assert res_rec["status"] == "ok"
    assert res_rec["sources"]["kalshi"]["stop_superseded_by_recovery"] is True

    h_conflict = _health(
        T0,
        kalshi=_live_src(
            T0,
            count=300,
            age_s=30.0,
            bound=True,
            state="ready",
            reason="identity_changed",
            reported_at=T0 - timedelta(seconds=5),
        ),
        stop_reported=True,
    )
    res_conf = evaluate_dnpl_alert(h_conflict, receipts, {}, now=T0)
    assert res_conf["status"] == "alert"
    assert res_conf["category"] == "conflict_stop_outlasts_live"


def test_quiet_period_produces_zero_false_pages():
    quiet_receipts = {
        "kalshi": _receipt("kalshi", T0, published=0, committed=0, preview_errors=0, authority_refused=0),
        "polymarket": _receipt("polymarket", T0, published=0, committed=0, preview_errors=0, authority_refused=0),
    }
    h_quiet = {
        "stop_reported": False,
        "window_s": 300,
        "bound": False,
        "sources": {
            "kalshi": {
                "bound": False,
                "authority_state": "unknown",
                "incarnation": None,
                "frames_published_total": 0,
                "last_frame_published_at": None,
                "last_frame_age_s": None,
                "dyno": None,
            },
            "polymarket": {
                "bound": False,
                "authority_state": "unknown",
                "incarnation": None,
                "frames_published_total": 0,
                "last_frame_published_at": None,
                "last_frame_age_s": None,
                "dyno": None,
            },
        },
    }
    res = evaluate_dnpl_alert(h_quiet, quiet_receipts, {}, now=T0)
    assert res["status"] == "ok"
    assert res["category"] == "quiet_period_ok"
    assert res["immediate_page"] is False


def test_failed_fail_send_retries_until_acked_then_deduplicates():
    r = _seed_redis(
        T0,
        kalshi_stop={"stop_reported": True, "source": "kalshi", "reason": "identity_changed", "dyno": "worker-ws.1", "reported_at": T0.isoformat()},
        poly_live={"bound": True, "authority_state": "ready", "incarnation": 4, "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(), "dyno": "worker-ws.1"},
        kalshi_receipt=_receipt("kalshi", T0),
        poly_receipt=_receipt("polymarket", T0),
    )
    outcomes = [False, True, True]
    attempts: list[int] = []

    def fake_fail(_var):
        idx = len(attempts)
        attempts.append(idx)
        return outcomes[idx]

    out1 = run_dnpl_alert_check(r, now=T0, ping_ok=lambda _v: True, ping_fail=fake_fail)
    assert out1["status"] == "alert"
    assert out1["fail_ping_attempted"] is True
    assert out1["fail_ping_delivered"] is False
    assert out1["confirmed_delivery"] is False
    assert out1["deduplicated"] is False

    out2 = run_dnpl_alert_check(r, now=T0 + timedelta(seconds=60), ping_ok=lambda _v: True, ping_fail=fake_fail)
    assert out2["status"] == "alert"
    assert out2["fail_ping_attempted"] is True
    assert out2["fail_ping_delivered"] is True
    assert out2["confirmed_delivery"] is True
    assert out2["deduplicated"] is False

    out3 = run_dnpl_alert_check(r, now=T0 + timedelta(seconds=120), ping_ok=lambda _v: True, ping_fail=fake_fail)
    assert out3["status"] == "alert"
    assert out3["fail_ping_attempted"] is False
    assert out3["fail_ping_delivered"] is False
    assert out3["deduplicated"] is True
    assert len(attempts) == 2


def test_unacked_fail_delivery_stays_visible_on_early_recovery(caplog):
    r = _seed_redis(
        T0,
        kalshi_stop={"stop_reported": True, "source": "kalshi", "reason": "identity_changed", "dyno": "worker-ws.1", "reported_at": T0.isoformat()},
        poly_live={"bound": True, "authority_state": "ready", "incarnation": 4, "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(), "dyno": "worker-ws.1"},
        kalshi_receipt=_receipt("kalshi", T0),
        poly_receipt=_receipt("polymarket", T0),
    )
    out1 = run_dnpl_alert_check(r, now=T0, ping_ok=lambda _v: True, ping_fail=lambda _v: False)
    assert out1["fail_ping_attempted"] is True
    assert out1["fail_ping_delivered"] is False

    # Recover at T0 + 80s (continuous poll gap <= 90s) with strictly newer live markers and receipts.
    t_rec = T0 + timedelta(seconds=80)
    r.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
        "stop_reported": True,
        "source": "kalshi",
        "reason": "identity_changed",
        "dyno": "worker-ws.1",
        "reported_at": (t_rec - timedelta(seconds=200)).isoformat(),
    })
    r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
        "bound": True,
        "authority_state": "ready",
        "incarnation": 4,
        "frames_published_total": 400,
        "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
        "bound": True,
        "authority_state": "ready",
        "incarnation": 4,
        "frames_published_total": 500,
        "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_receipt("kalshi", t_rec, age_s=5.0))
    r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_receipt("polymarket", t_rec, age_s=5.0))

    with caplog.at_level("WARNING"):
        rec = run_dnpl_alert_check(r, now=t_rec, ping_ok=lambda _v: True, ping_fail=lambda _v: True)
    assert rec["status"] == "ok"
    assert rec["unacked_fail_delivery"] is not None
    assert rec["unacked_fail_delivery"]["fail_acknowledged"] is False
    assert rec["unacked_fail_delivery"]["fail_attempts"] == 1
    persisted = json.loads(r.data[MONITOR_STATE_REDIS_KEY])
    assert persisted["last_unacked_outage"]["fail_acknowledged"] is False
    assert "recovered before /fail delivery was acknowledged" in caplog.text


def test_startup_rebind_log_parser_and_disabled_mode():
    examples = [
        "app[worker-ws.1]: DNPL_STARTUP_REBIND_OFF code=missing_config reason=missing_redis_url latch=stay_committed fallback_mode=committed_only",
        "app[worker-ws.1]: DNPL_STARTUP_REBIND_OFF code=error reason=error:ConnectionError latch=stay_committed fallback_mode=committed_only",
        "app[worker-ws.1]: DNPL_STARTUP_REBIND_OFF code=refused reason=flap_cooldown_300s latch=failed_primary fallback_mode=committed_only",
    ]
    for line in examples:
        parsed = parse_startup_rebind_log_line(line)
        assert parsed is not None
        assert parsed["alarm"] is True
        assert parsed["known_code"] is True
        assert parsed["confirmed_committed_delivery"] is False

    for code in sorted(STARTUP_REBIND_OFF_CODES):
        p = parse_startup_rebind_log_line(
            f"DNPL_STARTUP_REBIND_OFF code={code} reason=test latch=stay_committed fallback_mode=committed_only"
        )
        assert p is not None and p["alarm"] is True and p["code"] == code and p["known_code"] is True

    calls: list[str] = []
    dis = handle_startup_rebind_log_line(
        "app[worker-ws.1]: DNPL_STARTUP_REBIND_DISABLED reason=disabled fallback_mode=committed_only",
        ping_fail=lambda v: calls.append(v) or True,
        now=T0,
    )
    assert dis["matched"] is True
    assert dis["alarm"] is False
    assert dis["category"] == "startup_rebind_disabled"
    assert calls == []
    assert parse_startup_rebind_log_line("INFO unrelated heartbeat line") is None


def test_end_to_end_loopback_receiver_startup_stalled_and_redis_down(monkeypatch):
    server, thread, base_url, hits = _start_loopback_receiver()
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, base_url)
    monkeypatch.setenv(STARTUP_REBIND_HEARTBEAT_ENV_VAR, f"{base_url}-startup")
    try:
        # 1. Startup rebind failure log line (zero Redis) -> real HTTP /fail 200 on separate heartbeat.
        res_log = handle_startup_rebind_log_line(
            "app[worker-ws.1]: DNPL_STARTUP_REBIND_OFF code=error reason=error:ConnectionError latch=stay_committed fallback_mode=committed_only",
            now=T0,
        )
        assert res_log["alarm"] is True
        assert res_log["confirmed_delivery"] is True
        assert res_log["confirmed_committed_delivery"] is False
        assert res_log["detection_ms"] >= 0.0
        assert res_log["send_ms"] is not None and res_log["send_ms"] >= 0.0
        assert hits[-1] == "/api/v1/heartbeat/invented-tok-477-startup/fail"

        # 2. Stalled worker (empty Redis) -> /fail, dedup on tick 2, recovery -> healthy GET.
        hits_before = len(hits)
        r_stalled = _FakeRedis()
        st1 = run_dnpl_alert_check(r_stalled, now=T0)
        assert st1["status"] == "alert"
        assert st1["category"] == "silent_worker"
        assert st1["confirmed_delivery"] is True
        assert st1["send_ms"] is not None
        assert hits[hits_before:] == ["/api/v1/heartbeat/invented-tok-477/fail"]

        st2 = run_dnpl_alert_check(r_stalled, now=T0 + timedelta(seconds=60))
        assert st2["deduplicated"] is True
        assert len(hits[hits_before:]) == 1

        t_rec = T0 + timedelta(seconds=120)
        r_stalled.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 100, "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r_stalled.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 200, "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r_stalled.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_receipt("kalshi", t_rec, age_s=5.0))
        r_stalled.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_receipt("polymarket", t_rec, age_s=5.0))
        rec = run_dnpl_alert_check(r_stalled, now=t_rec)
        assert rec["status"] == "ok"
        assert rec["confirmed_delivery"] is True
        assert hits[hits_before:] == [
            "/api/v1/heartbeat/invented-tok-477/fail",
            "/api/v1/heartbeat/invented-tok-477",
        ]

        # 3. Unavailable Redis -> real HTTP /fail 200.
        hits_r = len(hits)
        res_redis = run_dnpl_alert_check(_FakeRedis(fail_mget=True), now=T0)
        assert res_redis["status"] == "alert"
        assert res_redis["category"] == "unavailable_evidence"
        assert res_redis["confirmed_delivery"] is True
        assert res_redis["send_ms"] is not None
        assert hits[hits_r:] == ["/api/v1/heartbeat/invented-tok-477/fail"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_separation_invariants_and_dead_mans_switch():
    assert tasks_mod.celery_app.conf.task_routes["app.tasks.check_dnpl_alert"] == {"queue": "realtime"}
    beat = tasks_mod.celery_app.conf.beat_schedule
    assert "check-dnpl-alert" in beat
    assert beat["check-dnpl-alert"]["task"] == "app.tasks.check_dnpl_alert"
    assert beat["check-dnpl-alert"]["schedule"] == float(MONITOR_INTERVAL_S)
    assert beat["heartbeat"]["task"] == "app.tasks.heartbeat"

    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    res_ok = evaluate_dnpl_alert(_health(T0), receipts, {}, now=T0)
    assert res_ok["reader_delivery_verified"] is False
    assert res_ok["ordinary_site_health_coupled"] is False
    assert res_ok["evidence_scope"] == "producer_and_health_only"

    last_ping_s = 0
    dead_man_paged_at_s = None
    for sec in range(0, 301, 30):
        if sec - last_ping_s >= BETTERSTACK_PERIOD_S + BETTERSTACK_GRACE_S:
            dead_man_paged_at_s = sec
            break
    assert dead_man_paged_at_s == 240
    assert MONITOR_INTERVAL_S == 60
    assert FROZEN_COUNTER_WINDOW_S + MONITOR_INTERVAL_S == 240


@pytest.mark.parametrize("stopped_source", ["kalshi", "polymarket"])
def test_expired_stop_with_unbound_quiet_receipt_never_closes_active_outage(stopped_source):
    other_source = "polymarket" if stopped_source == "kalshi" else "kalshi"
    live_prefix = PREVIEW_AUTHORITY_LIVE_KEY_PREFIX
    stop_prefix = PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX
    rcpt_prefix = PREVIEW_RECEIPT_REDIS_KEY_PREFIX

    # Tick 0: identity_changed stop on stopped_source, other_source healthy.
    r = _FakeRedis()
    r.data[f"{stop_prefix}{stopped_source}"] = json.dumps({
        "stop_reported": True, "source": stopped_source, "reason": "identity_changed",
        "dyno": "worker-ws.1", "reported_at": T0.isoformat(),
    })
    r.data[f"{live_prefix}{other_source}"] = json.dumps({
        "bound": True, "authority_state": "ready", "incarnation": 4,
        "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{rcpt_prefix}{stopped_source}"] = json.dumps(_receipt(stopped_source, T0, age_s=5.0))
    r.data[f"{rcpt_prefix}{other_source}"] = json.dumps(_receipt(other_source, T0, age_s=5.0))

    ok_calls: list[str] = []
    fail_calls: list[str] = []
    t0_out = run_dnpl_alert_check(
        r, now=T0,
        ping_ok=lambda v: ok_calls.append(v) or True,
        ping_fail=lambda v: fail_calls.append(v) or True,
    )
    assert t0_out["status"] == "alert"
    assert t0_out["fail_ping_delivered"] is True
    assert len(fail_calls) == 1
    assert ok_calls == []

    # Tick 1 (+360s): 300s stop marker expired; stopped_source unbound/unknown with
    # fresh 0-published/0-committed receipt while other_source advances normally.
    # MUST NOT close the active outage!
    t1 = T0 + timedelta(seconds=360)
    del r.data[f"{stop_prefix}{stopped_source}"]
    r.data.pop(f"{live_prefix}{stopped_source}", None)
    r.data[f"{live_prefix}{other_source}"] = json.dumps({
        "bound": True, "authority_state": "ready", "incarnation": 4,
        "frames_published_total": 600, "last_frame_published_at": (t1 - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{rcpt_prefix}{stopped_source}"] = json.dumps(
        _receipt(stopped_source, t1, published=0, committed=0, preview_errors=0, age_s=5.0)
    )
    r.data[f"{rcpt_prefix}{other_source}"] = json.dumps(_receipt(other_source, t1, age_s=5.0))

    t1_out = run_dnpl_alert_check(
        r, now=t1,
        ping_ok=lambda v: ok_calls.append(v) or True,
        ping_fail=lambda v: fail_calls.append(v) or True,
    )
    assert t1_out["status"] == "alert"
    assert t1_out["category"] == "unconfirmed_recovery"
    assert t1_out["next_state"]["active_outage"] is True
    assert t1_out["deduplicated"] is True
    assert t1_out["sources"][stopped_source]["ok"] is False
    assert ok_calls == []
    assert len(fail_calls) == 1

    # Tick 2 (+430s, gap 70s <= 90s from t1=+360s): stopped_source returns bound/ready with post-gap
    # positive publish & zero preview errors -> cleanly closes outage and sends 1 ok ping.
    t2 = T0 + timedelta(seconds=430)
    r.data[f"{live_prefix}{stopped_source}"] = json.dumps({
        "bound": True, "authority_state": "ready", "incarnation": 4,
        "frames_published_total": 50, "last_frame_published_at": (t2 - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{live_prefix}{other_source}"] = json.dumps({
        "bound": True, "authority_state": "ready", "incarnation": 4,
        "frames_published_total": 700, "last_frame_published_at": (t2 - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{rcpt_prefix}{stopped_source}"] = json.dumps(
        _receipt(stopped_source, t2, published=12, committed=10, preview_errors=0, age_s=5.0)
    )
    r.data[f"{rcpt_prefix}{other_source}"] = json.dumps(_receipt(other_source, t2, age_s=5.0))

    t2_out = run_dnpl_alert_check(
        r, now=t2,
        ping_ok=lambda v: ok_calls.append(v) or True,
        ping_fail=lambda v: fail_calls.append(v) or True,
    )
    assert t2_out["status"] == "ok"
    assert t2_out["next_state"]["active_outage"] is False
    assert t2_out["ok_ping_sent"] is True
    assert len(ok_calls) == 1


def test_nonblocking_log_handler_and_betterstack_filter(monkeypatch):
    # Verify exact Better Stack Logs query & filter behavior on captured formats.
    assert BETTERSTACK_STARTUP_REBIND_LOG_QUERY == '"DNPL_STARTUP_REBIND_OFF" -"DNPL_STARTUP_REBIND_DISABLED"'
    for code in sorted(STARTUP_REBIND_OFF_CODES):
        line = f"app[worker-ws.1]: DNPL_STARTUP_REBIND_OFF code={code} reason=test latch=stay_committed fallback_mode=committed_only"
        assert matches_betterstack_startup_rebind_filter(line) is True
    assert matches_betterstack_startup_rebind_filter(
        "app[worker-ws.1]: DNPL_STARTUP_REBIND_DISABLED reason=disabled fallback_mode=committed_only"
    ) is False
    assert matches_betterstack_startup_rebind_filter("INFO worker-ws.1 normal startup") is False

    # Attach non-blocking handler to an isolated logger pointing at a slow (250ms) loopback receiver.
    server, thread, base_url, hits = _start_loopback_receiver(delay_s=0.25)
    monkeypatch.setenv(STARTUP_REBIND_HEARTBEAT_ENV_VAR, base_url)
    done = threading.Event()
    results: list[dict] = []
    test_logger = logging.getLogger("ws_runner.test_477_nonblocking")
    test_logger.handlers.clear()
    test_logger.propagate = False
    handler = install_startup_rebind_alert_handler(
        "ws_runner.test_477_nonblocking",
        on_result=lambda res: (results.append(res), done.set()),
    )
    # Idempotent install returns the same handler.
    assert install_startup_rebind_alert_handler("ws_runner.test_477_nonblocking") is handler
    try:
        t0 = time.monotonic()
        test_logger.error(
            "DNPL_STARTUP_REBIND_OFF code=missing_config reason=missing_redis_url latch=stay_committed fallback_mode=committed_only"
        )
        emit_elapsed_ms = (time.monotonic() - t0) * 1000.0
        # Must return immediately without waiting for the 250ms HTTP receiver.
        assert emit_elapsed_ms < 100.0
        assert done.wait(timeout=3.0) is True
        assert len(results) == 1
        assert results[0]["confirmed_delivery"] is True
        assert results[0]["confirmed_committed_delivery"] is False
        assert results[0]["send_ms"] >= 200.0
        assert hits == ["/api/v1/heartbeat/invented-tok-477/fail"]

        # Deliberate disabled line triggers zero HTTP calls.
        test_logger.info("DNPL_STARTUP_REBIND_DISABLED reason=disabled fallback_mode=committed_only")
        assert len(hits) == 1

        # Dead loopback port must still return immediately and never raise.
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        monkeypatch.setenv(STARTUP_REBIND_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{dead_port}/api/v1/heartbeat/dead")
        done.clear()
        results.clear()
        t1 = time.monotonic()
        test_logger.error(
            "DNPL_STARTUP_REBIND_OFF code=error reason=error:ConnectionError latch=stay_committed fallback_mode=committed_only"
        )
        assert (time.monotonic() - t1) * 1000.0 < 100.0
        assert done.wait(timeout=3.0) is True
        assert results[0]["confirmed_delivery"] is False
    finally:
        test_logger.handlers.clear()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _snapshot_at(
    source: str,
    window_end: datetime,
    *,
    emitted_at: datetime | None = None,
    published: int = 20,
    committed: int = 15,
    preview_errors: int = 0,
    authority_refused: int = 0,
) -> dict:
    emit = emitted_at or window_end
    return {
        "source": source,
        "window_start": (window_end - timedelta(seconds=60)).isoformat(),
        "window_end": window_end.isoformat(),
        "window_end_ms": int(round(window_end.timestamp() * 1000)),
        "window_s": 60.0,
        "published": published,
        "committed": committed,
        "preview_errors": preview_errors,
        "authority_refused": authority_refused,
        "revoked": 0,
        "unpreviewed": 0,
        "emitted_at": emit.isoformat(),
        "emitted_at_ms": int(round(emit.timestamp() * 1000)),
        "dyno": "worker-ws.1",
    }


async def test_delayed_older_receipt_write_cannot_overwrite_newer_error(monkeypatch):
    """Exact Coordinator race reproduction (PR #16280 comment 7877219507)."""
    lock = threading.Lock()
    entered_old = threading.Event()
    release_old = threading.Event()
    old_done = threading.Event()
    store: dict[str, str] = {}
    ttls: dict[str, int] = {}

    class _AtomicBlockingRedis:
        def eval(
            self,
            script,
            numkeys,
            key,
            fail_key,
            payload,
            ttl_s,
            new_end,
            new_emit,
            new_fail,
            new_partial=0,
            failure_id="",
            fail_ttl_s=1800,
        ):
            assert script == _PREVIEW_RECEIPT_ATOMIC_SET_LUA
            assert numkeys == 2
            candidate = json.loads(payload)
            if int(candidate["window_end_ms"]) == int(round((T0 + timedelta(seconds=60)).timestamp() * 1000)):
                entered_old.set()
                release_old.wait(timeout=5.0)
            try:
                with lock:
                    if fail_key and int(new_fail) == 1 and should_replace_preview_receipt_failure(store.get(fail_key), candidate):
                        fdoc = dict(candidate)
                        if failure_id:
                            fdoc["failure_id"] = failure_id
                        store[fail_key] = json.dumps(fdoc)
                    if should_replace_preview_receipt(store.get(key), candidate):
                        store[key] = payload
                        ttls[key] = int(ttl_s)
                        return 1
                    return 0
            finally:
                if int(candidate["window_end_ms"]) == int(round((T0 + timedelta(seconds=60)).timestamp() * 1000)):
                    old_done.set()

    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda: _AtomicBlockingRedis())

    t_old = T0 + timedelta(seconds=60)
    t_new_err = T0 + timedelta(seconds=90)
    t_eval = T0 + timedelta(seconds=95)
    t_recover = T0 + timedelta(seconds=120)
    t_eval_rec = T0 + timedelta(seconds=125)

    # 1. Older healthy write enters eval and blocks past the 0.5s wait_for timeout.
    old_snap = _snapshot_at("kalshi", t_old, published=40, committed=30, preview_errors=0)
    t_call = time.monotonic()
    await _write_preview_receipt_snapshot(old_snap)
    assert time.monotonic() - t_call < 1.5
    assert entered_old.wait(timeout=2.0) is True
    assert old_done.is_set() is False

    # 2. Newer partial window with preview_errors=1 lands while older thread is still blocked.
    err_snap = _snapshot_at("kalshi", t_new_err, published=5, committed=5, preview_errors=1)
    await _write_preview_receipt_snapshot(err_snap)
    key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"
    assert json.loads(store[key])["preview_errors"] == 1
    assert ttls[key] == PREVIEW_RECEIPT_REDIS_TTL_S

    # Evaluator reports preview_errors.
    h = _health(t_eval)
    poly_ok = _snapshot_at("polymarket", t_new_err, published=30, committed=20, preview_errors=0)
    res_before = evaluate_dnpl_alert(h, {"kalshi": store[key], "polymarket": poly_ok}, {}, now=t_eval)
    assert res_before["status"] == "alert"
    assert res_before["category"] == "preview_errors"

    # 3. Release delayed older healthy write -> atomic compare rejects it; error stays!
    release_old.set()
    assert old_done.wait(timeout=2.0) is True
    assert json.loads(store[key])["preview_errors"] == 1
    assert json.loads(store[key])["window_end_ms"] == err_snap["window_end_ms"]
    assert ttls[key] == PREVIEW_RECEIPT_REDIS_TTL_S
    res_after = evaluate_dnpl_alert(h, {"kalshi": store[key], "polymarket": poly_ok}, {}, now=t_eval)
    assert res_after["status"] == "alert"
    assert res_after["category"] == "preview_errors"

    # 4. Genuine later healthy window cleanly replaces error and recovers to ok.
    rec_snap = _snapshot_at("kalshi", t_recover, published=25, committed=20, preview_errors=0)
    await _write_preview_receipt_snapshot(rec_snap)
    assert json.loads(store[key])["preview_errors"] == 0
    assert json.loads(store[key])["window_end_ms"] == rec_snap["window_end_ms"]
    assert ttls[key] == PREVIEW_RECEIPT_REDIS_TTL_S
    res_rec = evaluate_dnpl_alert(
        _health(t_eval_rec),
        {"kalshi": store[key], "polymarket": _snapshot_at("polymarket", t_recover)},
        {},
        now=t_eval_rec,
    )
    assert res_rec["status"] == "ok"


def test_equal_time_receipt_windows_fail_safe():
    w_end = T0 + timedelta(seconds=60)
    err_snap = _snapshot_at("kalshi", w_end, emitted_at=w_end, preview_errors=1)
    ok_later_emit = _snapshot_at("kalshi", w_end, emitted_at=w_end + timedelta(seconds=2), preview_errors=0)
    ok_earlier_emit = _snapshot_at("kalshi", w_end, emitted_at=w_end - timedelta(seconds=2), preview_errors=0)
    ok_same = _snapshot_at("kalshi", w_end, emitted_at=w_end, preview_errors=0)

    # Error followed by healthy at same window_end_ms -> rejected (error preserved).
    assert should_replace_preview_receipt(json.dumps(err_snap), ok_later_emit) is False
    assert should_replace_preview_receipt(json.dumps(err_snap), ok_same) is False

    # Healthy followed by error at same window_end_ms -> accepted (upgrades to error).
    assert should_replace_preview_receipt(json.dumps(ok_later_emit), err_snap) is True

    # Older emitted_at_ms at same window_end_ms and same failure state -> rejected.
    assert should_replace_preview_receipt(json.dumps(ok_same), ok_earlier_emit) is False
    assert should_replace_preview_receipt(json.dumps(ok_same), ok_later_emit) is True


def test_startup_alarm_stays_independent_after_redis_state_loss(monkeypatch):
    """Coordinator Case 1 (PR #16280 comment 7877527074) via real HTTP sender callbacks."""
    assert STARTUP_REBIND_HEARTBEAT_ENV_VAR != HEARTBEAT_ENV_VAR
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(STARTUP_REBIND_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/startup")

    done = threading.Event()
    results: list[dict] = []
    test_logger = logging.getLogger("ws_runner.test_477_case1")
    test_logger.handlers.clear()
    test_logger.propagate = False
    install_startup_rebind_alert_handler(
        "ws_runner.test_477_case1",
        on_result=lambda res: (results.append(res), done.set()),
    )
    try:
        # Feed OFF line at T0 through the real startup handler.
        test_logger.error(
            "DNPL_STARTUP_REBIND_OFF code=error reason=error:ConnectionError latch=stay_committed fallback_mode=committed_only"
        )
        assert done.wait(timeout=3.0) is True
        assert len(results) == 1
        assert results[0]["confirmed_delivery"] is True

        # Poll at T0 + 2s with pre-failure live markers (T0 - 10s), receipts (T0 - 5s),
        # and NO saved monitor state (simulating Redis state loss).
        t_poll = T0 + timedelta(seconds=2)
        t_marker = T0 - timedelta(seconds=10)
        t_rcpt = T0 - timedelta(seconds=5)
        r = _seed_redis(
            t_poll,
            kalshi_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 100, "last_frame_published_at": t_marker.isoformat(),
                "dyno": "worker-ws.1",
            },
            poly_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 200, "last_frame_published_at": t_marker.isoformat(),
                "dyno": "worker-ws.1",
            },
            kalshi_receipt=_snapshot_at("kalshi", t_rcpt, emitted_at=t_rcpt, published=30, committed=20),
            poly_receipt=_snapshot_at("polymarket", t_rcpt, emitted_at=t_rcpt, published=40, committed=25),
        )
        poll_out = run_dnpl_alert_check(r, now=t_poll)
        assert poll_out["status"] == "baseline_pending"
        assert poll_out["ok_ping_sent"] is False

        assert "/startup/fail" in hits
        # Normal poll MUST NEVER send OK to the startup heartbeat, and withholds OK
        # on missing monitor state until a clean post-observation minute arrives.
        assert "/startup" not in hits
        assert "/poll" not in hits
        assert hits == ["/startup/fail"]

        # Genuine post-observation clean minute clears /poll, still never touches /startup.
        t_clean = t_poll + timedelta(seconds=75)
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 130, "last_frame_published_at": (t_clean - timedelta(seconds=5)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 230, "last_frame_published_at": (t_clean - timedelta(seconds=5)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _snapshot_at("kalshi", t_clean - timedelta(seconds=5), emitted_at=t_clean - timedelta(seconds=4))
        )
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _snapshot_at("polymarket", t_clean - timedelta(seconds=5), emitted_at=t_clean - timedelta(seconds=4))
        )
        rec_out = run_dnpl_alert_check(r, now=t_clean)
        assert rec_out["status"] == "ok"
        assert "/startup" not in hits
        assert hits == ["/startup/fail", "/poll"]
    finally:
        test_logger.handlers.clear()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_late_emitted_pre_outage_receipt_window_cannot_clear_outage(monkeypatch):
    """Coordinator Case 2 (PR #16280 comment 7877527074) via real HTTP sender callbacks."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")

    def _window_rcpt(source: str, w_start: datetime, w_end: datetime, emitted: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": emitted.isoformat(),
            "emitted_at_ms": int(round(emitted.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    try:
        # 1. Start an acknowledged outage with empty storage at T0.
        r = _FakeRedis()
        out0 = run_dnpl_alert_check(r, now=T0)
        assert out0["status"] == "alert"
        assert out0["fail_ping_delivered"] is True
        assert hits == ["/poll/fail"]

        # 2. At T0+80s, live markers at T0+70s and receipts covering T0-70s..T0-10s emitted at T0+75s -> STAY ALERT.
        t_80 = T0 + timedelta(seconds=80)
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 150, "last_frame_published_at": (T0 + timedelta(seconds=70)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 250, "last_frame_published_at": (T0 + timedelta(seconds=70)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _window_rcpt("kalshi", T0 - timedelta(seconds=70), T0 - timedelta(seconds=10), T0 + timedelta(seconds=75))
        )
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _window_rcpt("polymarket", T0 - timedelta(seconds=70), T0 - timedelta(seconds=10), T0 + timedelta(seconds=75))
        )
        out_old_win = run_dnpl_alert_check(r, now=t_80)
        assert out_old_win["status"] == "alert"
        assert out_old_win["category"] == "stale_recovery_marker"
        assert out_old_win["deduplicated"] is True
        assert hits == ["/poll/fail"]

        # 3. Straddling window (T0-30s..T0+30s emitted at T0+31s) -> STAY ALERT.
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _window_rcpt("kalshi", T0 - timedelta(seconds=30), T0 + timedelta(seconds=30), T0 + timedelta(seconds=31))
        )
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _window_rcpt("polymarket", T0 - timedelta(seconds=30), T0 + timedelta(seconds=30), T0 + timedelta(seconds=31))
        )
        out_straddle = run_dnpl_alert_check(r, now=t_80)
        assert out_straddle["status"] == "alert"
        assert out_straddle["category"] == "stale_recovery_marker"
        assert hits == ["/poll/fail"]

        # 4. Control: old live marker (T0-10s) with later clean minute (T0+10s..T0+70s) -> STAY ALERT.
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 150, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 250, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _window_rcpt("kalshi", T0 + timedelta(seconds=10), T0 + timedelta(seconds=70), T0 + timedelta(seconds=71))
        )
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _window_rcpt("polymarket", T0 + timedelta(seconds=10), T0 + timedelta(seconds=70), T0 + timedelta(seconds=71))
        )
        out_old_marker = run_dnpl_alert_check(r, now=t_80)
        assert out_old_marker["status"] == "alert"
        assert out_old_marker["category"] == "stale_recovery_marker"
        assert hits == ["/poll/fail"]

        # 5. Genuine recovery: live markers at T0+70s AND clean minute T0+10s..T0+70s emitted at T0+71s -> OK.
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 160, "last_frame_published_at": (T0 + timedelta(seconds=70)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 260, "last_frame_published_at": (T0 + timedelta(seconds=70)).isoformat(),
            "dyno": "worker-ws.1",
        })
        out_rec = run_dnpl_alert_check(r, now=t_80)
        assert out_rec["status"] == "ok"
        assert out_rec["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_failed_state_write_and_missing_monitor_record_never_clear_on_old_evidence(monkeypatch):
    """Checker FAIL Case 1 (PR #16280 comment 7877690735) via real HTTP sender callbacks."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 30, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    try:
        # Subcase A: MGET and monitor state SET both raise at T0; Redis recovers at T0+60s
        # with the same pre-outage markers (T0-10s) and receipts (T0-5s).
        r = _seed_redis(
            T0,
            kalshi_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 100, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            },
            poly_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            },
            kalshi_receipt=_rcpt("kalshi", T0 - timedelta(seconds=65), T0 - timedelta(seconds=5)),
            poly_receipt=_rcpt("polymarket", T0 - timedelta(seconds=65), T0 - timedelta(seconds=5)),
        )
        r.fail_mget = True
        r.fail_set = True
        out0 = run_dnpl_alert_check(r, now=T0)
        assert out0["status"] == "alert"
        assert out0["category"] == "unavailable_evidence"
        assert out0["fail_ping_delivered"] is True
        assert out0["state_persisted"] is False
        assert out0["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert MONITOR_STATE_REDIS_KEY not in r.data
        assert hits == ["/monitor-error/fail"]

        r.fail_mget = False
        r.fail_set = False
        t_60 = T0 + timedelta(seconds=60)
        out1 = run_dnpl_alert_check(r, now=t_60)
        assert out1["status"] == "alert"
        assert out1["category"] == "stale_recovery_marker"
        assert out1["state_persisted"] is True
        assert out1["alert_channel"] == HEARTBEAT_ENV_VAR
        assert out1["fail_ping_delivered"] is True
        assert hits == ["/monitor-error/fail", "/poll/fail"]

        # Control: a later clean minute and newer live markers recover cleanly on /poll;
        # /monitor-error never receives OK.
        t_120 = T0 + timedelta(seconds=120)
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 140, "last_frame_published_at": (T0 + timedelta(seconds=110)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 240, "last_frame_published_at": (T0 + timedelta(seconds=110)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", T0 + timedelta(seconds=55), T0 + timedelta(seconds=115))
        )
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", T0 + timedelta(seconds=55), T0 + timedelta(seconds=115))
        )
        out_rec = run_dnpl_alert_check(r, now=t_120)
        assert out_rec["status"] == "ok"
        assert out_rec["ok_ping_sent"] is True
        assert "/monitor-error" not in hits
        assert hits == ["/monitor-error/fail", "/poll/fail", "/poll"]

        # Subcase B: monitor record missing on second read (cross-process / evicted state).
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r2 = _seed_redis(
            T0,
            kalshi_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 100, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            },
            poly_live={
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            },
            kalshi_receipt=_rcpt("kalshi", T0 - timedelta(seconds=65), T0 - timedelta(seconds=5)),
            poly_receipt=_rcpt("polymarket", T0 - timedelta(seconds=65), T0 - timedelta(seconds=5)),
        )
        b1 = run_dnpl_alert_check(r2, now=t_60)
        assert b1["status"] == "baseline_pending"
        assert b1["category"] == "missing_monitor_state"
        assert b1["ok_ping_sent"] is False
        assert hits == []

        # Still pre-baseline evidence at T0+120s -> still withheld.
        b2 = run_dnpl_alert_check(r2, now=t_120)
        assert b2["status"] == "baseline_pending"
        assert b2["ok_ping_sent"] is False
        assert hits == []

        # Post-baseline clean minute (T0+70..T0+130) + markers at T0+130 -> sends OK.
        t_140 = T0 + timedelta(seconds=140)
        r2.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 150, "last_frame_published_at": (T0 + timedelta(seconds=130)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r2.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 250, "last_frame_published_at": (T0 + timedelta(seconds=130)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r2.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", T0 + timedelta(seconds=70), T0 + timedelta(seconds=130))
        )
        r2.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", T0 + timedelta(seconds=70), T0 + timedelta(seconds=130))
        )
        b3 = run_dnpl_alert_check(r2, now=t_140)
        assert b3["status"] == "ok"
        assert b3["ok_ping_sent"] is True
        assert hits == ["/poll"]

        # Subcase C: normal continuous quiet period (established healthy state) sends OK every minute.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r3 = _FakeRedis()
        for idx, offset_s in enumerate((-120, -60, 0)):
            ts = T0 + timedelta(seconds=offset_s)
            for s_idx, src in enumerate(("kalshi", "polymarket")):
                r3.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                    "bound": True, "authority_state": "ready", "incarnation": 4,
                    "frames_published_total": 100 + idx * 30 + s_idx * 100,
                    "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                    "dyno": "worker-ws.1",
                })
                r3.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=20, committed=15)
                )
            init_out = run_dnpl_alert_check(r3, now=ts)
            if offset_s == 0:
                assert init_out["status"] == "ok"
                assert init_out["ok_ping_sent"] is True
        hits.clear()
        for src in ("kalshi", "polymarket"):
            r3.data.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)
            r3.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, T0 - timedelta(seconds=5), T0 + timedelta(seconds=55), published=0, committed=0)
            )
        q1 = run_dnpl_alert_check(r3, now=T0 + timedelta(seconds=60))
        assert q1["status"] == "ok"
        assert q1["category"] == "quiet_period_ok"
        assert q1["ok_ping_sent"] is True
        assert hits == ["/poll"]

        t_120 = T0 + timedelta(seconds=120)
        r3.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", T0 + timedelta(seconds=55), T0 + timedelta(seconds=115), published=0, committed=0)
        )
        r3.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", T0 + timedelta(seconds=55), T0 + timedelta(seconds=115), published=0, committed=0)
        )
        q2 = run_dnpl_alert_check(r3, now=t_120)
        assert q2["status"] == "ok"
        assert q2["category"] == "quiet_period_ok"
        assert q2["ok_ping_sent"] is True
        assert hits == ["/poll", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_older_healthy_record_never_overrides_failed_write_or_stale_gap(monkeypatch):
    """Checker FAIL Case 1 (PR #16280 comment 7877846707): same-client & fresh-process."""
    assert STATE_CONTINUITY_GAP_S == 90.0
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(r: _FakeRedis, ts: datetime, count_base: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": count_base + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5))
            )

    try:
        # Part A: same client — poll T-180, T-120, T-60 (T-60 sends OK), then fail MGET+SET at T0,
        # restore T-60 Redis snapshot at T0+60s -> newer local outage wins, zero OK.
        r = _FakeRedis()
        for step, offset_s in enumerate((-180, -120, -60)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(r, ts, 100 + step * 30)
            out = run_dnpl_alert_check(r, now=ts)
            if offset_s == -60:
                assert out["status"] == "ok"
                assert out["ok_ping_sent"] is True
        saved_t_minus_60 = dict(r.data)
        assert hits == ["/poll"]

        r.fail_mget = True
        r.fail_set = True
        out_fail = run_dnpl_alert_check(r, now=T0)
        assert out_fail["status"] == "alert"
        assert out_fail["fail_ping_delivered"] is True
        assert out_fail["state_persisted"] is False
        assert out_fail["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert hits == ["/poll", "/monitor-error/fail"]

        r.fail_mget = False
        r.fail_set = False
        r.data = dict(saved_t_minus_60)
        t_60 = T0 + timedelta(seconds=60)
        out_stale = run_dnpl_alert_check(r, now=t_60)
        assert out_stale["status"] == "alert"
        assert out_stale["category"] == "stale_recovery_marker"
        assert out_stale["state_persisted"] is True
        assert out_stale["fail_ping_delivered"] is True
        assert hits == ["/poll", "/monitor-error/fail", "/poll/fail"]

        # Updating only one source still stays in alert.
        t_120 = T0 + timedelta(seconds=120)
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 300,
            "last_frame_published_at": (t_120 - timedelta(seconds=10)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", t_120 - timedelta(seconds=65), t_120 - timedelta(seconds=5))
        )
        out_one = run_dnpl_alert_check(r, now=t_120)
        assert out_one["status"] == "alert"
        assert out_one["category"] == "single_source_stopped"
        assert out_one["deduplicated"] is False
        assert hits == ["/poll", "/monitor-error/fail", "/poll/fail", "/poll/fail"]
        out_one_repeat = run_dnpl_alert_check(r, now=t_120)
        assert out_one_repeat["status"] == "alert"
        assert out_one_repeat["deduplicated"] is True
        assert hits == ["/poll", "/monitor-error/fail", "/poll/fail", "/poll/fail"]

        # Updating both sources with clean post-T0+120s windows recovers on /poll;
        # /monitor-error never receives OK.
        t_190 = T0 + timedelta(seconds=190)
        _seed_at(r, t_190, 400)
        out_rec = run_dnpl_alert_check(r, now=t_190)
        assert out_rec["status"] == "ok"
        assert out_rec["ok_ping_sent"] is True
        assert "/monitor-error" not in hits
        assert hits == ["/poll", "/monitor-error/fail", "/poll/fail", "/poll/fail", "/poll"]

        # Part B: fresh process (no local fallback) with older healthy Redis state at T0-60s
        # (gap=120s > 90s) and pre-outage markers (T0-10s) / receipts (ending T0-5s) -> withheld.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r_fresh = _FakeRedis()
        _seed_at(r_fresh, T0, 500)
        r_fresh.data[MONITOR_STATE_REDIS_KEY] = json.dumps({
            "sources": {},
            "active_outage": False,
            "baseline_pending": False,
            "baseline_observed_at": None,
            "state_updated_at": (T0 - timedelta(seconds=60)).isoformat(),
        })
        f1 = run_dnpl_alert_check(r_fresh, now=t_60)
        assert f1["status"] == "baseline_pending"
        assert f1["category"] == "stale_monitor_state"
        assert f1["ok_ping_sent"] is False
        assert hits == []

        # Updating only one source at T0+140s still withholds OK.
        t_140 = T0 + timedelta(seconds=140)
        r_fresh.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 600,
            "last_frame_published_at": (t_140 - timedelta(seconds=10)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", t_140 - timedelta(seconds=65), t_140 - timedelta(seconds=5))
        )
        f2 = run_dnpl_alert_check(r_fresh, now=t_140)
        assert f2["status"] == "baseline_pending"
        assert f2["ok_ping_sent"] is False
        assert hits == []

        # Updating both sources with clean post-baseline windows recovers.
        _seed_at(r_fresh, t_140, 700)
        f3 = run_dnpl_alert_check(r_fresh, now=t_140)
        assert f3["status"] == "ok"
        assert f3["ok_ping_sent"] is True
        assert hits == ["/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_state_loss_with_quiet_receipts_never_clears_open_alarm(monkeypatch):
    """Checker FAIL Case 2 (PR #16280 comment 7877846707) via real HTTP sender callbacks."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int, committed: int) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    try:
        # 1. Empty Redis at T0 sends FAIL.
        r_down = _FakeRedis()
        o0 = run_dnpl_alert_check(r_down, now=T0)
        assert o0["status"] == "alert"
        assert o0["fail_ping_delivered"] is True
        assert hits == ["/poll/fail"]

        # 2. Fresh client with no monitor record at T0+60s sees clean 0/0 receipts [T0, T0+60] -> hold.
        reset_dnpl_alert_monitor_fallback_state()
        r_fresh = _FakeRedis()
        t_60 = T0 + timedelta(seconds=60)
        for src in ("kalshi", "polymarket"):
            r_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, T0, t_60, published=0, committed=0)
            )
        p1 = run_dnpl_alert_check(r_fresh, now=t_60)
        assert p1["status"] == "baseline_pending"
        assert p1["ok_ping_sent"] is False
        assert hits == ["/poll/fail"]

        # 3. At T0+120s, clean 0/0 receipts [T0+60, T0+120] with no live markers -> STILL HOLD (never quiet OK).
        t_120 = T0 + timedelta(seconds=120)
        for src in ("kalshi", "polymarket"):
            r_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, t_60, t_120, published=0, committed=0)
            )
        p2 = run_dnpl_alert_check(r_fresh, now=t_120)
        assert p2["status"] == "baseline_pending"
        assert p2["ok_ping_sent"] is False
        assert hits == ["/poll/fail"]

        # 4. Actual bound live markers (T0+130s) and clean positive minutes [T0+70, T0+130] -> OK.
        t_140 = T0 + timedelta(seconds=140)
        for src in ("kalshi", "polymarket"):
            r_fresh.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 50,
                "last_frame_published_at": (T0 + timedelta(seconds=130)).isoformat(),
                "dyno": "worker-ws.1",
            })
            r_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, T0 + timedelta(seconds=70), T0 + timedelta(seconds=130), published=20, committed=15)
            )
        p3 = run_dnpl_alert_check(r_fresh, now=t_140)
        assert p3["status"] == "ok"
        assert p3["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_stale_pending_and_active_records_and_renewed_evidence_loss(monkeypatch):
    """Coordinator CHANGES (PR #16280 comment 7877944916) via real HTTP sender callbacks."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 25, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_src(r: _FakeRedis, src: str, w_start: datetime, w_end: datetime, pub_at: datetime, count: int) -> None:
        r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": pub_at.isoformat(),
            "dyno": "worker-ws.1",
        })
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_rcpt(src, w_start, w_end))

    t_m120 = T0 - timedelta(seconds=120)
    t_m60 = T0 - timedelta(seconds=60)
    t_0 = T0
    t_p60 = T0 + timedelta(seconds=60)
    t_p140 = T0 + timedelta(seconds=140)

    try:
        # Case 1: stale baseline_pending record on replacement client.
        r1 = _FakeRedis()
        for src in ("kalshi", "polymarket"):
            _seed_src(r1, src, t_m120 - timedelta(seconds=65), t_m120 - timedelta(seconds=5), t_m120 - timedelta(seconds=10), 100)
        assert run_dnpl_alert_check(r1, now=t_m120)["status"] == "baseline_pending"
        for src in ("kalshi", "polymarket"):
            _seed_src(r1, src, t_m60 - timedelta(seconds=65), t_m60 - timedelta(seconds=5), t_m60 - timedelta(seconds=10), 130)
        assert run_dnpl_alert_check(r1, now=t_m60)["status"] == "baseline_pending"
        saved_pending = dict(r1.data)

        r1.fail_mget = True
        r1.fail_set = True
        c1_fail = run_dnpl_alert_check(r1, now=t_0)
        assert c1_fail["status"] == "alert"
        assert c1_fail["fail_ping_delivered"] is True
        assert c1_fail["state_persisted"] is False
        assert c1_fail["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert hits == ["/monitor-error/fail"]

        reset_dnpl_alert_monitor_fallback_state()
        r1_rep = _FakeRedis(saved_pending)
        for src in ("kalshi", "polymarket"):
            _seed_src(r1_rep, src, t_0 - timedelta(seconds=65), t_0 - timedelta(seconds=5), t_0 - timedelta(seconds=10), 160)
        c1_stale = run_dnpl_alert_check(r1_rep, now=t_p60)
        assert c1_stale["status"] == "baseline_pending"
        assert c1_stale["category"] == "stale_monitor_state"
        assert c1_stale["ok_ping_sent"] is False
        assert hits == ["/monitor-error/fail"]

        # One-sided update at +140s still withholds OK.
        _seed_src(r1_rep, "kalshi", t_p60 + timedelta(seconds=10), t_p60 + timedelta(seconds=70), t_p60 + timedelta(seconds=70), 200)
        c1_one = run_dnpl_alert_check(r1_rep, now=t_p140)
        assert c1_one["status"] == "baseline_pending"
        assert hits == ["/monitor-error/fail"]

        # Both sources updated past +60s cutoff -> OK on /poll; /monitor-error never receives OK.
        _seed_src(r1_rep, "polymarket", t_p60 + timedelta(seconds=10), t_p60 + timedelta(seconds=70), t_p60 + timedelta(seconds=70), 200)
        c1_rec = run_dnpl_alert_check(r1_rep, now=t_p140)
        assert c1_rec["status"] == "ok"
        assert c1_rec["ok_ping_sent"] is True
        assert "/monitor-error" not in hits
        assert hits == ["/monitor-error/fail", "/poll"]

        # Case 2A: stale active_outage record on replacement client.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r2 = _FakeRedis()
        assert run_dnpl_alert_check(r2, now=t_m120)["status"] == "alert"
        assert run_dnpl_alert_check(r2, now=t_m60)["deduplicated"] is True
        saved_active = dict(r2.data)
        assert hits == ["/poll/fail"]

        r2.fail_mget = True
        r2.fail_set = True
        c2a_loss = run_dnpl_alert_check(r2, now=t_0)
        assert c2a_loss["state_persisted"] is False
        assert c2a_loss["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert c2a_loss["fail_ping_delivered"] is True

        reset_dnpl_alert_monitor_fallback_state()
        r2_rep = _FakeRedis(saved_active)
        for src in ("kalshi", "polymarket"):
            _seed_src(r2_rep, src, t_0 - timedelta(seconds=65), t_0 - timedelta(seconds=5), t_0 - timedelta(seconds=10), 160)
        c2a = run_dnpl_alert_check(r2_rep, now=t_p60)
        assert c2a["status"] == "alert"
        assert c2a["category"] == "stale_recovery_marker"
        assert c2a["deduplicated"] is True
        assert c2a["next_state"]["outage_opened_at"] == t_m120.isoformat()
        assert c2a["next_state"]["recovery_after"] == t_p60.isoformat()
        assert hits == ["/poll/fail", "/monitor-error/fail"]

        # One-sided update past +60s stays in alert; both sources past +60s recovers.
        _seed_src(r2_rep, "kalshi", t_p60 + timedelta(seconds=10), t_p60 + timedelta(seconds=70), t_p60 + timedelta(seconds=70), 210)
        assert run_dnpl_alert_check(r2_rep, now=t_p140)["status"] == "alert"
        _seed_src(r2_rep, "polymarket", t_p60 + timedelta(seconds=10), t_p60 + timedelta(seconds=70), t_p60 + timedelta(seconds=70), 210)
        c2a_rec = run_dnpl_alert_check(r2_rep, now=t_p140)
        assert c2a_rec["status"] == "ok"
        assert c2a_rec["ok_ping_sent"] is True
        assert "/monitor-error" not in hits
        assert hits == ["/poll/fail", "/monitor-error/fail", "/poll"]

        # Case 2B: renewed evidence loss inside open alarm on SAME client.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r3 = _FakeRedis()
        assert run_dnpl_alert_check(r3, now=t_m120)["status"] == "alert"
        assert run_dnpl_alert_check(r3, now=t_m60)["deduplicated"] is True
        saved_same = dict(r3.data)
        assert hits == ["/poll/fail"]

        r3.fail_mget = True
        r3.fail_set = True
        c2b_loss = run_dnpl_alert_check(r3, now=t_0)
        assert c2b_loss["status"] == "alert"
        assert c2b_loss["state_persisted"] is False
        assert c2b_loss["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert c2b_loss["fail_ping_delivered"] is True
        assert c2b_loss["next_state"]["outage_opened_at"] == t_m120.isoformat()
        assert c2b_loss["next_state"]["recovery_after"] == t_0.isoformat()

        r3.fail_mget = False
        r3.fail_set = False
        r3.data = dict(saved_same)
        for src in ("kalshi", "polymarket"):
            _seed_src(r3, src, t_0 - timedelta(seconds=65), t_0 - timedelta(seconds=5), t_0 - timedelta(seconds=10), 160)
        c2b_stale = run_dnpl_alert_check(r3, now=t_p60)
        assert c2b_stale["status"] == "alert"
        assert c2b_stale["category"] == "stale_recovery_marker"
        # Because c2b_loss at t_0 could not read Redis, it did not carry forward the
        # earlier local ack; c2b_stale re-confirms /poll/fail once instead of assuming it.
        assert c2b_stale["deduplicated"] is False
        assert c2b_stale["fail_ping_delivered"] is True
        assert c2b_stale["next_state"]["outage_opened_at"] == t_m120.isoformat()
        assert c2b_stale["next_state"]["recovery_after"] == t_0.isoformat()
        assert hits == ["/poll/fail", "/monitor-error/fail", "/poll/fail"]

        # One-sided update past 0s stays in alert; both sources past 0s recovers.
        t_p80 = T0 + timedelta(seconds=80)
        _seed_src(r3, "kalshi", t_0 + timedelta(seconds=10), t_0 + timedelta(seconds=70), t_0 + timedelta(seconds=70), 220)
        assert run_dnpl_alert_check(r3, now=t_p80)["status"] == "alert"
        _seed_src(r3, "polymarket", t_0 + timedelta(seconds=10), t_0 + timedelta(seconds=70), t_0 + timedelta(seconds=70), 220)
        c2b_rec = run_dnpl_alert_check(r3, now=t_p80)
        assert c2b_rec["status"] == "ok"
        assert c2b_rec["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/monitor-error/fail", "/poll/fail", "/poll"]

        # Continuous quiet control after recovery sends OK every minute with zero false pages.
        for offset_s in (140, 200):
            ts = T0 + timedelta(seconds=offset_s)
            for src in ("kalshi", "polymarket"):
                r3.data.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)
                r3.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=0, committed=0)
                )
            q = run_dnpl_alert_check(r3, now=ts)
            assert q["status"] == "ok"
            assert q["category"] == "quiet_period_ok"
            assert q["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/monitor-error/fail", "/poll/fail", "/poll", "/poll", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_unpersisted_fail_routed_to_separate_channel_across_all_worker_rotations(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878247757): persist-before-ping + fail-only channel."""
    assert UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR != HEARTBEAT_ENV_VAR
    assert UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR != STARTUP_REBIND_HEARTBEAT_ENV_VAR
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    class _SharedFakeRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 25, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(shared: dict[str, str], ts: datetime, count: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            shared[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5))
            )

    try:
        # 1. All 5 rotation patterns (A, AB, ABC, AABB, AAABBB) -> 10 OKs each, 0 /monitor-error hits.
        for pattern in ("A", "AB", "ABC", "AABB", "AAABBB"):
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            shared: dict[str, str] = {}
            clients = {name: _SharedFakeRedis(shared) for name in set(pattern)}
            ok_count = 0
            for tick in range(12):
                ts = T0 + timedelta(seconds=tick * 60)
                _seed_at(shared, ts, 100 + tick * 25)
                res = run_dnpl_alert_check(clients[pattern[tick % len(pattern)]], now=ts)
                if res["status"] == "ok":
                    ok_count += 1
            assert ok_count == 10, pattern
            assert hits == ["/poll"] * 10, pattern

        # 2. A -> B -> A at 85s and 89s: unpersisted FAIL goes to /monitor-error/fail (never cleared by A).
        for last_ok_offset in (-25, -29):
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            shared = {}
            a = _SharedFakeRedis(shared)
            b = _SharedFakeRedis(shared)
            for idx, offset_s in enumerate((last_ok_offset - 120, last_ok_offset - 60, last_ok_offset)):
                ts = T0 + timedelta(seconds=offset_s)
                _seed_at(shared, ts, 100 + idx * 30)
                res = run_dnpl_alert_check(a, now=ts)
                if offset_s == last_ok_offset:
                    assert res["status"] == "ok"
            # B fails MGET + SET at 0s -> routed to /monitor-error/fail (NOT /poll/fail).
            b.fail_mget = True
            b.fail_set = True
            fail_b = run_dnpl_alert_check(b, now=T0)
            assert fail_b["state_persisted"] is False
            assert fail_b["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
            assert fail_b["fail_ping_delivered"] is True
            assert "/monitor-error/fail" in hits
            assert "/poll/fail" not in hits

            # A polls at +60s with pre-failure [-65, -5] -> /monitor-error NEVER receives OK.
            _seed_at(shared, T0, 200)
            run_dnpl_alert_check(a, now=T0 + timedelta(seconds=60))
            assert "/monitor-error" not in hits

        # 3. A -> B -> C with prior baseline_pending (0/0 minutes) AND prior active_outage (empty store).
        for prior_mode in ("baseline_pending", "active_outage"):
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            shared = {}
            a = _SharedFakeRedis(shared)
            b = _SharedFakeRedis(shared)
            c = _SharedFakeRedis(shared)
            for offset_s in (-145, -85, -25):
                ts = T0 + timedelta(seconds=offset_s)
                if prior_mode == "baseline_pending":
                    for src in ("kalshi", "polymarket"):
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                            _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=0, committed=0)
                        )
                run_dnpl_alert_check(a, now=ts)
            b.fail_mget = True
            b.fail_set = True
            fail_b = run_dnpl_alert_check(b, now=T0)
            assert fail_b["state_persisted"] is False
            assert fail_b["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
            assert "/monitor-error/fail" in hits

            _seed_at(shared, T0, 300)
            run_dnpl_alert_check(c, now=T0 + timedelta(seconds=60))
            assert "/monitor-error" not in hits

        # 4. Persisted failure control (fail_mget=True, fail_set=False): SET succeeds -> /poll/fail,
        #    and C at +60s stays in alert until genuine post-0s recovery clears /poll.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        shared = {}
        b = _SharedFakeRedis(shared)
        c = _SharedFakeRedis(shared)
        b.fail_mget = True
        b.fail_set = False
        fail_p = run_dnpl_alert_check(b, now=T0)
        assert fail_p["state_persisted"] is True
        assert fail_p["alert_channel"] == HEARTBEAT_ENV_VAR
        assert hits == ["/poll/fail"]

        _seed_at(shared, T0, 400)
        c_hold = run_dnpl_alert_check(c, now=T0 + timedelta(seconds=60))
        assert c_hold["status"] == "alert"
        assert c_hold["category"] == "stale_recovery_marker"
        assert hits == ["/poll/fail"]

        _seed_at(shared, T0 + timedelta(seconds=120), 450)
        c_rec = run_dnpl_alert_check(c, now=T0 + timedelta(seconds=120))
        assert c_rec["status"] == "ok"
        assert c_rec["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.mark.parametrize("copied_from", ["kalshi", "polymarket"])
def test_copied_receipt_with_wrong_source_identity_never_clears_outage(monkeypatch, copied_from):
    """Checker FAIL Case 2 (PR #16280 comment 7877970434): wrong receipt['source'] rejected."""
    other_source = "polymarket" if copied_from == "kalshi" else "kalshi"
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    try:
        r = _FakeRedis()
        assert run_dnpl_alert_check(r, now=T0)["status"] == "alert"
        assert run_dnpl_alert_check(r, now=T0 + timedelta(seconds=60))["deduplicated"] is True
        assert hits == ["/poll/fail"]

        t_90 = T0 + timedelta(seconds=90)
        copied = _rcpt(copied_from, T0 + timedelta(seconds=20), T0 + timedelta(seconds=80))
        for src in ("kalshi", "polymarket"):
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 100,
                "last_frame_published_at": (T0 + timedelta(seconds=80)).isoformat(),
                "dyno": "worker-ws.1",
            })
            r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(copied)

        res_bad = run_dnpl_alert_check(r, now=t_90)
        assert res_bad["status"] == "alert"
        assert res_bad["sources"][other_source]["ok"] is False
        assert res_bad["sources"][other_source]["category"] == "missing_receipt"
        assert hits == ["/poll/fail"]

        # Proper source identity on other_source recovers cleanly.
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other_source}"] = json.dumps(
            _rcpt(other_source, T0 + timedelta(seconds=20), T0 + timedelta(seconds=80))
        )
        res_ok = run_dnpl_alert_check(r, now=t_90)
        assert res_ok["status"] == "ok"
        assert res_ok["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.mark.parametrize("last_ok_offset_s", [-60, -31, -30, -25])
def test_delayed_preceding_poll_fresh_process_withholds_ok(monkeypatch, last_ok_offset_s):
    """Checker FAIL Case 1 (PR #16280 comment 7877970434): delayed poll + missed write + fresh process."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 25, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(r: _FakeRedis, ts: datetime, count: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5))
            )

    try:
        r = _FakeRedis()
        setup_offsets = (last_ok_offset_s - 120, last_ok_offset_s - 60, last_ok_offset_s)
        for idx, offset_s in enumerate(setup_offsets):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(r, ts, 100 + idx * 30)
            out = run_dnpl_alert_check(r, now=ts)
            if offset_s == last_ok_offset_s:
                assert out["status"] == "ok"
                assert out["ok_ping_sent"] is True
        saved_redis = dict(r.data)
        ok_count_before = hits.count("/poll")

        # 0s: fail both MGET and SET -> FAIL fires on dedicated fail-only channel.
        r.fail_mget = True
        r.fail_set = True
        out_fail = run_dnpl_alert_check(r, now=T0)
        assert out_fail["status"] == "alert"
        assert out_fail["state_persisted"] is False
        assert out_fail["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert out_fail["fail_ping_delivered"] is True

        # +60s: fresh process with surviving Redis data and no source updates since last OK.
        reset_dnpl_alert_monitor_fallback_state()
        r_fresh = _FakeRedis(saved_redis)
        out_fresh = run_dnpl_alert_check(r_fresh, now=T0 + timedelta(seconds=60))
        assert out_fresh["status"] == "baseline_pending"
        assert out_fresh["category"] == "stale_monitor_state"
        assert out_fresh["ok_ping_sent"] is False
        assert hits.count("/poll") == ok_count_before

        # Verify 11 successive quiet minutes after established health produce zero FAIL and 11 OK pings.
        if last_ok_offset_s == -60:
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            r_q = _FakeRedis()
            for idx, offset_s in enumerate((-120, -60, 0)):
                ts = T0 + timedelta(seconds=offset_s)
                _seed_at(r_q, ts, 100 + idx * 30)
                init_q = run_dnpl_alert_check(r_q, now=ts)
                if offset_s == 0:
                    assert init_q["status"] == "ok"
                    assert init_q["ok_ping_sent"] is True
            hits.clear()
            for src in ("kalshi", "polymarket"):
                r_q.data.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)
            for minute in range(1, 12):
                ts = T0 + timedelta(seconds=minute * 60)
                for src in ("kalshi", "polymarket"):
                    r_q.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=0, committed=0)
                    )
                res_q = run_dnpl_alert_check(r_q, now=ts)
                assert res_q["status"] == "ok"
                assert res_q["category"] == "quiet_period_ok"
                assert res_q["ok_ping_sent"] is True
            assert hits == ["/poll"] * 11
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_client_or_process_replacement_withholds_ok_even_after_pre_failure_advance(monkeypatch):
    """Coordinator CHANGES (PR #16280 comment 7878094578): class-level continuity loss."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 25, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(r: _FakeRedis, ts: datetime, count: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5))
            )

    try:
        # Case A: poll at -170s, -90s, -25s; both sources advance once more (-10s pub, [-65s,-5s] window);
        # fail MGET+SET at 0s -> FAIL; +60s new client with surviving state and those pre-fail receipts -> HOLD!
        r = _FakeRedis()
        for idx, offset_s in enumerate((-170, -90, -25)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(r, ts, 100 + idx * 30)
            out = run_dnpl_alert_check(r, now=ts)
            if offset_s == -25:
                assert out["status"] == "ok"
                assert out["ok_ping_sent"] is True
        saved_state = r.data[MONITOR_STATE_REDIS_KEY]

        # Advance both sources just before 0s failure (pub -10s, window [-65s, -5s]).
        _seed_at(r, T0, 200)
        saved_after_advance = dict(r.data)
        saved_after_advance[MONITOR_STATE_REDIS_KEY] = saved_state

        ok_before = hits.count("/poll")
        r.fail_mget = True
        r.fail_set = True
        fail_out = run_dnpl_alert_check(r, now=T0)
        assert fail_out["status"] == "alert"
        assert fail_out["state_persisted"] is False
        assert fail_out["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert fail_out["fail_ping_delivered"] is True

        # New client (same process, no fallback reset) at +60s with surviving record and pre-fail receipts.
        t_60 = T0 + timedelta(seconds=60)
        r_new = _FakeRedis(saved_after_advance)
        out_new = run_dnpl_alert_check(r_new, now=t_60)
        assert out_new["status"] == "baseline_pending"
        assert out_new["category"] == "stale_monitor_state"
        assert out_new["ok_ping_sent"] is False
        assert hits.count("/poll") == ok_before

        # Case B: last healthy tick at -10s with unchanged data, fail at 0s, new client/process at +60s -> HOLD!
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        r_b = _FakeRedis()
        for idx, offset_s in enumerate((-130, -70, -10)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(r_b, ts, 300 + idx * 30)
            out_b = run_dnpl_alert_check(r_b, now=ts)
            if offset_s == -10:
                assert out_b["status"] == "ok"
                assert out_b["ok_ping_sent"] is True
        saved_b = dict(r_b.data)
        ok_b = hits.count("/poll")

        r_b.fail_mget = True
        r_b.fail_set = True
        b_fail = run_dnpl_alert_check(r_b, now=T0)
        assert b_fail["state_persisted"] is False
        assert b_fail["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert b_fail["fail_ping_delivered"] is True

        reset_dnpl_alert_monitor_fallback_state()
        r_b_fresh = _FakeRedis(saved_b)
        out_b_fresh = run_dnpl_alert_check(r_b_fresh, now=t_60)
        assert out_b_fresh["status"] == "baseline_pending"
        assert out_b_fresh["category"] == "stale_monitor_state"
        assert out_b_fresh["ok_ping_sent"] is False
        assert hits.count("/poll") == ok_b

        # One-sided post-+60s update still withholds OK.
        t_140 = T0 + timedelta(seconds=140)
        r_b_fresh.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 500,
            "last_frame_published_at": (T0 + timedelta(seconds=130)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r_b_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", T0 + timedelta(seconds=70), T0 + timedelta(seconds=130))
        )
        assert run_dnpl_alert_check(r_b_fresh, now=t_140)["status"] == "baseline_pending"
        assert hits.count("/poll") == ok_b

        # Both sources updated with independent post-+60s windows -> recovers with OK.
        r_b_fresh.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
            "bound": True, "authority_state": "ready", "incarnation": 4,
            "frames_published_total": 600,
            "last_frame_published_at": (T0 + timedelta(seconds=130)).isoformat(),
            "dyno": "worker-ws.1",
        })
        r_b_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", T0 + timedelta(seconds=70), T0 + timedelta(seconds=130))
        )
        rec = run_dnpl_alert_check(r_b_fresh, now=t_140)
        assert rec["status"] == "ok"
        assert rec["ok_ping_sent"] is True
        assert hits.count("/poll") == ok_b + 1

        # Subsequent continuous quiet minutes send OK every minute with zero false pages.
        for offset_s in (200, 260):
            ts = T0 + timedelta(seconds=offset_s)
            for src in ("kalshi", "polymarket"):
                r_b_fresh.data.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)
                r_b_fresh.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=0, committed=0)
                )
            q = run_dnpl_alert_check(r_b_fresh, now=ts)
            assert q["status"] == "ok"
            assert q["category"] == "quiet_period_ok"
            assert q["ok_ping_sent"] is True
        assert hits.count("/poll") == ok_b + 3
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.mark.parametrize("worker_count", [1, 2, 3])
def test_alternating_workers_make_progress_and_catch_missed_failure_write(monkeypatch, worker_count):
    """Coordinator CHANGES (PR #16280 comment 7878163153): rotating realtime workers."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    class _SharedFakeRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, published: int = 25, committed: int = 20) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(shared: dict[str, str], ts: datetime, count: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            shared[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5))
            )

    try:
        # 1. 12 consecutive 60s ticks across worker_count rotating clients sharing one Redis dict:
        #    first 2 polls establish the baseline, then 10 OKs follow.
        shared: dict[str, str] = {}
        workers = [_SharedFakeRedis(shared) for _ in range(worker_count)]
        statuses: list[str] = []
        for tick in range(12):
            ts = T0 + timedelta(seconds=tick * 60)
            _seed_at(shared, ts, 100 + tick * 25)
            out = run_dnpl_alert_check(workers[tick % worker_count], now=ts)
            statuses.append(out["status"])
        assert statuses[:2] == ["baseline_pending", "baseline_pending"]
        assert statuses[2:] == ["ok"] * 10
        assert hits == ["/poll"] * 10

        if worker_count == 3:
            # 2. Continuous quiet period across 3 rotating workers -> 6/6 OK, zero FAIL.
            hits.clear()
            for src in ("kalshi", "polymarket"):
                shared.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)
            for tick in range(12, 18):
                ts = T0 + timedelta(seconds=tick * 60)
                for src in ("kalshi", "polymarket"):
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), published=0, committed=0)
                    )
                q = run_dnpl_alert_check(workers[tick % 3], now=ts)
                assert q["status"] == "ok"
                assert q["category"] == "quiet_period_ok"
                assert q["ok_ping_sent"] is True
            assert hits == ["/poll"] * 6

            # 3. Outage recovery across 3 rotating workers -> converges cleanly without starving.
            hits.clear()
            shared.clear()
            reset_dnpl_alert_monitor_fallback_state()
            workers = [_SharedFakeRedis(shared) for _ in range(3)]
            t_out = T0 + timedelta(seconds=2000)
            assert run_dnpl_alert_check(workers[0], now=t_out)["fail_ping_delivered"] is True
            assert run_dnpl_alert_check(workers[1], now=t_out + timedelta(seconds=60))["deduplicated"] is True
            _seed_at(shared, t_out + timedelta(seconds=120), 500)
            rec = run_dnpl_alert_check(workers[2], now=t_out + timedelta(seconds=120))
            assert rec["status"] == "ok"
            assert rec["ok_ping_sent"] is True
            assert hits == ["/poll/fail", "/poll"]

            # 4. Missed failure write across rotating workers (healthy at -25s, advance at -10s,
            #    worker 0 fails MGET+SET at 0s, worker 1 polls at +60s) -> holds OK, then converges.
            hits.clear()
            shared.clear()
            reset_dnpl_alert_monitor_fallback_state()
            workers = [_SharedFakeRedis(shared) for _ in range(3)]
            t_base = T0 + timedelta(seconds=4000)
            for idx, offset_s in enumerate((-145, -85, -25)):
                ts = t_base + timedelta(seconds=offset_s)
                _seed_at(shared, ts, 600 + idx * 30)
                res_s = run_dnpl_alert_check(workers[0], now=ts)
                if offset_s == -25:
                    assert res_s["status"] == "ok"
            _seed_at(shared, t_base, 700)
            saved_state_only = shared[MONITOR_STATE_REDIS_KEY]
            ok_before = hits.count("/poll")

            workers[0].fail_mget = True
            workers[0].fail_set = True
            fail_res = run_dnpl_alert_check(workers[0], now=t_base)
            assert fail_res["status"] == "alert"
            assert fail_res["state_persisted"] is False
            assert fail_res["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
            assert fail_res["fail_ping_delivered"] is True
            workers[0].fail_mget = False
            workers[0].fail_set = False
            shared[MONITOR_STATE_REDIS_KEY] = saved_state_only

            w1 = run_dnpl_alert_check(workers[1], now=t_base + timedelta(seconds=60))
            assert w1["status"] == "baseline_pending"
            assert w1["category"] == "stale_monitor_state"
            assert w1["ok_ping_sent"] is False
            assert hits.count("/poll") == ok_before

            # Workers 2 and 0 converge to genuine recovery on consecutive 60s ticks without moving baseline.
            _seed_at(shared, t_base + timedelta(seconds=120), 750)
            w2 = run_dnpl_alert_check(workers[2], now=t_base + timedelta(seconds=120))
            assert w2["status"] == "baseline_pending"
            _seed_at(shared, t_base + timedelta(seconds=180), 800)
            w3 = run_dnpl_alert_check(workers[0], now=t_base + timedelta(seconds=180))
            assert w3["status"] == "ok"
            assert w3["ok_ping_sent"] is True
            assert hits.count("/poll") == ok_before + 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.mark.parametrize("stopped_source", ["kalshi", "polymarket"])
def test_second_stop_during_outage_requires_clean_window_after_latest_stop(monkeypatch, stopped_source):
    """Checker FAIL Case 2 (PR #16280 comment 7877690735) via real HTTP sender callbacks."""
    other_source = "polymarket" if stopped_source == "kalshi" else "kalshi"
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    try:
        # 1. Poll empty storage at T0 and T0+60s -> single acknowledged FAIL.
        r = _FakeRedis()
        o0 = run_dnpl_alert_check(r, now=T0)
        assert o0["status"] == "alert"
        assert o0["fail_ping_delivered"] is True
        o1 = run_dnpl_alert_check(r, now=T0 + timedelta(seconds=60))
        assert o1["status"] == "alert"
        assert o1["deduplicated"] is True
        assert hits == ["/poll/fail"]

        # 2. At T0+120s: receipts T0+5..T0+65, live markers T0+70, failed reconnect stop T0+90 on stopped_source.
        t_120 = T0 + timedelta(seconds=120)
        for src in (stopped_source, other_source):
            r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, T0 + timedelta(seconds=5), T0 + timedelta(seconds=65))
            )
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 100, "last_frame_published_at": (T0 + timedelta(seconds=70)).isoformat(),
                "dyno": "worker-ws.1",
            })
        r.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{stopped_source}"] = json.dumps({
            "stop_reported": True, "source": stopped_source, "reason": "identity_changed",
            "dyno": "worker-ws.1", "reported_at": (T0 + timedelta(seconds=90)).isoformat(),
        })
        o2 = run_dnpl_alert_check(r, now=t_120)
        assert o2["status"] == "alert"
        assert o2["sources"][stopped_source]["ok"] is False
        assert hits == ["/poll/fail"]

        # 3. At T0+180s: control without advancing live markers stays in alert.
        t_180 = T0 + timedelta(seconds=180)
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other_source}"] = json.dumps(
            _rcpt(other_source, T0 + timedelta(seconds=115), T0 + timedelta(seconds=175))
        )
        o_ctrl = run_dnpl_alert_check(r, now=t_180)
        assert o_ctrl["status"] == "alert"
        assert o_ctrl["sources"][stopped_source]["ok"] is False
        assert hits == ["/poll/fail"]

        # 4. Still at T0+180s: advance BOTH live markers & counters to T0+170s,
        # keep stopped_source's receipt ending at T0+65s -> MUST STAY IN ALERT!
        for src in (stopped_source, other_source):
            r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True, "authority_state": "ready", "incarnation": 4,
                "frames_published_total": 200, "last_frame_published_at": (T0 + timedelta(seconds=170)).isoformat(),
                "dyno": "worker-ws.1",
            })
        o3 = run_dnpl_alert_check(r, now=t_180)
        assert o3["status"] == "alert"
        assert o3["sources"][stopped_source]["ok"] is False
        assert hits == ["/poll/fail"]

        # 5. Replace stopped_source receipt with clean T0+115..T0+175 window -> recovers and sends OK.
        r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{stopped_source}"] = json.dumps(
            _rcpt(stopped_source, T0 + timedelta(seconds=115), T0 + timedelta(seconds=175))
        )
        o4 = run_dnpl_alert_check(r, now=t_180)
        assert o4["status"] == "ok"
        assert o4["ok_ping_sent"] is True
        assert hits == ["/poll/fail", "/poll"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_overlapping_polls_never_clear_newer_outage_or_regress_state(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878366542): overlapping polls on main channel."""
    reset_dnpl_alert_monitor_fallback_state()

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(store: dict[str, str], ts: datetime, count: int, *, errors: int = 0) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=65), ts - timedelta(seconds=5), errors=errors if src == "kalshi" else 0)
            )

    class _SharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    # 1. Forced overlaps: 2 faults x 2 pause points x 6 runs = 24 cases.
    t_b = T0 + timedelta(seconds=1)
    for fault in ("preview_error", "b_read_fail"):
        for pause_point in ("after_second_mget", "inside_send_ok"):
            for _run in range(6):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                signals: list[str] = []
                sig_lock = threading.Lock()
                a_paused = threading.Event()
                release_a = threading.Event()
                a_result: dict = {}

                def _record(label: str) -> bool:
                    with sig_lock:
                        signals.append(label)
                    return True

                def _send_ok(env_name: str, _pause=pause_point, _paused=a_paused, _rel=release_a) -> bool:
                    if _pause == "inside_send_ok" and threading.current_thread().name == "thread-a":
                        _paused.set()
                        assert _rel.wait(timeout=5.0)
                    return _record(f"OK:{env_name}")

                def _send_fail(env_name: str) -> bool:
                    return _record(f"FAIL:{env_name}")

                def _pause_mget(_paused=a_paused, _rel=release_a) -> None:
                    _paused.set()
                    assert _rel.wait(timeout=5.0)

                base_client = _SharedRedis(shared)
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = T0 + timedelta(seconds=offset_s)
                    _seed_at(shared, ts, 100 + idx * 25)
                    res = run_dnpl_alert_check(base_client, now=ts, ping_ok=_send_ok, ping_fail=_send_fail)
                    if offset_s == -60:
                        assert res["status"] == "ok"

                # Seed clean snapshot at T0 before A reads.
                _seed_at(shared, T0, 200)
                a_client = _SharedRedis(
                    shared,
                    pause_on_second_mget=_pause_mget if pause_point == "after_second_mget" else None,
                )
                b_client = _SharedRedis(shared)

                def _run_a(_client=a_client, _res=a_result):
                    _res.update(run_dnpl_alert_check(_client, now=T0, ping_ok=_send_ok, ping_fail=_send_fail))

                t_a = threading.Thread(target=_run_a, name="thread-a")
                t_a.start()
                assert a_paused.wait(timeout=5.0)

                # Run B at T0+1s with the selected fault.
                if fault == "preview_error":
                    _seed_at(shared, t_b, 210, errors=1)
                else:
                    b_client.fail_mget = True
                    b_client.fail_set = False
                b_res = run_dnpl_alert_check(b_client, now=t_b, ping_ok=_send_ok, ping_fail=_send_fail)
                assert b_res["status"] == "alert"
                assert b_res["state_persisted"] is True
                stored_after_b = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                assert stored_after_b["active_outage"] is True
                assert stored_after_b["fail_acknowledged"] is True
                assert stored_after_b["state_updated_at"] == t_b.isoformat()

                # Release A with no new good data.
                signals_before_release = len(signals)
                release_a.set()
                t_a.join(timeout=5.0)
                assert not t_a.is_alive()

                # Stored state must NEVER be overwritten or moved back from T0+1 to T0.
                stored_final = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                assert stored_final["active_outage"] is True
                assert stored_final["fail_acknowledged"] is True
                assert stored_final["state_updated_at"] == t_b.isoformat()

                if pause_point == "after_second_mget":
                    assert a_result["status"] == "superseded"
                    assert a_result["superseded"] is True
                    assert a_result["ok_ping_sent"] is False
                    assert signals[signals_before_release:] == []
                else:
                    assert a_result["late_ok_reasserted_fail"] is True
                    assert signals[-1] == f"FAIL:{HEARTBEAT_ENV_VAR}"

    # 2. Serial controls (both faults) + genuine fresh recovery after T0+1 outage.
    for fault in ("preview_error", "b_read_fail"):
        reset_dnpl_alert_monitor_fallback_state()
        shared = {}
        signals = []
        a_client = _SharedRedis(shared)
        b_client = _SharedRedis(shared)
        for idx, offset_s in enumerate((-180, -120, -60)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(shared, ts, 100 + idx * 25)
            ctrl_res = run_dnpl_alert_check(
                a_client,
                now=ts,
                ping_ok=lambda e: (signals.append(f"OK:{e}") or True),
                ping_fail=lambda e: (signals.append(f"FAIL:{e}") or True),
            )
            if offset_s == -60:
                assert ctrl_res["status"] == "ok"
        if fault == "preview_error":
            _seed_at(shared, t_b, 210, errors=1)
        else:
            b_client.fail_mget = True
            b_client.fail_set = False
        b_res = run_dnpl_alert_check(
            b_client,
            now=t_b,
            ping_ok=lambda e: (signals.append(f"OK:{e}") or True),
            ping_fail=lambda e: (signals.append(f"FAIL:{e}") or True),
        )
        assert b_res["status"] == "alert"
        assert signals[-1] == f"FAIL:{HEARTBEAT_ENV_VAR}"

        # Fresh post-T+1 evidence inside the 90s continuity window cleanly recovers and sends OK.
        t_rec = T0 + timedelta(seconds=71)
        _seed_at(shared, t_rec, 300, errors=0)
        rec_res = run_dnpl_alert_check(
            a_client,
            now=t_rec,
            ping_ok=lambda e: (signals.append(f"OK:{e}") or True),
            ping_fail=lambda e: (signals.append(f"FAIL:{e}") or True),
        )
        assert rec_res["status"] == "ok"
        assert rec_res["ok_ping_sent"] is True
        assert signals[-1] == f"OK:{HEARTBEAT_ENV_VAR}"

    # 3. Atomic Lua EVAL path rejects older state_updated_at_ms and stale-token equal-time OK,
    #    while permitting sequential equal-time transition matching the observed token.
    reset_dnpl_alert_monitor_fallback_state()
    shared = {}
    eval_calls: list[tuple] = []

    class _EvalFakeRedis(_SharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch=0, new_acked=0, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            eval_calls.append((key, int(new_ms), int(new_active), str(expected_tok), int(new_epoch), int(new_acked)))
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    ev_client = _EvalFakeRedis(shared)
    t_b_ms = int(round(t_b.timestamp() * 1000.0))
    shared[MONITOR_STATE_REDIS_KEY] = json.dumps({
        "sources": {},
        "active_outage": True,
        "fail_acknowledged": True,
        "state_updated_at": t_b.isoformat(),
        "state_updated_at_ms": t_b_ms,
        "state_token": "tok-b",
        "fail_retry_epoch": 2,
        "monitor_instance_id": "worker-b",
    })
    # Newer timestamp with lower fail_retry_epoch must be rejected by Lua EVAL.
    st_lower_epoch, _ = _persist_monitor_state_monotonic(
        ev_client,
        {"active_outage": True, "fail_acknowledged": True, "fail_retry_epoch": 1},
        t_b + timedelta(seconds=1),
        expected_token="tok-b",
    )
    assert st_lower_epoch == "superseded"
    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_retry_epoch"] == 2

    # Older T0 healthy write must be rejected by Lua EVAL.
    st_old, _ = _persist_monitor_state_monotonic(
        ev_client,
        {"active_outage": False, "fail_retry_epoch": 2},
        T0,
        expected_token="tok-a",
    )
    assert st_old == "superseded"
    assert eval_calls[-1][0] == MONITOR_STATE_REDIS_KEY
    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["state_token"] == "tok-b"

    # Equal-timestamp healthy write with a stale token must be rejected by Lua EVAL.
    st_eq_stale, _ = _persist_monitor_state_monotonic(
        ev_client,
        {"active_outage": False, "fail_retry_epoch": 2},
        t_b,
        expected_token="tok-stale",
    )
    assert st_eq_stale == "superseded"
    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True

    # Equal-timestamp healthy write observing the current token and epoch succeeds (sequential recovery).
    st_eq_seq, new_tok = _persist_monitor_state_monotonic(
        ev_client,
        {"active_outage": False, "fail_retry_epoch": 2},
        t_b,
        expected_token="tok-b",
    )
    assert st_eq_seq == "written"
    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["state_token"] == new_tok


def test_uncertain_late_ok_or_failed_correction_clears_ack_for_retries():
    """Checker FAIL (PR #16280 comment 7878489262): lost compensating /fail or lost OK reply."""

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(store: dict[str, str], ts: datetime, count: int, *, kalshi_errors: int = 0) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(
                    src,
                    ts - timedelta(seconds=65),
                    ts - timedelta(seconds=5),
                    errors=kalshi_errors if src == "kalshi" else 0,
                )
            )

    class _SharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    t_b = T0 + timedelta(seconds=1)

    def _run_scenario(mode: str) -> None:
        reset_dnpl_alert_monitor_fallback_state()
        shared: dict[str, str] = {}
        receiver: list[str] = []
        sig_lock = threading.Lock()
        a_paused = threading.Event()
        release_a = threading.Event()
        a_result: dict = {}
        fail_drop_left = {"count": 1 if mode in ("v1_drop_comp_fail", "v2b_lost_ok_reply_and_drop_comp") else 0}

        def _ping_ok(env_name: str) -> bool:
            if threading.current_thread().name == "thread-a":
                a_paused.set()
                assert release_a.wait(timeout=5.0)
                if mode == "ctrl_ok_never_arrived":
                    return False
                with sig_lock:
                    receiver.append(f"OK:{env_name}")
                if mode in ("v2a_lost_ok_reply_comp_ok", "v2b_lost_ok_reply_and_drop_comp"):
                    return False
                return True
            with sig_lock:
                receiver.append(f"OK:{env_name}")
            return True

        def _ping_fail(env_name: str) -> bool:
            if threading.current_thread().name == "thread-a" and fail_drop_left["count"] > 0:
                fail_drop_left["count"] -= 1
                return False
            with sig_lock:
                receiver.append(f"FAIL:{env_name}")
            return True

        workers = [_SharedRedis(shared) for _ in range(3)]
        for idx, offset_s in enumerate((-180, -120, -60)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(shared, ts, 100 + idx * 25)
            res = run_dnpl_alert_check(workers[0], now=ts, ping_ok=_ping_ok, ping_fail=_ping_fail)
            if offset_s == -60:
                assert res["status"] == "ok"

        _seed_at(shared, T0, 200)
        t_a = threading.Thread(
            target=lambda: a_result.update(
                run_dnpl_alert_check(workers[0], now=T0, ping_ok=_ping_ok, ping_fail=_ping_fail)
            ),
            name="thread-a",
        )
        t_a.start()
        assert a_paused.wait(timeout=5.0)

        # B observes fresh Kalshi preview error at T0+1s, delivers FAIL, persists acknowledged outage.
        _seed_at(shared, t_b, 210, kalshi_errors=1)
        b_res = run_dnpl_alert_check(workers[1], now=t_b, ping_ok=_ping_ok, ping_fail=_ping_fail)
        assert b_res["status"] == "alert"
        assert b_res["fail_ping_delivered"] is True
        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

        release_a.set()
        t_a.join(timeout=5.0)
        assert not t_a.is_alive()

        stored_after_a = json.loads(shared[MONITOR_STATE_REDIS_KEY])
        assert stored_after_a["active_outage"] is True
        assert stored_after_a["state_updated_at"] == t_b.isoformat()

        if mode in ("v1_drop_comp_fail", "v2b_lost_ok_reply_and_drop_comp"):
            # Undelivered compensating FAIL must clear fail_acknowledged so next poll retries.
            assert stored_after_a["fail_acknowledged"] is False
            assert receiver[-1] == f"OK:{HEARTBEAT_ENV_VAR}"
        else:
            # Successful correction or OK that never arrived ends at FAIL.
            assert receiver[-1] == f"FAIL:{HEARTBEAT_ENV_VAR}"

        # Poll at +61, +121, +181 across 3 workers with 1 new Kalshi preview error per minute.
        retry_attempts = 0
        for idx, offset_s in enumerate((61, 121, 181)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(shared, ts, 240 + idx * 30, kalshi_errors=1)
            r_err = run_dnpl_alert_check(
                workers[(idx + 2) % 3],
                now=ts,
                ping_ok=_ping_ok,
                ping_fail=_ping_fail,
            )
            assert r_err["status"] == "alert"
            if r_err["fail_ping_attempted"]:
                retry_attempts += 1
            assert receiver[-1] == f"FAIL:{HEARTBEAT_ENV_VAR}"

        if mode in ("v1_drop_comp_fail", "v2b_lost_ok_reply_and_drop_comp"):
            assert retry_attempts == 1
        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

        # Three later clean advancing minutes allow genuine synthetic recovery.
        for idx, offset_s in enumerate((241, 301, 361)):
            ts = T0 + timedelta(seconds=offset_s)
            _seed_at(shared, ts, 350 + idx * 30, kalshi_errors=0)
            r_rec = run_dnpl_alert_check(
                workers[idx % 3],
                now=ts,
                ping_ok=_ping_ok,
                ping_fail=_ping_fail,
            )
        assert r_rec["status"] == "ok"
        assert receiver[-1] == f"OK:{HEARTBEAT_ENV_VAR}"

    for _run in range(6):
        _run_scenario("v1_drop_comp_fail")
        _run_scenario("v2a_lost_ok_reply_comp_ok")
        _run_scenario("v2b_lost_ok_reply_and_drop_comp")
    _run_scenario("ctrl_ok_never_arrived")


def test_ack_races_delayed_b_reply_and_delayed_c_read():
    """Checker FAIL (PR #16280 comment 7878576839): delayed B reply & delayed C state read."""

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(store: dict[str, str], ts: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(
                    src,
                    ts - timedelta(seconds=65),
                    ts - timedelta(seconds=5),
                    errors=1 if src == err_src else 0,
                )
            )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked=0, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    t_b = T0 + timedelta(seconds=1)
    t_c = T0 + timedelta(seconds=2)

    for backend in ("python", "lua"):
        redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
        for race in ("delay_b_reply", "delay_c_read"):
            for err_src in ("kalshi", "polymarket"):
                for ok_reply in (True, False):
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    receiver: list[str] = []
                    sig_lock = threading.Lock()
                    a_in_ok = threading.Event()
                    release_a = threading.Event()
                    b_in_fail = threading.Event()
                    release_b = threading.Event()
                    c_in_mget = threading.Event()
                    release_c = threading.Event()
                    a_res: dict = {}
                    b_res: dict = {}
                    c_res: dict = {}

                    def _ping_ok(env_name: str, _reply=ok_reply, _a_in=a_in_ok, _rel_a=release_a) -> bool:
                        if threading.current_thread().name == "thread-a":
                            _a_in.set()
                            assert _rel_a.wait(timeout=5.0)
                            with sig_lock:
                                receiver.append(f"OK:{env_name}")
                            return _reply
                        with sig_lock:
                            receiver.append(f"OK:{env_name}")
                        return True

                    def _ping_fail(env_name: str, _race=race, _b_in=b_in_fail, _rel_b=release_b) -> bool:
                        tname = threading.current_thread().name
                        if tname == "thread-a":
                            # Refuse A's compensating FAIL without recording delivery.
                            return False
                        with sig_lock:
                            receiver.append(f"FAIL:{env_name}")
                        if _race == "delay_b_reply" and tname == "thread-b":
                            _b_in.set()
                            assert _rel_b.wait(timeout=5.0)
                        return True

                    def _pause_c(_c_in=c_in_mget, _rel_c=release_c) -> None:
                        _c_in.set()
                        assert _rel_c.wait(timeout=5.0)

                    workers = [redis_cls(shared) for _ in range(3)]
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 100 + idx * 25)
                        warm = run_dnpl_alert_check(workers[0], now=ts, ping_ok=_ping_ok, ping_fail=_ping_fail)
                        if offset_s == -60:
                            assert warm["status"] == "ok"

                    # Start A at T0 and pause inside ping_ok.
                    _seed_at(shared, T0, 200)
                    t_a = threading.Thread(
                        target=lambda: a_res.update(
                            run_dnpl_alert_check(workers[0], now=T0, ping_ok=_ping_ok, ping_fail=_ping_fail)
                        ),
                        name="thread-a",
                    )
                    t_a.start()
                    assert a_in_ok.wait(timeout=5.0)

                    # B observes fresh error at T0+1s and delivers FAIL.
                    _seed_at(shared, t_b, 210, err_src=err_src)
                    if race == "delay_b_reply":
                        t_b_thr = threading.Thread(
                            target=lambda: b_res.update(
                                run_dnpl_alert_check(workers[1], now=t_b, ping_ok=_ping_ok, ping_fail=_ping_fail)
                            ),
                            name="thread-b",
                        )
                        t_b_thr.start()
                        assert b_in_fail.wait(timeout=5.0)
                        # A delivers old OK after B's FAIL and A's compensating FAIL is refused.
                        release_a.set()
                        t_a.join(timeout=5.0)
                        assert not t_a.is_alive()
                        # Now release B to attempt storing fail_acknowledged=True on the old token/epoch.
                        release_b.set()
                        t_b_thr.join(timeout=5.0)
                        assert not t_b_thr.is_alive()
                        assert b_res["superseded"] is True
                        assert b_res["confirmed_delivery"] is False
                    else:
                        b_res.update(
                            run_dnpl_alert_check(workers[1], now=t_b, ping_ok=_ping_ok, ping_fail=_ping_fail)
                        )
                        assert b_res["status"] == "alert"
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                        # C starts at T0+2s, reads acknowledged outage + bad minute, pauses on 2nd MGET.
                        _seed_at(shared, t_c, 220, err_src=err_src)
                        c_client = redis_cls(shared, pause_on_second_mget=_pause_c)
                        t_c_thr = threading.Thread(
                            target=lambda: c_res.update(
                                run_dnpl_alert_check(c_client, now=t_c, ping_ok=_ping_ok, ping_fail=_ping_fail)
                            ),
                            name="thread-c",
                        )
                        t_c_thr.start()
                        assert c_in_mget.wait(timeout=5.0)
                        # A delivers old OK and fails compensating FAIL -> clears ack + bumps epoch.
                        release_a.set()
                        t_a.join(timeout=5.0)
                        assert not t_a.is_alive()
                        # Resume C at T0+2s -> must be rejected by monotonic fail_retry_epoch.
                        release_c.set()
                        t_c_thr.join(timeout=5.0)
                        assert not t_c_thr.is_alive()
                        assert c_res["superseded"] is True
                        assert c_res["deduplicated"] is False
                        assert c_res["confirmed_delivery"] is False

                    mid_state = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert mid_state["active_outage"] is True
                    assert mid_state["fail_acknowledged"] is False
                    assert mid_state["fail_retry_epoch"] >= 1
                    assert receiver[-1] == f"OK:{HEARTBEAT_ENV_VAR}"

                    # Fresh errors at +61, +121, +181 across 3 workers -> +61 retries & delivers FAIL.
                    retries = 0
                    for idx, offset_s in enumerate((61, 121, 181)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 250 + idx * 30, err_src=err_src)
                        r_err = run_dnpl_alert_check(
                            workers[(idx + 2) % 3],
                            now=ts,
                            ping_ok=_ping_ok,
                            ping_fail=_ping_fail,
                        )
                        assert r_err["status"] == "alert"
                        if r_err["fail_ping_attempted"]:
                            retries += 1
                        assert receiver[-1] == f"FAIL:{HEARTBEAT_ENV_VAR}"
                    assert retries == 1
                    final_err_state = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert final_err_state["fail_acknowledged"] is True
                    assert final_err_state["fail_retry_epoch"] >= 1

                    # Three later clean advancing minutes restore OK.
                    for idx, offset_s in enumerate((241, 301, 361)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 360 + idx * 30)
                        r_rec = run_dnpl_alert_check(
                            workers[idx % 3],
                            now=ts,
                            ping_ok=_ping_ok,
                            ping_fail=_ping_fail,
                        )
                    assert r_rec["status"] == "ok"
                    assert receiver[-1] == f"OK:{HEARTBEAT_ENV_VAR}"


def test_second_outage_after_other_worker_recovery_never_reuses_stale_local_ack(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878647935): stale local ack after other worker's recovery."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_at(store: dict[str, str], ts: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(
                    src,
                    ts - timedelta(seconds=65),
                    ts - timedelta(seconds=5),
                    errors=1 if src == err_src else 0,
                )
            )

    class _LuaSharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data
            self.fail_mget_calls: set[int] = set()
            self._mget_count = 0

        def mget(self, keys):
            self._mget_count += 1
            if self._mget_count in self.fail_mget_calls:
                raise RuntimeError("transient mget failure")
            return super().mget(keys)

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked=0, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        # 1. Both sources x 3 read faults x 3 repeats + 3 controls.
        for err_src in ("kalshi", "polymarket"):
            for read_fault in (
                "second_mget_raises",
                "stop_visible_then_second_mget_raises",
                "both_reads_unavailable",
                "ctrl_intact_read",
                "ctrl_a_records_recovery",
                "ctrl_fresh_worker",
            ):
                repeats = 3 if not read_fault.startswith("ctrl_") else 1
                for _rep in range(repeats):
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    a = _LuaSharedRedis(shared)
                    b = _LuaSharedRedis(shared)
                    c = _LuaSharedRedis(shared)

                    # Warm up A at -180, -120, -60.
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 100 + idx * 25)
                        res = run_dnpl_alert_check(a, now=ts)
                        if offset_s == -60:
                            assert res["status"] == "ok"

                    # First outage at T0 on A -> sends /poll/fail and gets ack.
                    _seed_at(shared, T0, 200, err_src=err_src)
                    o1 = run_dnpl_alert_check(a, now=T0)
                    assert o1["status"] == "alert"
                    assert o1["fail_ping_delivered"] is True
                    assert hits[-1] == "/poll/fail"

                    # Recovery at +60, +120, +180 on B (or A for control).
                    rec_worker = a if read_fault == "ctrl_a_records_recovery" else b
                    for idx, offset_s in enumerate((60, 120, 180)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 250 + idx * 30)
                        rec = run_dnpl_alert_check(rec_worker, now=ts)
                    assert rec["status"] == "ok"
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False
                    assert hits[-1] == "/poll"

                    # Second outage at +240.
                    t_240 = T0 + timedelta(seconds=240)
                    _seed_at(shared, t_240, 400, err_src=err_src)
                    hits_before_240 = len(hits)
                    target = c if read_fault == "ctrl_fresh_worker" else a
                    target._mget_count = 0
                    if read_fault in ("second_mget_raises", "stop_visible_then_second_mget_raises", "ctrl_a_records_recovery", "ctrl_fresh_worker"):
                        if read_fault == "stop_visible_then_second_mget_raises":
                            shared[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{err_src}"] = json.dumps({
                                "stop_reported": True,
                                "source": err_src,
                                "reason": "identity_changed",
                                "dyno": "worker-ws.1",
                                "reported_at": (t_240 - timedelta(seconds=10)).isoformat(),
                            })
                        target.fail_mget_calls = {2}
                    elif read_fault == "both_reads_unavailable":
                        target.fail_mget_calls = {1, 2}

                    o2 = run_dnpl_alert_check(target, now=t_240)
                    assert o2["status"] == "alert"
                    assert o2["deduplicated"] is False
                    assert o2["fail_ping_attempted"] is True
                    assert o2["fail_ping_delivered"] is True
                    assert hits[hits_before_240:] == ["/poll/fail"]

                    # Subsequent error polls at +300, +360, +420 across B, C, A keep receiver at FAIL.
                    target.fail_mget_calls = set()
                    shared.pop(f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{err_src}", None)
                    for idx, offset_s in enumerate((300, 360, 420)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_at(shared, ts, 450 + idx * 30, err_src=err_src)
                        r_next = run_dnpl_alert_check((b, c, a)[idx], now=ts)
                        assert r_next["status"] == "alert"
                        assert hits[-1] == "/poll/fail"

        # 2. Refused send after transient read failure retries on next poll, then deduplicates.
        for err_src in ("kalshi", "polymarket"):
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            shared = {}
            a = _LuaSharedRedis(shared)
            b = _LuaSharedRedis(shared)
            c = _LuaSharedRedis(shared)
            for idx, offset_s in enumerate((-180, -120, -60)):
                ts = T0 + timedelta(seconds=offset_s)
                _seed_at(shared, ts, 100 + idx * 25)
                run_dnpl_alert_check(a, now=ts)
            _seed_at(shared, T0, 200, err_src=err_src)
            assert run_dnpl_alert_check(a, now=T0)["fail_ping_delivered"] is True
            for idx, offset_s in enumerate((60, 120, 180)):
                ts = T0 + timedelta(seconds=offset_s)
                _seed_at(shared, ts, 250 + idx * 30)
                run_dnpl_alert_check(b, now=ts)
            t_240 = T0 + timedelta(seconds=240)
            _seed_at(shared, t_240, 400, err_src=err_src)
            a._mget_count = 0
            a.fail_mget_calls = {2}
            refused = run_dnpl_alert_check(a, now=t_240, ping_fail=lambda _e: False)
            assert refused["status"] == "alert"
            assert refused["deduplicated"] is False
            assert refused["fail_ping_attempted"] is True
            assert refused["fail_ping_delivered"] is False
            assert refused["confirmed_delivery"] is False
            a.fail_mget_calls = set()
            t_300 = T0 + timedelta(seconds=300)
            _seed_at(shared, t_300, 450, err_src=err_src)
            hits_before = len(hits)
            retried = run_dnpl_alert_check(b, now=t_300)
            assert retried["fail_ping_attempted"] is True
            assert retried["fail_ping_delivered"] is True
            assert hits[hits_before:] == ["/poll/fail"]
            for idx, offset_s in enumerate((360, 420)):
                ts = T0 + timedelta(seconds=offset_s)
                _seed_at(shared, ts, 500 + idx * 30, err_src=err_src)
                dedup = run_dnpl_alert_check((c, a)[idx], now=ts)
                assert dedup["status"] == "alert"
                assert dedup["deduplicated"] is True
                assert dedup["fail_ping_attempted"] is False
                assert dedup["confirmed_delivery"] is True

        # 3. Unread Redis (fail_mget=True, fail_set=False) hitting higher fail_retry_epoch
        #    fails closed to /monitor-error/fail instead of silently dropping the alert.
        hits.clear()
        reset_dnpl_alert_monitor_fallback_state()
        shared = {
            MONITOR_STATE_REDIS_KEY: json.dumps({
                "sources": {},
                "active_outage": False,
                "fail_acknowledged": False,
                "fail_retry_epoch": 2,
                "state_updated_at": T0.isoformat(),
                "state_updated_at_ms": int(round(T0.timestamp() * 1000)),
                "state_token": "tok-high",
                "monitor_instance_id": "worker-b",
            })
        }
        a_err = _LuaSharedRedis(shared)
        a_err.fail_mget_calls = {1, 2}
        res_err = run_dnpl_alert_check(a_err, now=T0 + timedelta(seconds=60))
        assert res_err["status"] == "alert"
        assert res_err["state_persisted"] is False
        assert res_err["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
        assert hits == ["/monitor-error/fail"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_same_millisecond_new_error_beats_healthy_write(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878722944): same-ms new error vs healthy write."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed_clean(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=120), ts - timedelta(seconds=60), errors=0)
            )

    class _LuaSharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        # 1. Both sources x (0.0ms, +0.3ms) x 6 repeats = 24 cases + reversed & +1ms controls.
        for err_src in ("kalshi", "polymarket"):
            for offset_us, reverse_order, repeats in (
                (0, False, 6),
                (300, False, 6),
                (0, True, 1),
                (1000, False, 1),
            ):
                for _rep in range(repeats):
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    a_paused = threading.Event()
                    release_a = threading.Event()
                    b_paused = threading.Event()
                    release_b = threading.Event()
                    a_res: dict = {}
                    b_res: dict = {}

                    warm = _LuaSharedRedis(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed_clean(shared, ts, 100 + idx * 25)
                        w_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -60:
                            assert w_res["status"] == "ok"

                    # A pauses after 2nd MGET capturing clean state at T0.
                    _seed_clean(shared, T0, 200)
                    a_cli = _LuaSharedRedis(
                        shared,
                        pause_on_second_mget=lambda _p=a_paused, _r=release_a: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=T0)))
                    t_a.start()
                    assert a_paused.wait(timeout=5.0)

                    # Advance err_src receipt from [-120,-60] to [-60,0] with 1 preview error.
                    t_b = T0 + timedelta(microseconds=offset_us)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{err_src}"] = json.dumps(
                        _rcpt(err_src, T0 - timedelta(seconds=60), T0, errors=1)
                    )
                    b_cli = _LuaSharedRedis(
                        shared,
                        pause_on_second_mget=lambda _p=b_paused, _r=release_b: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_b_thr = threading.Thread(target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_b)))
                    t_b_thr.start()
                    assert b_paused.wait(timeout=5.0)

                    if reverse_order:
                        release_b.set()
                        t_b_thr.join(timeout=5.0)
                        release_a.set()
                        t_a.join(timeout=5.0)
                        assert a_res["status"] == "superseded"
                        assert a_res["ok_ping_sent"] is False
                    else:
                        release_a.set()
                        t_a.join(timeout=5.0)
                        release_b.set()
                        t_b_thr.join(timeout=5.0)

                    assert not t_a.is_alive() and not t_b_thr.is_alive()
                    assert b_res["status"] == "alert"
                    assert b_res["superseded"] is False
                    assert b_res["state_persisted"] is True
                    assert b_res["fail_ping_attempted"] is True
                    assert b_res["fail_ping_delivered"] is True
                    stored = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert stored["active_outage"] is True
                    assert stored["fail_acknowledged"] is True
                    assert hits[-1] == "/poll/fail"

        # 2. Same-ms guards still reject stale ack (new_acked=1), active-over-active, and lower epoch.
        shared = {
            MONITOR_STATE_REDIS_KEY: json.dumps({
                "sources": {},
                "active_outage": False,
                "fail_acknowledged": False,
                "fail_retry_epoch": 2,
                "state_updated_at": T0.isoformat(),
                "state_updated_at_ms": int(round(T0.timestamp() * 1000)),
                "state_token": "tok-a",
                "monitor_instance_id": "worker-a",
            })
        }
        ev = _LuaSharedRedis(shared)
        st_ack, _ = _persist_monitor_state_monotonic(
            ev,
            {"active_outage": True, "fail_acknowledged": True, "fail_retry_epoch": 2},
            T0,
            expected_token="tok-stale",
        )
        assert st_ack == "needs_fresh_fail"

        st_epoch, _ = _persist_monitor_state_monotonic(
            ev,
            {"active_outage": True, "fail_acknowledged": False, "fail_retry_epoch": 1},
            T0,
            expected_token="tok-stale",
        )
        assert st_epoch == "superseded"

        shared[MONITOR_STATE_REDIS_KEY] = json.dumps({
            "sources": {},
            "active_outage": True,
            "fail_acknowledged": False,
            "fail_retry_epoch": 2,
            "state_updated_at": T0.isoformat(),
            "state_updated_at_ms": int(round(T0.timestamp() * 1000)),
            "state_token": "tok-outage",
            "monitor_instance_id": "worker-a",
        })
        st_act, _ = _persist_monitor_state_monotonic(
            ev,
            {"active_outage": True, "fail_acknowledged": False, "fail_retry_epoch": 2},
            T0,
            expected_token="tok-stale",
        )
        assert st_act == "superseded"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_recovery_overlapping_new_problem_never_reuses_pre_ok_ack(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878797988): recovery overlapping new fault with shared pre-OK ack."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(store: dict[str, str], marker_ts: datetime, w_end: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (marker_ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(
                    src,
                    w_end - timedelta(seconds=60),
                    w_end,
                    errors=1 if src == err_src else 0,
                )
            )

    class _LuaSharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        for err_src in ("kalshi", "polymarket"):
            for offset_us in (0, 300, 1000, 1_000_000):
                for mode in ("overlap_persistent", "overlap_one_min", "ctrl_b_after_a", "ctrl_b_before_a"):
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = _LuaSharedRedis(shared)

                    # Warm up, then open acknowledged outage at -121, then clean window at -61 (still open).
                    for idx, offset_s in enumerate((-301, -241, -181)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed(shared, ts, ts - timedelta(seconds=60), 100 + idx * 25)
                        warm_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -181:
                            assert warm_res["status"] == "ok"

                    hits.clear()
                    t_m121 = T0 - timedelta(seconds=121)
                    _seed(shared, t_m121, T0 - timedelta(seconds=180), 200, err_src=err_src)
                    o_init = run_dnpl_alert_check(warm, now=t_m121)
                    assert o_init["status"] == "alert"
                    assert o_init["fail_ping_delivered"] is True
                    assert hits == ["/poll/fail"]

                    t_m61 = T0 - timedelta(seconds=61)
                    _seed(shared, t_m61, T0 - timedelta(seconds=120), 230)
                    o_mid = run_dnpl_alert_check(warm, now=t_m61)
                    assert o_mid["status"] == "alert"
                    assert o_mid["deduplicated"] is True

                    t_b = T0 + timedelta(microseconds=offset_us)
                    if mode == "ctrl_b_after_a":
                        _seed(shared, T0, T0 - timedelta(seconds=60), 260)
                        a_res = run_dnpl_alert_check(_LuaSharedRedis(shared), now=T0)
                        assert a_res["status"] == "ok"
                        _seed(shared, t_b, T0, 290, err_src=err_src)
                        b_res = run_dnpl_alert_check(_LuaSharedRedis(shared), now=t_b)
                        assert b_res["deduplicated"] is False
                        assert b_res["fail_ping_delivered"] is True
                        assert hits == ["/poll/fail", "/poll", "/poll/fail"]
                        continue

                    a_paused = threading.Event()
                    release_a = threading.Event()
                    b_paused = threading.Event()
                    release_b = threading.Event()
                    a_res = {}
                    b_res = {}

                    _seed(shared, T0, T0 - timedelta(seconds=60), 260)
                    a_cli = _LuaSharedRedis(
                        shared,
                        pause_on_second_mget=lambda _p=a_paused, _r=release_a: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=T0)))
                    t_a.start()
                    assert a_paused.wait(timeout=5.0)

                    # Roll err_src to [-60, 0] with 1 preview error and pause B with same prior state token.
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{err_src}"] = json.dumps(
                        _rcpt(err_src, T0 - timedelta(seconds=60), T0, errors=1)
                    )
                    b_cli = _LuaSharedRedis(
                        shared,
                        pause_on_second_mget=lambda _p=b_paused, _r=release_b: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_b_thr = threading.Thread(target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_b)))
                    t_b_thr.start()
                    assert b_paused.wait(timeout=5.0)

                    if mode == "ctrl_b_before_a":
                        release_b.set()
                        t_b_thr.join(timeout=5.0)
                        release_a.set()
                        t_a.join(timeout=5.0)
                        assert a_res["status"] == "superseded"
                        assert a_res["ok_ping_sent"] is False
                        assert hits == ["/poll/fail"]
                        continue

                    # Finish A (OK + recheck) first, then release B.
                    release_a.set()
                    t_a.join(timeout=5.0)
                    assert a_res["status"] == "ok"
                    assert hits == ["/poll/fail", "/poll"]

                    release_b.set()
                    t_b_thr.join(timeout=5.0)
                    assert not t_a.is_alive() and not t_b_thr.is_alive()

                    # B must drop the pre-OK ack, persist a fresh outage, and send FAIL after OK.
                    assert b_res["status"] == "alert"
                    assert b_res["deduplicated"] is False
                    assert b_res["superseded"] is False
                    assert b_res["fail_ping_attempted"] is True
                    assert b_res["fail_ping_delivered"] is True
                    assert hits == ["/poll/fail", "/poll", "/poll/fail"]
                    stored_b = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert stored_b["active_outage"] is True
                    assert stored_b["fail_acknowledged"] is True

                    if mode == "overlap_persistent":
                        # Next 5 failing minutes on fresh clients deduplicate cleanly after B's fresh ack.
                        for step in range(1, 6):
                            ts = T0 + timedelta(seconds=step * 60)
                            _seed(shared, ts, ts, 300 + step * 20, err_src=err_src)
                            f_res = run_dnpl_alert_check(_LuaSharedRedis(shared), now=ts)
                            assert f_res["status"] == "alert"
                            assert f_res["deduplicated"] is True
                            assert f_res["fail_ping_attempted"] is False
                            assert hits[-1] == "/poll/fail"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_three_poll_overlap_after_503_never_accepts_stale_ack(monkeypatch):
    """Checker FAIL (PR #16280 comment 7878941589): 3-poll overlap after B's 503."""
    hits: list[str] = []
    next_fail_status = {"code": 200}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            code = next_fail_status["code"] if self.path.endswith("/fail") else 200
            if self.path.endswith("/fail"):
                next_fail_status["code"] = 200
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(store: dict[str, str], marker_ts: datetime, w_end: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (marker_ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_end - timedelta(seconds=60), w_end, errors=1 if src == err_src else 0)
            )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for err_src in ("kalshi", "polymarket"):
                for c_delta_ms, mode in (
                    (1, "overlap_prior_ack"),
                    (1000, "overlap_prior_ack"),
                    (0, "overlap_equal_bc"),
                    (1, "ctrl_seq_reads"),
                    (1, "ctrl_no_prior_ack"),
                ):
                    hits.clear()
                    next_fail_status["code"] = 200
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)

                    # Warm up.
                    for idx, offset_s in enumerate((-301, -241, -181)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed(shared, ts, ts - timedelta(seconds=60), 100 + idx * 25)
                        w_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -181:
                            assert w_res["status"] == "ok"

                    if mode != "ctrl_no_prior_ack":
                        t_m121 = T0 - timedelta(seconds=121)
                        _seed(shared, t_m121, T0 - timedelta(seconds=180), 200, err_src=err_src)
                        assert run_dnpl_alert_check(warm, now=t_m121)["fail_ping_delivered"] is True
                        t_m61 = T0 - timedelta(seconds=61)
                        _seed(shared, t_m61, T0 - timedelta(seconds=120), 230)
                        assert run_dnpl_alert_check(warm, now=t_m61)["deduplicated"] is True
                    else:
                        t_m121 = T0 - timedelta(seconds=121)
                        _seed(shared, t_m121, T0 - timedelta(seconds=180), 200)
                        assert run_dnpl_alert_check(warm, now=t_m121)["status"] == "ok"
                        t_m61 = T0 - timedelta(seconds=61)
                        _seed(shared, t_m61, T0 - timedelta(seconds=120), 230)
                        assert run_dnpl_alert_check(warm, now=t_m61)["status"] == "ok"

                    hits.clear()
                    t_b = T0 + timedelta(milliseconds=1)
                    t_c = t_b + timedelta(milliseconds=c_delta_ms)

                    if mode == "ctrl_seq_reads":
                        _seed(shared, T0, T0 - timedelta(seconds=60), 260)
                        assert run_dnpl_alert_check(redis_cls(shared), now=T0)["status"] == "ok"
                        _seed(shared, t_b, T0, 290, err_src=err_src)
                        next_fail_status["code"] = 503
                        b_res = run_dnpl_alert_check(redis_cls(shared), now=t_b)
                        assert b_res["fail_ping_delivered"] is False
                        c_res = run_dnpl_alert_check(redis_cls(shared), now=t_c)
                        assert c_res["fail_ping_delivered"] is True
                        assert hits == ["/poll:200", "/poll/fail:503", "/poll/fail:200"]
                        continue

                    a_paused = threading.Event()
                    release_a = threading.Event()
                    b_paused = threading.Event()
                    release_b = threading.Event()
                    c_paused = threading.Event()
                    release_c = threading.Event()
                    a_res: dict = {}
                    b_res: dict = {}
                    c_res: dict = {}

                    _seed(shared, T0, T0 - timedelta(seconds=60), 260)
                    a_cli = redis_cls(
                        shared,
                        pause_on_second_mget=lambda _p=a_paused, _r=release_a: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=T0)))
                    t_a.start()
                    assert a_paused.wait(timeout=5.0)

                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{err_src}"] = json.dumps(
                        _rcpt(err_src, T0 - timedelta(seconds=60), T0, errors=1)
                    )
                    b_cli = redis_cls(
                        shared,
                        pause_on_second_mget=lambda _p=b_paused, _r=release_b: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_b_thr = threading.Thread(target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_b)))
                    t_b_thr.start()
                    assert b_paused.wait(timeout=5.0)

                    c_cli = redis_cls(
                        shared,
                        pause_on_second_mget=lambda _p=c_paused, _r=release_c: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_c_thr = threading.Thread(target=lambda: c_res.update(run_dnpl_alert_check(c_cli, now=t_c)))
                    t_c_thr.start()
                    assert c_paused.wait(timeout=5.0)

                    # Finish A (OK + recheck), then B (503 on FAIL), then C (200).
                    release_a.set()
                    t_a.join(timeout=5.0)
                    assert a_res["status"] == "ok"

                    next_fail_status["code"] = 503
                    release_b.set()
                    t_b_thr.join(timeout=5.0)
                    assert b_res["status"] == "alert"
                    assert b_res["fail_ping_delivered"] is False
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                    release_c.set()
                    t_c_thr.join(timeout=5.0)
                    assert not t_a.is_alive() and not t_b_thr.is_alive() and not t_c_thr.is_alive()

                    # C must NEVER accept the stale pre-OK ack over B's unacked outage.
                    assert c_res["deduplicated"] is False
                    if c_delta_ms == 0:
                        # Equal B/C timestamp: C is superseded (leaving unacked False); next poll retries!
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False
                        ts1 = T0 + timedelta(seconds=60)
                        _seed(shared, ts1, ts1, 320, err_src=err_src)
                        r1 = run_dnpl_alert_check(redis_cls(shared), now=ts1)
                        assert r1["fail_ping_attempted"] is True
                        assert r1["fail_ping_delivered"] is True
                        assert hits[-1] == "/poll/fail:200"
                        continue

                    assert c_res["fail_ping_attempted"] is True
                    assert c_res["fail_ping_delivered"] is True
                    assert hits == ["/poll:200", "/poll/fail:503", "/poll/fail:200"]
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                    # Five subsequent failing minutes deduplicate cleanly after the fresh 200 ack.
                    for step in range(1, 6):
                        ts = T0 + timedelta(seconds=step * 60)
                        _seed(shared, ts, ts, 320 + step * 20, err_src=err_src)
                        f_res = run_dnpl_alert_check(redis_cls(shared), now=ts)
                        assert f_res["status"] == "alert"
                        assert f_res["deduplicated"] is True
                        assert f_res["fail_ping_attempted"] is False
                        assert hits[-1] == "/poll/fail:200"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_overlapping_polls_deduplicate_same_fault_after_200_ack(monkeypatch):
    """Checker FAIL (PR #16280 comment 7879028010): dedup same fault after 200 ack."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(store: dict[str, str], marker_ts: datetime, w_end: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (marker_ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_end - timedelta(seconds=60), w_end, errors=1 if src == err_src else 0)
            )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for err_src in ("kalshi", "polymarket"):
                for delta_ms in (1, 1000):
                    # Case 1: 3-poll overlap with B returning 200 -> OK then FAIL ONCE.
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-301, -241, -181)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed(shared, ts, ts - timedelta(seconds=60), 100 + idx * 25)
                        warm_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -181:
                            assert warm_res["status"] == "ok"
                    t_m121 = T0 - timedelta(seconds=121)
                    _seed(shared, t_m121, T0 - timedelta(seconds=180), 200, err_src=err_src)
                    assert run_dnpl_alert_check(warm, now=t_m121)["fail_ping_delivered"] is True
                    t_m61 = T0 - timedelta(seconds=61)
                    _seed(shared, t_m61, T0 - timedelta(seconds=120), 230)
                    assert run_dnpl_alert_check(warm, now=t_m61)["deduplicated"] is True

                    hits.clear()
                    t_b = T0 + timedelta(milliseconds=1)
                    t_c = t_b + timedelta(milliseconds=delta_ms)
                    a_paused, rel_a = threading.Event(), threading.Event()
                    b_paused, rel_b = threading.Event(), threading.Event()
                    c_paused, rel_c = threading.Event(), threading.Event()
                    a_res: dict = {}
                    b_res: dict = {}
                    c_res: dict = {}

                    _seed(shared, T0, T0 - timedelta(seconds=60), 260)
                    a_cli = redis_cls(shared, pause_on_second_mget=lambda _p=a_paused, _r=rel_a: (_p.set(), _r.wait(timeout=5.0)))
                    t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=T0)))
                    t_a.start()
                    assert a_paused.wait(timeout=5.0)

                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{err_src}"] = json.dumps(
                        _rcpt(err_src, T0 - timedelta(seconds=60), T0, errors=1)
                    )
                    b_cli = redis_cls(shared, pause_on_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)))
                    t_b_thr = threading.Thread(target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_b)))
                    t_b_thr.start()
                    assert b_paused.wait(timeout=5.0)

                    c_cli = redis_cls(shared, pause_on_second_mget=lambda _p=c_paused, _r=rel_c: (_p.set(), _r.wait(timeout=5.0)))
                    t_c_thr = threading.Thread(target=lambda: c_res.update(run_dnpl_alert_check(c_cli, now=t_c)))
                    t_c_thr.start()
                    assert c_paused.wait(timeout=5.0)

                    rel_a.set()
                    t_a.join(timeout=5.0)
                    rel_b.set()
                    t_b_thr.join(timeout=5.0)
                    rel_c.set()
                    t_c_thr.join(timeout=5.0)

                    assert a_res["status"] == "ok"
                    assert b_res["fail_ping_delivered"] is True
                    assert c_res["deduplicated"] is True
                    assert c_res["confirmed_delivery"] is True
                    assert c_res["fail_ping_attempted"] is False
                    assert hits == ["/poll:200", "/poll/fail:200"]

                    for step in range(1, 6):
                        ts = T0 + timedelta(seconds=step * 60)
                        _seed(shared, ts, ts, 320 + step * 20, err_src=err_src)
                        f_res = run_dnpl_alert_check(redis_cls(shared), now=ts)
                        assert f_res["deduplicated"] is True
                        assert f_res["fail_ping_attempted"] is False

                    # Case 2: 2-poll overlap starting healthy (no recovery) -> FAIL ONCE.
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed(shared, ts, ts - timedelta(seconds=60), 100 + idx * 25)
                        w_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -60:
                            assert w_res["status"] == "ok"
                    hits.clear()
                    _seed(shared, T0, T0, 200, err_src=err_src)
                    p1_paused, rel_p1 = threading.Event(), threading.Event()
                    p2_paused, rel_p2 = threading.Event(), threading.Event()
                    p1_res: dict = {}
                    p2_res: dict = {}

                    p1_cli = redis_cls(shared, pause_on_second_mget=lambda _p=p1_paused, _r=rel_p1: (_p.set(), _r.wait(timeout=5.0)))
                    p2_cli = redis_cls(shared, pause_on_second_mget=lambda _p=p2_paused, _r=rel_p2: (_p.set(), _r.wait(timeout=5.0)))
                    t_p1 = threading.Thread(target=lambda: p1_res.update(run_dnpl_alert_check(p1_cli, now=T0)))
                    t_p2 = threading.Thread(target=lambda: p2_res.update(run_dnpl_alert_check(p2_cli, now=T0 + timedelta(milliseconds=delta_ms))))
                    t_p1.start()
                    t_p2.start()
                    assert p1_paused.wait(timeout=5.0)
                    assert p2_paused.wait(timeout=5.0)

                    rel_p1.set()
                    t_p1.join(timeout=5.0)
                    rel_p2.set()
                    t_p2.join(timeout=5.0)

                    assert p1_res["fail_ping_delivered"] is True
                    assert p2_res["deduplicated"] is True
                    assert p2_res["confirmed_delivery"] is True
                    assert p2_res["fail_ping_attempted"] is False
                    assert hits == ["/poll/fail:200"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_second_poll_reading_during_first_send_deduplicates(monkeypatch):
    """Checker FAIL (PR #16280 comment 7879323773): B reads during A's in-flight FAIL send."""
    hits: list[str] = []
    first_send_hook = {"event_in": None, "event_release": None, "count": 0}
    fail_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.endswith("/fail"):
                idx = first_send_hook["count"]
                first_send_hook["count"] += 1
                code = fail_codes[idx] if idx < len(fail_codes) else 200
                hits.append(f"{self.path}:{code}")
                if idx == 0 and first_send_hook["event_in"] is not None:
                    first_send_hook["event_in"].set()
                    assert first_send_hook["event_release"].wait(timeout=5.0)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(b"ok" if code == 200 else b"err")
                return
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(store: dict[str, str], ts: datetime, count: int, *, err_src: str | None = None) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=10)).isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, ts - timedelta(seconds=60), ts, errors=1 if src == err_src else 0)
            )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for err_src in ("kalshi", "polymarket"):
                for delta_ms, mode in (
                    (1, "healthy_200_200"),
                    (1000, "healthy_200_200"),
                    (1, "dup_503_guarded"),
                    (1, "first_503_retry"),
                ):
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = T0 + timedelta(seconds=offset_s)
                        _seed(shared, ts, 100 + idx * 25)
                        w_res = run_dnpl_alert_check(warm, now=ts)
                        if offset_s == -60:
                            assert w_res["status"] == "ok"

                    hits.clear()
                    _seed(shared, T0, 200, err_src=err_src)
                    a_in_fail = threading.Event()
                    rel_a = threading.Event()
                    b_paused = threading.Event()
                    rel_b = threading.Event()
                    a_res: dict = {}
                    b_res: dict = {}
                    first_send_hook["event_in"] = a_in_fail
                    first_send_hook["event_release"] = rel_a
                    first_send_hook["count"] = 0
                    if mode == "dup_503_guarded":
                        fail_codes[:] = [200, 503]
                    elif mode == "first_503_retry":
                        fail_codes[:] = [503, 200]
                    else:
                        fail_codes[:] = [200, 200]

                    t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(redis_cls(shared), now=T0)))
                    t_a.start()
                    assert a_in_fail.wait(timeout=5.0)
                    # While A is in flight, Redis holds active=True, acked=False.
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                    b_cli = redis_cls(
                        shared,
                        pause_on_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_b = threading.Thread(
                        target=lambda: b_res.update(
                            run_dnpl_alert_check(b_cli, now=T0 + timedelta(milliseconds=delta_ms))
                        )
                    )
                    t_b.start()
                    assert b_paused.wait(timeout=5.0)

                    # Complete A first.
                    rel_a.set()
                    t_a.join(timeout=5.0)
                    if mode == "first_503_retry":
                        assert a_res["fail_ping_delivered"] is False
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False
                    else:
                        assert a_res["fail_ping_delivered"] is True
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                    # Release B.
                    rel_b.set()
                    t_b.join(timeout=5.0)
                    assert not t_a.is_alive() and not t_b.is_alive()

                    if mode == "first_503_retry":
                        assert b_res["fail_ping_attempted"] is True
                        assert b_res["fail_ping_delivered"] is True
                        assert hits == ["/poll/fail:503", "/poll/fail:200"]
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                    else:
                        assert b_res["deduplicated"] is True
                        assert b_res["confirmed_delivery"] is True
                        assert b_res["fail_ping_attempted"] is False
                        assert hits == ["/poll/fail:200"]
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                        # Next minute with fresh client deduplicates cleanly.
                        ts1 = T0 + timedelta(seconds=60)
                        _seed(shared, ts1, 240, err_src=err_src)
                        n_res = run_dnpl_alert_check(redis_cls(shared), now=ts1)
                        assert n_res["deduplicated"] is True
                        assert n_res["fail_ping_attempted"] is False
    finally:
        first_send_hook["event_in"] = None
        first_send_hook["event_release"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_second_poll_newer_failure_evidence_prevents_early_recovery(monkeypatch):
    """Checker FAIL (PR #16280 comment 7879436145): retain B's +1 failure evidence when deduping."""
    assert "local function iso_key" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "local function max_iso" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "cjson.encode(merged)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert ")?" not in _MONITOR_STATE_ATOMIC_SET_LUA

    merged_unit = _merge_acked_outage_state(
        {
            "active_outage": True,
            "fail_acknowledged": True,
            "outage_id": "oid-1",
            "outage_opened_at": T0.isoformat(),
            "outage_category": "preview_errors",
            "outage_fingerprint": "preview_errors:kalshi",
            "recovery_after": T0.isoformat(),
            "fail_attempts": 1,
            "fail_retry_epoch": 2,
            "state_updated_at": T0.isoformat(),
            "state_updated_at_ms": 1000,
            "state_token": "tok-a",
            "monitor_instance_id": "inst-a",
            "sources": {
                "kalshi": {
                    "last_failure_at": (T0 - timedelta(seconds=59)).isoformat(),
                    "last_receipt_window_end": (T0 - timedelta(seconds=59)).isoformat(),
                },
                "polymarket": {
                    "last_receipt_window_end": (T0 - timedelta(seconds=59)).isoformat(),
                },
            },
        },
        {
            "active_outage": True,
            "fail_acknowledged": False,
            "outage_id": "oid-1",
            "outage_opened_at": (T0 + timedelta(seconds=1)).isoformat(),
            "outage_category": "explicit_stop",
            "outage_fingerprint": "explicit_stop:polymarket",
            "recovery_after": (T0 + timedelta(seconds=1)).isoformat(),
            "fail_attempts": 0,
            "fail_retry_epoch": 1,
            "state_updated_at": (T0 + timedelta(seconds=1)).isoformat(),
            "state_updated_at_ms": 2000,
            "state_token": "tok-b",
            "monitor_instance_id": "inst-b",
            "sources": {
                "kalshi": {
                    "last_failure_at": (T0 - timedelta(seconds=120)).isoformat(),
                    "last_receipt_window_end": (T0 - timedelta(seconds=120)).isoformat(),
                },
                "polymarket": {
                    "last_failure_at": (T0 + timedelta(seconds=1)).isoformat(),
                    "last_receipt_window_end": (T0 + timedelta(seconds=1)).isoformat(),
                },
            },
        },
    )
    assert merged_unit["active_outage"] is True
    assert merged_unit["fail_acknowledged"] is True
    assert merged_unit["outage_id"] == "oid-1"
    assert merged_unit["outage_opened_at"] == T0.isoformat()
    assert merged_unit["outage_category"] == "preview_errors"
    assert merged_unit["outage_fingerprint"] == "preview_errors:kalshi"
    assert merged_unit["recovery_after"] == (T0 + timedelta(seconds=1)).isoformat()
    assert merged_unit["fail_attempts"] == 1
    assert merged_unit["fail_retry_epoch"] == 2
    assert merged_unit["state_token"] == "tok-b"
    assert merged_unit["monitor_instance_id"] == "inst-b"
    assert merged_unit["sources"]["kalshi"]["last_failure_at"] == (T0 - timedelta(seconds=59)).isoformat()
    assert merged_unit["sources"]["kalshi"]["last_receipt_window_end"] == (T0 - timedelta(seconds=59)).isoformat()
    assert merged_unit["sources"]["polymarket"]["last_failure_at"] == (T0 + timedelta(seconds=1)).isoformat()

    hits: list[str] = []
    first_send_hook = {"event_in": None, "event_release": None, "count": 0}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.endswith("/fail"):
                idx = first_send_hook["count"]
                first_send_hook["count"] += 1
                hits.append(f"{self.path}:200")
                if idx == 0 and first_send_hook["event_in"] is not None:
                    first_send_hook["event_in"].set()
                    assert first_send_hook["event_release"].wait(timeout=5.0)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
                return
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            health_key = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if src == stop_src and stop_at is not None:
                store[health_key] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "stop_reason": "rebind_failed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(health_key, None)

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t_plus1 = T0 + timedelta(seconds=1)
        t_plus62 = T0 + timedelta(seconds=62)
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for a_src in ("kalshi", "polymarket"):
                other_src = "polymarket" if a_src == "kalshi" else "kalshi"
                for b_src, b_kind in (
                    (a_src, "receipt"),
                    (other_src, "receipt"),
                    (a_src, "stop_marker"),
                    (other_src, "stop_marker"),
                ):
                    for mode in ("overlap", "serial"):
                        for rec_window in ("overlap_0_60", "clean_1_61"):
                            hits.clear()
                            reset_dnpl_alert_monitor_fallback_state()
                            shared: dict[str, str] = {}
                            warm = redis_cls(shared)
                            for idx, offset_s in enumerate((-180, -120, -60)):
                                ts = T0 + timedelta(seconds=offset_s)
                                _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 25)
                                w_res = run_dnpl_alert_check(warm, now=ts)
                                if offset_s == -60:
                                    assert w_res["status"] == "ok"

                            hits.clear()
                            # At T0: A sees a preview error in a receipt ending at -59.
                            _seed(
                                shared,
                                T0 - timedelta(seconds=119),
                                T0 - timedelta(seconds=59),
                                T0 - timedelta(seconds=60),
                                200,
                                err_src=a_src,
                            )

                            if mode == "overlap":
                                a_in_fail = threading.Event()
                                rel_a = threading.Event()
                                b_paused = threading.Event()
                                rel_b = threading.Event()
                                a_res: dict = {}
                                b_res: dict = {}
                                first_send_hook["event_in"] = a_in_fail
                                first_send_hook["event_release"] = rel_a
                                first_send_hook["count"] = 0

                                t_a = threading.Thread(
                                    target=lambda: a_res.update(run_dnpl_alert_check(redis_cls(shared), now=T0))
                                )
                                t_a.start()
                                assert a_in_fail.wait(timeout=5.0)
                                assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                                # At +1: supply newer failing receipt or stop marker on b_src.
                                _seed(
                                    shared,
                                    T0 - timedelta(seconds=59),
                                    t_plus1,
                                    T0 - timedelta(seconds=10),
                                    210,
                                    err_src=b_src if b_kind == "receipt" else None,
                                    stop_src=b_src if b_kind == "stop_marker" else None,
                                    stop_at=t_plus1 if b_kind == "stop_marker" else None,
                                )
                                b_cli = redis_cls(
                                    shared,
                                    pause_on_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)),
                                )
                                t_b = threading.Thread(
                                    target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_plus1))
                                )
                                t_b.start()
                                assert b_paused.wait(timeout=5.0)

                                # Complete A first, then finish B.
                                rel_a.set()
                                t_a.join(timeout=5.0)
                                assert a_res["fail_ping_delivered"] is True
                                assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                                rel_b.set()
                                t_b.join(timeout=5.0)
                                assert not t_a.is_alive() and not t_b.is_alive()
                            else:
                                first_send_hook["event_in"] = None
                                first_send_hook["event_release"] = None
                                first_send_hook["count"] = 0
                                a_res = run_dnpl_alert_check(redis_cls(shared), now=T0)
                                assert a_res["fail_ping_delivered"] is True
                                _seed(
                                    shared,
                                    T0 - timedelta(seconds=59),
                                    t_plus1,
                                    T0 - timedelta(seconds=10),
                                    210,
                                    err_src=b_src if b_kind == "receipt" else None,
                                    stop_src=b_src if b_kind == "stop_marker" else None,
                                    stop_at=t_plus1 if b_kind == "stop_marker" else None,
                                )
                                b_res = run_dnpl_alert_check(redis_cls(shared), now=t_plus1)

                            if b_kind == "stop_marker":
                                # Ruling 661 / Coordinator 7887886606: an acked preview_errors
                                # warning must escalate when a stop marker arrives.
                                assert b_res["deduplicated"] is False
                                assert b_res["fail_ping_attempted"] is True
                                assert b_res["confirmed_delivery"] is True
                                assert hits == ["/poll/fail:200", "/poll/fail:200"]
                            else:
                                assert b_res["deduplicated"] is True
                                assert b_res["fail_ping_attempted"] is False
                                assert b_res["confirmed_delivery"] is True
                                assert hits == ["/poll/fail:200"]

                            saved = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                            assert saved["active_outage"] is True
                            assert saved["fail_acknowledged"] is True
                            assert saved["sources"][b_src]["last_failure_at"] == t_plus1.isoformat()

                            # At +62: clean positive receipts with stop marker removed.
                            if rec_window == "overlap_0_60":
                                w_start = T0
                                w_end = T0 + timedelta(seconds=60)
                            else:
                                w_start = t_plus1
                                w_end = T0 + timedelta(seconds=61)
                            _seed(shared, w_start, w_end, T0 + timedelta(seconds=61), 260)
                            c_res = run_dnpl_alert_check(redis_cls(shared), now=t_plus62)

                            if rec_window == "overlap_0_60" or b_kind == "receipt":
                                assert c_res["status"] == "alert", (backend, a_src, b_src, b_kind, mode)
                                assert c_res["ok_ping_sent"] is False
                                assert c_res["fail_ping_attempted"] is False
                                assert c_res["deduplicated"] is True
                                assert hits == (
                                    ["/poll/fail:200", "/poll/fail:200"]
                                    if b_kind == "stop_marker"
                                    else ["/poll/fail:200"]
                                )
                                if rec_window != "overlap_0_60":
                                    _seed(
                                        shared,
                                        t_plus1 + timedelta(milliseconds=1),
                                        T0 + timedelta(seconds=61),
                                        T0 + timedelta(seconds=61),
                                        260,
                                    )
                                    c2_res = run_dnpl_alert_check(redis_cls(shared), now=t_plus62)
                                    assert c2_res["status"] == "ok", (backend, a_src, b_src, b_kind, mode)
                                    assert c2_res["ok_ping_sent"] is True
                                    assert hits == (
                                        ["/poll/fail:200", "/poll/fail:200", "/poll:200"]
                                        if b_kind == "stop_marker"
                                        else ["/poll/fail:200", "/poll:200"]
                                    )
                            else:
                                assert c_res["status"] == "ok", (backend, a_src, b_src, b_kind, mode)
                                assert c_res["ok_ping_sent"] is True
                                assert hits == (
                                    ["/poll/fail:200", "/poll/fail:200", "/poll:200"]
                                    if b_kind == "stop_marker"
                                    else ["/poll/fail:200", "/poll:200"]
                                )
    finally:
        first_send_hook["event_in"] = None
        first_send_hook["event_release"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_same_ms_503_retains_newer_failure_evidence_and_prevents_early_recovery(monkeypatch):
    """Checker FAIL (PR #16280 comment 7879708325): retain +0.3ms evidence across same-ms 503."""
    assert "local function ratchet_evidence" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "local function preserve_on_superseded" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert ")?" not in _MONITOR_STATE_ATOMIC_SET_LUA

    t_base = T0.replace(microsecond=0)
    t_300us = t_base + timedelta(microseconds=300)
    assert int(round(t_base.timestamp() * 1000.0)) == int(round(t_300us.timestamp() * 1000.0))

    ratcheted = _ratchet_active_outage_evidence(
        {
            "active_outage": True,
            "fail_acknowledged": False,
            "outage_id": "oid-a",
            "outage_opened_at": t_base.isoformat(),
            "outage_category": "preview_errors",
            "outage_fingerprint": "preview_errors:kalshi",
            "recovery_after": t_base.isoformat(),
            "fail_attempts": 1,
            "fail_retry_epoch": 3,
            "state_updated_at": t_base.isoformat(),
            "state_updated_at_ms": 1000,
            "state_token": "tok-a2",
            "sources": {
                "kalshi": {
                    "last_failure_at": (t_base - timedelta(seconds=59, microseconds=999700)).isoformat(),
                    "last_receipt_window_end": (t_base - timedelta(seconds=59, microseconds=999700)).isoformat(),
                },
            },
        },
        {
            "active_outage": True,
            "fail_acknowledged": True,
            "outage_id": "oid-b",
            "recovery_after": t_300us.isoformat(),
            "fail_attempts": 9,
            "fail_retry_epoch": 9,
            "state_updated_at_ms": 2000,
            "state_token": "tok-b",
            "sources": {
                "kalshi": {
                    "last_failure_at": t_300us.isoformat(),
                    "last_receipt_window_end": t_300us.isoformat(),
                },
                "polymarket": {
                    "last_failure_at": t_300us.isoformat(),
                },
            },
        },
    )
    assert ratcheted["state_token"] == "tok-a2"
    assert ratcheted["fail_acknowledged"] is False
    assert ratcheted["outage_id"] == "oid-a"
    assert ratcheted["fail_attempts"] == 1
    assert ratcheted["fail_retry_epoch"] == 3
    assert ratcheted["state_updated_at_ms"] == 1000
    assert ratcheted["recovery_after"] == t_300us.isoformat()
    assert ratcheted["sources"]["kalshi"]["last_failure_at"] == t_300us.isoformat()
    assert ratcheted["sources"]["kalshi"]["last_receipt_window_end"] == t_300us.isoformat()
    assert ratcheted["sources"]["polymarket"]["last_failure_at"] == t_300us.isoformat()

    hits: list[str] = []
    first_send_hook = {"event_in": None, "event_release": None, "count": 0}
    fail_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.endswith("/fail"):
                idx = first_send_hook["count"]
                first_send_hook["count"] += 1
                code = fail_codes[idx] if idx < len(fail_codes) else 200
                hits.append(f"{self.path}:{code}")
                if idx == 0 and first_send_hook["event_in"] is not None:
                    first_send_hook["event_in"].set()
                    assert first_send_hook["event_release"].wait(timeout=5.0)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(b"ok" if code == 200 else b"err")
                return
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            health_key = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if src == stop_src and stop_at is not None:
                store[health_key] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "stop_reason": "rebind_failed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(health_key, None)

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms:
                    from app.utils.dnpl_alert_monitor import (
                        _ESCALATION_OVER_PREVIEW_ERRORS,
                        _NON_STOP_WARNING_CATEGORIES,
                    )

                    nxt_e = json.loads(payload)
                    same_ms_esc = (
                        old_active == 1
                        and int(new_active) == 1
                        and int(new_acked) == 0
                        and cur.get("outage_category") in _NON_STOP_WARNING_CATEGORIES
                        and nxt_e.get("outage_category") in _ESCALATION_OVER_PREVIEW_ERRORS
                    )
                    if not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0) and not same_ms_esc:
                        if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                            return 0
                        if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                            if old_active == 1 and int(new_active) == 1:
                                self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, nxt_e))
                            return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t_a_end = t_base - timedelta(seconds=59, microseconds=999700)
        t_a_start = t_a_end - timedelta(seconds=60)
        t_plus62 = t_base + timedelta(seconds=62)
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for a_src in ("kalshi", "polymarket"):
                other_src = "polymarket" if a_src == "kalshi" else "kalshi"
                for b_src, b_kind in (
                    (a_src, "receipt"),
                    (other_src, "receipt"),
                    (a_src, "stop_marker"),
                    (other_src, "stop_marker"),
                ):
                    for rec_window in ("overlap_0_60", "clean_1_61"):
                        hits.clear()
                        fail_codes[:] = [503, 200]
                        reset_dnpl_alert_monitor_fallback_state()
                        shared: dict[str, str] = {}
                        warm = redis_cls(shared)
                        for idx, offset_s in enumerate((-180, -120, -60)):
                            ts = t_base + timedelta(seconds=offset_s)
                            _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 25)
                            w_res = run_dnpl_alert_check(warm, now=ts)
                            if offset_s == -60:
                                assert w_res["status"] == "ok"

                        hits.clear()
                        _seed(shared, t_a_start, t_a_end, t_base - timedelta(seconds=60), 200, err_src=a_src)
                        a_in_fail = threading.Event()
                        rel_a = threading.Event()
                        b_paused = threading.Event()
                        rel_b = threading.Event()
                        a_res: dict = {}
                        b_res: dict = {}
                        first_send_hook["event_in"] = a_in_fail
                        first_send_hook["event_release"] = rel_a
                        first_send_hook["count"] = 0

                        t_a = threading.Thread(
                            target=lambda: a_res.update(run_dnpl_alert_check(redis_cls(shared), now=t_base))
                        )
                        t_a.start()
                        assert a_in_fail.wait(timeout=5.0)
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                        # At +0.3ms (rounds to same ms as t_base): newer receipt error or stop marker.
                        if b_kind == "receipt":
                            _seed(shared, t_a_end, t_300us, t_base - timedelta(seconds=10), 210, err_src=b_src)
                        else:
                            _seed(
                                shared,
                                t_a_start,
                                t_a_end,
                                t_base - timedelta(seconds=60),
                                200,
                                err_src=a_src,
                                stop_src=b_src,
                                stop_at=t_300us,
                            )
                        b_cli = redis_cls(
                            shared,
                            pause_on_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)),
                        )
                        t_b = threading.Thread(
                            target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_300us))
                        )
                        t_b.start()
                        assert b_paused.wait(timeout=5.0)

                        # A gets 503 and completes first, rotating state_token at the same ms.
                        rel_a.set()
                        t_a.join(timeout=5.0)
                        assert a_res["fail_ping_delivered"] is False
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                        # B finishes: same-warning receipt stays superseded (preserving +0.3ms evidence);
                        # an independently observed stop marker was never attempted and escalates immediately.
                        from app.utils.dnpl_alert_monitor import _ESCALATION_OVER_PREVIEW_ERRORS

                        rel_b.set()
                        t_b.join(timeout=5.0)
                        assert not t_a.is_alive() and not t_b.is_alive()
                        saved = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                        assert saved["active_outage"] is True
                        assert saved["sources"][b_src]["last_failure_at"] == t_300us.isoformat()

                        if b_kind == "receipt":
                            assert b_res["superseded"] is True
                            assert b_res["fail_ping_attempted"] is False
                            assert hits == ["/poll/fail:503"]
                            assert saved["fail_acknowledged"] is False
                        else:
                            assert b_res["superseded"] is False
                            assert b_res["fail_ping_attempted"] is True
                            assert b_res["fail_ping_delivered"] is True
                            assert hits == ["/poll/fail:503", "/poll/fail:200"]
                            assert saved["outage_category"] in _ESCALATION_OVER_PREVIEW_ERRORS
                            assert saved["fail_acknowledged"] is True

                        # At +62: clean positive receipts with stop marker removed.
                        if rec_window == "overlap_0_60":
                            w_start = t_base
                            w_end = t_base + timedelta(seconds=60)
                        else:
                            w_start = t_base + timedelta(seconds=1)
                            w_end = t_base + timedelta(seconds=61)
                        _seed(shared, w_start, w_end, t_base + timedelta(seconds=61), 260)
                        c_res = run_dnpl_alert_check(redis_cls(shared), now=t_plus62)

                        if rec_window == "overlap_0_60":
                            assert c_res["status"] == "alert", (backend, a_src, b_src, b_kind)
                            assert c_res["ok_ping_sent"] is False
                            if b_kind == "receipt":
                                assert c_res["fail_ping_attempted"] is True
                                assert c_res["fail_ping_delivered"] is True
                                assert hits == ["/poll/fail:503", "/poll/fail:200"]
                            else:
                                assert c_res["fail_ping_attempted"] is False
                                assert hits == ["/poll/fail:503", "/poll/fail:200"]
                            assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                        else:
                            assert c_res["status"] == "ok", (backend, a_src, b_src, b_kind)
                            assert c_res["ok_ping_sent"] is True
                            expected_hits = (
                                ["/poll/fail:503", "/poll:200"]
                                if b_kind == "receipt"
                                else ["/poll/fail:503", "/poll/fail:200", "/poll:200"]
                            )
                            assert hits == expected_hits
    finally:
        first_send_hook["event_in"] = None
        first_send_hook["event_release"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_stale_clean_poll_overlapping_failure_both_orders(monkeypatch):
    """Checker FAIL (PR #16280 comment 7879765054): clean poll B reads pre-outage state before A."""
    assert "local function healthy_proves_post_outage" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert ")?" not in _MONITOR_STATE_ATOMIC_SET_LUA

    hits: list[str] = []
    fail_codes: list[int] = []
    send_state = {"count": 0}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.endswith("/fail"):
                idx = send_state["count"]
                send_state["count"] += 1
                code = fail_codes[idx] if idx < len(fail_codes) else 200
                hits.append(f"{self.path}:{code}")
                self.send_response(code)
                self.end_headers()
                self.wfile.write(b"ok" if code == 200 else b"err")
                return
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, pause_on_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._pause_on_second_mget = pause_on_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            vals = super().mget(keys)
            if self._pause_on_second_mget is not None and self._mget_calls == 2:
                self._pause_on_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t_base = T0.replace(microsecond=0)
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for err_src in ("kalshi", "polymarket"):
                for delta_ms in (1, 1000):
                    for a_code in (200, 503):
                        for order in ("a_first", "b_first"):
                            hits.clear()
                            send_state["count"] = 0
                            fail_codes[:] = [a_code, 200]
                            reset_dnpl_alert_monitor_fallback_state()
                            shared: dict[str, str] = {}
                            warm = redis_cls(shared)
                            for idx, offset_s in enumerate((-180, -120, -60)):
                                ts = t_base + timedelta(seconds=offset_s)
                                _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 25)
                                w_res = run_dnpl_alert_check(warm, now=ts)
                                if offset_s == -60:
                                    assert w_res["status"] == "ok"

                            hits.clear()
                            a_paused = threading.Event()
                            rel_a = threading.Event()
                            b_paused = threading.Event()
                            rel_b = threading.Event()
                            a_res: dict = {}
                            b_res: dict = {}

                            t_b = t_base + timedelta(milliseconds=delta_ms)
                            t_a_end = t_base - timedelta(seconds=59) + timedelta(milliseconds=delta_ms - 1 if delta_ms == 1 else 0)
                            # At t_base: A reads failing receipt ending at -59 (shifted by 0/1ms).
                            _seed(shared, t_a_end - timedelta(seconds=60), t_a_end, t_base - timedelta(seconds=60), 200, err_src=err_src)
                            a_cli = redis_cls(shared, pause_on_second_mget=lambda _p=a_paused, _r=rel_a: (_p.set(), _r.wait(timeout=5.0)))
                            t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=t_base)))
                            t_a.start()
                            assert a_paused.wait(timeout=5.0)

                            # At t_b: B reads clean minute starting at t_a_end (before t_base outage).
                            _seed(shared, t_a_end, t_b, t_b - timedelta(milliseconds=100), 210)
                            b_cli = redis_cls(shared, pause_on_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)))
                            t_b_thr = threading.Thread(target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t_b)))
                            t_b_thr.start()
                            assert b_paused.wait(timeout=5.0)

                            if order == "a_first":
                                rel_a.set()
                                t_a.join(timeout=5.0)
                                assert a_res["status"] == "alert"
                                assert a_res["fail_ping_attempted"] is True
                                assert a_res["fail_ping_delivered"] is (a_code == 200)
                                assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True

                                rel_b.set()
                                t_b_thr.join(timeout=5.0)
                                assert b_res["superseded"] is True
                                assert b_res["ok_ping_sent"] is False
                                assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True
                            else:
                                rel_b.set()
                                t_b_thr.join(timeout=5.0)
                                assert b_res["ok_ping_sent"] is True
                                assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False

                                rel_a.set()
                                t_a.join(timeout=5.0)
                                assert a_res["status"] == "alert", (backend, err_src, delta_ms, a_code)
                                assert a_res["superseded"] is False
                                assert a_res["fail_ping_attempted"] is True
                                assert a_res["fail_ping_delivered"] is (a_code == 200)
                                saved_after_a = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                                assert saved_after_a["active_outage"] is True
                                assert saved_after_a["fail_acknowledged"] is (a_code == 200)

                            # Overlapping clean check at +2s still withholds OK (and retries if 503).
                            t_c = t_base + timedelta(seconds=2)
                            _seed(shared, t_a_end, t_c, t_c - timedelta(milliseconds=100), 220)
                            c_res = run_dnpl_alert_check(redis_cls(shared), now=t_c)
                            assert c_res["status"] == "alert", (backend, err_src, delta_ms, a_code, order)
                            assert c_res["ok_ping_sent"] is False
                            if a_code == 503:
                                assert c_res["fail_ping_delivered"] is True
                            else:
                                assert c_res["fail_ping_attempted"] is False
                                assert c_res["deduplicated"] is True

                            # Clean [1, 61] minute at +62 recovers and sends OK.
                            t_rec = t_base + timedelta(seconds=62)
                            _seed(shared, t_base + timedelta(seconds=1), t_base + timedelta(seconds=61), t_base + timedelta(seconds=61), 260)
                            r_res = run_dnpl_alert_check(redis_cls(shared), now=t_rec)
                            assert r_res["status"] == "ok"
                            assert r_res["ok_ping_sent"] is True
                            assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False

        # Control: a genuinely stale outage A (t_base) arriving AFTER clean [1, 61] recovery
        # at +62 must be rejected and must NOT re-open the recovered outage.
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            hits.clear()
            send_state["count"] = 0
            fail_codes[:] = [200]
            reset_dnpl_alert_monitor_fallback_state()
            shared = {}
            warm = redis_cls(shared)
            for idx, offset_s in enumerate((-180, -120, -60)):
                ts = t_base + timedelta(seconds=offset_s)
                _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 25)
                run_dnpl_alert_check(warm, now=ts)

            hits.clear()
            a_paused = threading.Event()
            rel_a = threading.Event()
            a_res = {}
            _seed(shared, t_base - timedelta(seconds=119), t_base - timedelta(seconds=59), t_base - timedelta(seconds=60), 200, err_src="kalshi")
            a_cli = redis_cls(shared, pause_on_second_mget=lambda _p=a_paused, _r=rel_a: (_p.set(), _r.wait(timeout=5.0)))
            t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=t_base)))
            t_a.start()
            assert a_paused.wait(timeout=5.0)

            # Keep monitor state continuity (<65s gap) before recovery at +62.
            _seed(shared, t_base - timedelta(seconds=59), t_base + timedelta(seconds=2), t_base + timedelta(seconds=1), 230)
            mid_res = run_dnpl_alert_check(redis_cls(shared), now=t_base + timedelta(seconds=2))
            assert mid_res["status"] == "ok"

            _seed(shared, t_base + timedelta(seconds=1), t_base + timedelta(seconds=61), t_base + timedelta(seconds=61), 260)
            rec_res = run_dnpl_alert_check(redis_cls(shared), now=t_base + timedelta(seconds=62))
            assert rec_res["status"] == "ok"
            assert rec_res["ok_ping_sent"] is True

            rel_a.set()
            t_a.join(timeout=5.0)
            assert a_res["superseded"] is True
            assert a_res["fail_ping_attempted"] is False
            assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False
            assert hits == ["/poll:200", "/poll:200"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_delayed_failure_ratchet_blocks_in_flight_recovery_with_matching_token(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880100432): ratcheted X failure blocks D even with matching token."""
    assert "local function healthy_clears_active_outage" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert ")?" not in _MONITOR_STATE_ATOMIC_SET_LUA

    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _set_src(store: dict[str, str], src: str, w_start: datetime, w_end: datetime, pub_at: datetime, count: int, *, errors: int = 0) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": pub_at.isoformat(),
            "dyno": "worker-ws.1",
        })
        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _rcpt(src, w_start, w_end, errors=errors)
        )

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, before_second_mget=None, after_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._before_second_mget = before_second_mget
            self._after_second_mget = after_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            if self._before_second_mget is not None and self._mget_calls == 2:
                self._before_second_mget()
            vals = super().mget(keys)
            if self._after_second_mget is not None and self._mget_calls == 2:
                self._after_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for src_x, src_y in (("kalshi", "polymarket"), ("polymarket", "kalshi")):
                for x_has_error in (True, False):
                    hits.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-240, -180, -120)):
                        ts = t0 + timedelta(seconds=offset_s)
                        _set_src(shared, src_x, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                        _set_src(shared, src_y, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 200 + idx * 20)
                        run_dnpl_alert_check(warm, now=ts)

                    hits.clear()
                    # Open & acknowledge outage at -60 on Y (error ending -119).
                    _set_src(shared, src_x, t0 - timedelta(seconds=180), t0 - timedelta(seconds=120), t0 - timedelta(seconds=70), 160)
                    _set_src(shared, src_y, t0 - timedelta(seconds=179), t0 - timedelta(seconds=119), t0 - timedelta(seconds=70), 260, errors=1)
                    a1 = run_dnpl_alert_check(redis_cls(shared), now=t0 - timedelta(seconds=60))
                    assert a1["status"] == "alert"
                    assert a1["fail_ping_delivered"] is True

                    # Poll again at 0 (Y error ending -59).
                    _set_src(shared, src_x, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60), t0 - timedelta(seconds=10), 180)
                    _set_src(shared, src_y, t0 - timedelta(seconds=119), t0 - timedelta(seconds=59), t0 - timedelta(seconds=10), 280, errors=1)
                    a2 = run_dnpl_alert_check(redis_cls(shared), now=t0)
                    assert a2["deduplicated"] is True

                    # Make Y error [-59, +1] and X clean [-59.8, +0.2] available.
                    t_x_02 = t0 + timedelta(milliseconds=200)
                    t_x_602 = t0 + timedelta(seconds=60, milliseconds=200)
                    _set_src(shared, src_x, t0 - timedelta(seconds=59, milliseconds=800), t_x_02, t_x_02, 200)
                    _set_src(shared, src_y, t0 - timedelta(seconds=59), t0 + timedelta(seconds=1), t0 + timedelta(seconds=1), 300, errors=1)

                    # 1. Start B at +61.4, paused BEFORE its receipts/state MGET.
                    b_paused = threading.Event()
                    rel_b = threading.Event()
                    b_res: dict = {}
                    b_cli = redis_cls(
                        shared,
                        before_second_mget=lambda _p=b_paused, _r=rel_b: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_b = threading.Thread(
                        target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=61, milliseconds=400)))
                    )
                    t_b.start()
                    assert b_paused.wait(timeout=5.0)

                    # 2. C at +61.5 reads X (+0.2) and Y (+1) and finishes -> outage active, tok = T_C.
                    c_res = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=61, milliseconds=500))
                    assert c_res["status"] == "alert"
                    tok_c = json.loads(shared[MONITOR_STATE_REDIS_KEY])["state_token"]

                    # 3. Make Y clean [+1.001, +61.001] available. D at +61.6 reads it + earlier X clean + tok_c, paused AFTER MGET.
                    _set_src(shared, src_y, t0 + timedelta(seconds=1, milliseconds=1), t0 + timedelta(seconds=61, milliseconds=1), t0 + timedelta(seconds=61), 340)
                    d_paused = threading.Event()
                    rel_d = threading.Event()
                    d_res: dict = {}
                    d_cli = redis_cls(
                        shared,
                        after_second_mget=lambda _p=d_paused, _r=rel_d: (_p.set(), _r.wait(timeout=5.0)),
                    )
                    t_d = threading.Thread(
                        target=lambda: d_res.update(run_dnpl_alert_check(d_cli, now=t0 + timedelta(seconds=61, milliseconds=600)))
                    )
                    t_d.start()
                    assert d_paused.wait(timeout=5.0)

                    # 4. Make X [+0.2, +60.2] available (error or clean control). Finish B, then D.
                    _set_src(shared, src_x, t_x_02, t_x_602, t_x_602, 240, errors=1 if x_has_error else 0)
                    rel_b.set()
                    t_b.join(timeout=5.0)
                    if x_has_error:
                        assert b_res["superseded"] is True
                        saved_b = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                        assert saved_b["state_token"] == tok_c
                        assert saved_b["sources"][src_x]["last_failure_at"] == t_x_602.isoformat()

                    rel_d.set()
                    t_d.join(timeout=5.0)
                    assert not t_b.is_alive() and not t_d.is_alive()

                    if x_has_error:
                        assert d_res["superseded"] is True, (backend, src_x, src_y)
                        assert d_res["ok_ping_sent"] is False
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True
                        assert hits == ["/poll/fail:200"]

                        # Both clean strictly after src_x failure end recovers cleanly.
                        _set_src(shared, src_x, t_x_602 + timedelta(milliseconds=1), t0 + timedelta(seconds=120, milliseconds=201), t0 + timedelta(seconds=120, milliseconds=201), 280)
                        _set_src(shared, src_y, t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 380)
                        m_res = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=122))
                        assert m_res["status"] == "ok"
                        assert m_res["ok_ping_sent"] is True
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False
                    else:
                        assert (b_res["ok_ping_sent"] or d_res["ok_ping_sent"]) is True, (backend, src_x, src_y)
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False
                        assert hits == ["/poll/fail:200", "/poll:200"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_older_acked_alert_after_intervening_ok_reasserts_fresh_fail(monkeypatch):
    """Checker 7880166736 & Coordinator 7880173976: older acked alert after intervening OK sends fresh FAIL."""
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _set_src(
        store: dict[str, str],
        src: str,
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        errors: int = 0,
        bound: bool = True,
        authority_state: str = "ready",
        stop_at: datetime | None = None,
        stop_reason: str | None = None,
    ) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": bound,
            "authority_state": authority_state,
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": pub_at.isoformat(),
            "dyno": "worker-ws.1",
        })
        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _rcpt(src, w_start, w_end, errors=errors)
        )
        hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
        if stop_at is not None or stop_reason is not None:
            store[hkey] = json.dumps({
                "source": src,
                "bound": bound,
                "authority_state": "stopped",
                "reported_at": (stop_at or w_end).isoformat(),
                "reason": stop_reason or "rebind_failed",
                "dyno": "worker-ws.1",
            })
        else:
            store.pop(hkey, None)

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, before_second_mget=None, after_second_mget=None):
            super().__init__()
            self.data = shared_data
            self._mget_calls = 0
            self._before_second_mget = before_second_mget
            self._after_second_mget = after_second_mget

        def mget(self, keys):
            self._mget_calls += 1
            if self._before_second_mget is not None and self._mget_calls == 2:
                self._before_second_mget()
            vals = super().mget(keys)
            if self._after_second_mget is not None and self._mget_calls == 2:
                self._after_second_mget()
            return vals

        def get(self, key):
            if self.fail_mget:
                raise RuntimeError("redis get down")
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        # Part 1: Checker 7880166736 (D finishes OK first, then B with newer X error + old ack).
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for src_x, src_y in (("kalshi", "polymarket"), ("polymarket", "kalshi")):
                hits.clear()
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                warm = redis_cls(shared)
                for idx, offset_s in enumerate((-240, -180, -120)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _set_src(shared, src_x, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                    _set_src(shared, src_y, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 200 + idx * 20)
                    run_dnpl_alert_check(warm, now=ts)

                hits.clear()
                _set_src(shared, src_x, t0 - timedelta(seconds=180), t0 - timedelta(seconds=120), t0 - timedelta(seconds=70), 160)
                _set_src(shared, src_y, t0 - timedelta(seconds=179), t0 - timedelta(seconds=119), t0 - timedelta(seconds=70), 260, errors=1)
                a1 = run_dnpl_alert_check(redis_cls(shared), now=t0 - timedelta(seconds=60))
                assert a1["fail_ping_delivered"] is True

                _set_src(shared, src_x, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60), t0 - timedelta(seconds=10), 180)
                _set_src(shared, src_y, t0 - timedelta(seconds=119), t0 - timedelta(seconds=59), t0 - timedelta(seconds=10), 280, errors=1)
                assert run_dnpl_alert_check(redis_cls(shared), now=t0)["deduplicated"] is True

                t_x_02 = t0 + timedelta(milliseconds=200)
                t_x_602 = t0 + timedelta(seconds=60, milliseconds=200)
                _set_src(shared, src_x, t0 - timedelta(seconds=59, milliseconds=800), t_x_02, t_x_02, 200)
                _set_src(shared, src_y, t0 - timedelta(seconds=59), t0 + timedelta(seconds=1), t0 + timedelta(seconds=1), 300, errors=1)
                assert run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=1, milliseconds=100))["deduplicated"] is True

                b_before = threading.Event()
                b_after = threading.Event()
                rel_b_before = threading.Event()
                rel_b_after = threading.Event()
                b_res: dict = {}
                b_cli = redis_cls(
                    shared,
                    before_second_mget=lambda: (b_before.set(), rel_b_before.wait(timeout=5.0)),
                    after_second_mget=lambda: (b_after.set(), rel_b_after.wait(timeout=5.0)),
                )
                t_b = threading.Thread(
                    target=lambda: b_res.update(run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=61, milliseconds=400)))
                )
                t_b.start()
                assert b_before.wait(timeout=5.0)

                # D at +61.6 reads acked outage, X clean (+0.2), Y clean [+1.001, +61.001].
                _set_src(shared, src_y, t0 + timedelta(seconds=1, milliseconds=1), t0 + timedelta(seconds=61, milliseconds=1), t0 + timedelta(seconds=61), 340)
                d_after = threading.Event()
                rel_d = threading.Event()
                d_res: dict = {}
                d_cli = redis_cls(shared, after_second_mget=lambda: (d_after.set(), rel_d.wait(timeout=5.0)))
                t_d = threading.Thread(
                    target=lambda: d_res.update(run_dnpl_alert_check(d_cli, now=t0 + timedelta(seconds=61, milliseconds=600)))
                )
                t_d.start()
                assert d_after.wait(timeout=5.0)

                # X error [+0.2, +60.2] arrives; B reads while outage is still acknowledged, then pauses.
                _set_src(shared, src_x, t_x_02, t_x_602, t_x_602, 240, errors=1)
                rel_b_before.set()
                assert b_after.wait(timeout=5.0)

                # Finish D (sends OK), then finish B (must drop stale ack and send fresh FAIL).
                rel_d.set()
                t_d.join(timeout=5.0)
                assert d_res["ok_ping_sent"] is True

                rel_b_after.set()
                t_b.join(timeout=5.0)
                assert b_res["status"] == "alert", (backend, src_x, src_y)
                assert b_res["superseded"] is False
                assert b_res["fail_ping_delivered"] is True
                assert hits == ["/poll/fail:200", "/poll:200", "/poll/fail:200"]
                saved = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                assert saved["active_outage"] is True
                assert saved["fail_acknowledged"] is True

                # Genuine later clean recovery at +122 sends OK.
                _set_src(shared, src_x, t0 + timedelta(seconds=61, milliseconds=500), t0 + timedelta(seconds=121, milliseconds=500), t0 + timedelta(seconds=121, milliseconds=500), 280)
                _set_src(shared, src_y, t0 + timedelta(seconds=61, milliseconds=500), t0 + timedelta(seconds=121, milliseconds=500), t0 + timedelta(seconds=121, milliseconds=500), 380)
                r_res = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=122))
                assert r_res["status"] == "ok"
                assert r_res["ok_ping_sent"] is True

        # Part 2: Coordinator 7880173976 (A at T+60.015 sees stop + old ack; B at 0/+5/+150ms writes OK first).
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for stop_src in ("kalshi", "polymarket"):
                other_src = "polymarket" if stop_src == "kalshi" else "kalshi"
                for b_offset_ms in (0, 5, 150):
                    for variant in ("unbound_stop", "bound_newer_stop"):
                        hits.clear()
                        reset_dnpl_alert_monitor_fallback_state()
                        shared = {}
                        warm = redis_cls(shared)
                        for idx, offset_s in enumerate((-180, -120, -60)):
                            ts = t0 + timedelta(seconds=offset_s)
                            _set_src(shared, stop_src, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                            _set_src(shared, other_src, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 200 + idx * 20)
                            run_dnpl_alert_check(warm, now=ts)

                        hits.clear()
                        # Acknowledge error on stop_src at T (t0).
                        _set_src(shared, stop_src, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, errors=1)
                        _set_src(shared, other_src, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 260)
                        assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                        # A at T+60.015 sees clean receipts [T, T+60], pub T+59, and stop marker on stop_src.
                        t_a = t0 + timedelta(seconds=60, milliseconds=15)
                        t_b = t_a + timedelta(milliseconds=b_offset_ms)
                        _set_src(
                            shared,
                            stop_src,
                            t0,
                            t0 + timedelta(seconds=60),
                            t0 + timedelta(seconds=59),
                            180,
                            bound=(variant == "bound_newer_stop"),
                            authority_state="ready" if variant == "bound_newer_stop" else "stopped",
                            stop_at=(t0 + timedelta(seconds=58)) if variant == "bound_newer_stop" else t_a,
                            stop_reason="identity_changed",
                        )
                        _set_src(shared, other_src, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 280)
                        a_after = threading.Event()
                        rel_a = threading.Event()
                        a_res: dict = {}
                        a_cli = redis_cls(shared, after_second_mget=lambda: (a_after.set(), rel_a.wait(timeout=5.0)))
                        t_a_thr = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=t_a)))
                        t_a_thr.start()
                        assert a_after.wait(timeout=5.0)

                        # B sees ready feeds, writes healthy and sends OK.
                        _set_src(shared, stop_src, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                        _set_src(shared, other_src, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 280)
                        b_res = run_dnpl_alert_check(redis_cls(shared), now=t_b)
                        assert b_res["ok_ping_sent"] is True

                        rel_a.set()
                        t_a_thr.join(timeout=5.0)
                        expected_cat = "conflict_stop_outlasts_live" if variant == "bound_newer_stop" else "failed_reconnect"
                        assert a_res["category"] == expected_cat, (backend, stop_src, b_offset_ms, variant)
                        assert a_res["superseded"] is False
                        assert a_res["fail_ping_delivered"] is True
                        assert hits == ["/poll/fail:200", "/poll:200", "/poll/fail:200"]
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

        # Control: genuinely stale acked A arriving AFTER clean [T+61, T+121] recovery at T+122 stays superseded.
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            hits.clear()
            reset_dnpl_alert_monitor_fallback_state()
            shared = {}
            warm = redis_cls(shared)
            for idx, offset_s in enumerate((-180, -120, -60)):
                ts = t0 + timedelta(seconds=offset_s)
                _set_src(shared, "kalshi", ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                _set_src(shared, "polymarket", ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 200 + idx * 20)
                run_dnpl_alert_check(warm, now=ts)

            hits.clear()
            _set_src(shared, "kalshi", t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, errors=1)
            _set_src(shared, "polymarket", t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 260)
            assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

            t_a = t0 + timedelta(seconds=60, milliseconds=15)
            _set_src(shared, "kalshi", t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180, bound=False, authority_state="stopped", stop_at=t_a, stop_reason="rebind_failed")
            _set_src(shared, "polymarket", t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 280)
            a_after = threading.Event()
            rel_a = threading.Event()
            a_res = {}
            a_cli = redis_cls(shared, after_second_mget=lambda: (a_after.set(), rel_a.wait(timeout=5.0)))
            t_a_thr = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=t_a)))
            t_a_thr.start()
            assert a_after.wait(timeout=5.0)

            # Keep monitor state continuity (<65s gap) before clean [T+61, T+121] recovery at T+122.
            _set_src(shared, "kalshi", t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
            _set_src(shared, "polymarket", t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 280)
            mid_res = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=61))
            assert mid_res["ok_ping_sent"] is True

            _set_src(shared, "kalshi", t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 220)
            _set_src(shared, "polymarket", t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 320)
            rec_res = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=122))
            assert rec_res["ok_ping_sent"] is True

            rel_a.set()
            t_a_thr.join(timeout=5.0)
            assert a_res["superseded"] is True
            assert a_res["fail_ping_attempted"] is False
            assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is False
            assert hits == ["/poll/fail:200", "/poll:200", "/poll:200"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_post_ok_missing_or_malformed_state_routes_to_error_channel(monkeypatch):
    """Coordinator CHANGES (PR #16280 comment 7880262182): missing/malformed post-OK state fails closed."""
    from http.server import ThreadingHTTPServer

    hits: list[str] = []
    ok_hook = {"fn": None}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            hits.append(f"{self.path}:200")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _FaultingGetRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, fault: str | None = None):
            super().__init__()
            self.data = shared_data
            self._fault = fault
            self._fault_armed = False

        def arm_fault(self):
            self._fault_armed = True

        def get(self, key):
            if self._fault_armed and key == MONITOR_STATE_REDIS_KEY:
                self._fault_armed = False
                if self._fault == "missing":
                    return None
                if self._fault == "malformed":
                    return "{not-json"
                if self._fault == "exception":
                    raise RuntimeError("injected post-ok read error")
            return self.data.get(key)

    try:
        t0 = T0.replace(microsecond=0)
        for src in ("kalshi", "polymarket"):
            for case in ("missing", "malformed", "exception", "normal_recheck", "key_loss", "healthy_overlap"):
                hits.clear()
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                warm = _FaultingGetRedis(shared)
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                    run_dnpl_alert_check(warm, now=ts)

                hits.clear()
                # Open & ack outage at T.
                _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                a_res = run_dnpl_alert_check(_FaultingGetRedis(shared), now=t0)
                assert a_res["fail_ping_delivered"] is True

                # Clean window [T, T+60] ready at T+60.010; delay OK delivery.
                t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                ok_cli = _FaultingGetRedis(shared, fault=case if case in ("missing", "malformed", "exception") else None)

                def _during_ok(_case=case, _src=src, _shared=shared, _t0=t0, _t_stop=t_stop, _ok_cli=ok_cli):
                    if _case == "healthy_overlap":
                        cur = json.loads(_shared[MONITOR_STATE_REDIS_KEY])
                        cur["active_outage"] = False
                        cur["state_token"] = "sibling-healthy-tok"
                        cur["state_updated_at"] = _t_stop.isoformat()
                        cur["state_updated_at_ms"] = int(round(_t_stop.timestamp() * 1000))
                        _shared[MONITOR_STATE_REDIS_KEY] = json.dumps(cur)
                        return
                    if _case == "key_loss":
                        _shared.pop(MONITOR_STATE_REDIS_KEY, None)
                        return
                    _seed(_shared, _t0, _t0 + timedelta(seconds=60), _t0 + timedelta(seconds=59), 180, stop_src=_src, stop_at=_t_stop)
                    stop_res = run_dnpl_alert_check(_FaultingGetRedis(_shared), now=_t_stop)
                    assert stop_res["fail_ping_delivered"] is True
                    if _case in ("missing", "malformed", "exception"):
                        _ok_cli.arm_fault()

                ok_hook["fn"] = _during_ok
                ok_res = run_dnpl_alert_check(ok_cli, now=t_ok)
                assert ok_res["ok_ping_sent"] is True

                if case in ("missing", "malformed", "exception", "key_loss"):
                    assert ok_res["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, (src, case)
                    assert ok_res["fail_ping_attempted"] is True
                    assert ok_res["fail_ping_delivered"] is True
                    assert ok_res["confirmed_delivery"] is False
                    if case == "key_loss":
                        assert hits == ["/poll/fail:200", "/poll:200", "/monitor-error/fail:200"]
                        # Next stopped poll sees missing state and sends FAIL on main channel.
                        _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180, stop_src=src, stop_at=t_stop)
                        next_res = run_dnpl_alert_check(_FaultingGetRedis(shared), now=t0 + timedelta(seconds=120))
                        assert next_res["alert_channel"] == HEARTBEAT_ENV_VAR
                        assert next_res["fail_ping_delivered"] is True
                    else:
                        assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", "/monitor-error/fail:200"]
                elif case == "normal_recheck":
                    assert ok_res["late_ok_reasserted_fail"] is True
                    assert ok_res["alert_channel"] == HEARTBEAT_ENV_VAR
                    assert ok_res["fail_ping_delivered"] is True
                    assert ok_res["confirmed_delivery"] is True
                    assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", "/poll/fail:200"]
                else:
                    assert ok_res["late_ok_reasserted_fail"] is False
                    assert ok_res["fail_ping_attempted"] is False
                    assert ok_res["alert_channel"] == HEARTBEAT_ENV_VAR
                    assert ok_res["confirmed_delivery"] is True
                    assert hits == ["/poll/fail:200", "/poll:200"]
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_post_ok_damaged_state_and_refused_error_signal_retry(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880425080): validate post-OK state & clear ack on refused error ping."""
    from http.server import ThreadingHTTPServer

    hits: list[str] = []
    ok_hook = {"fn": None}
    error_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            code = 200
            if self.path == "/monitor-error/fail" and error_codes:
                code = error_codes.pop(0)
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _PyFaultRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, fault: str | None = None):
            super().__init__()
            self.data = shared_data
            self._fault = fault
            self._fault_armed = False

        def arm_fault(self):
            self._fault_armed = True

        def get(self, key):
            if self._fault_armed and key == MONITOR_STATE_REDIS_KEY:
                self._fault_armed = False
                if self._fault == "missing":
                    return None
                if self._fault == "exception":
                    raise RuntimeError("post-ok read error")
                if self._fault == "truncated":
                    return "{not-json"
                if self._fault == "empty_obj":
                    return "{}"
                if self._fault == "omit_active":
                    d = json.loads(self.data[key])
                    d.pop("active_outage", None)
                    return json.dumps(d)
                if self._fault == "string_active":
                    d = json.loads(self.data[key])
                    d["active_outage"] = "true"
                    return json.dumps(d)
                if self._fault == "empty_token":
                    d = json.loads(self.data[key])
                    d["state_token"] = ""
                    return json.dumps(d)
            return self.data.get(key)

    class _LuaFaultRedis(_PyFaultRedis):
        def eval(self, script, numkeys, key, payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked, new_outage_id="", new_fp="", new_seen_raw="", new_wins_raw=""):
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        faults = ("missing", "exception", "truncated", "empty_obj", "omit_active", "string_active", "empty_token")
        for backend in ("python", "lua"):
            redis_cls = _PyFaultRedis if backend == "python" else _LuaFaultRedis
            for src in ("kalshi", "polymarket"):
                for fault in faults:
                    for err_code in (200, 503):
                        hits.clear()
                        error_codes[:] = [err_code]
                        reset_dnpl_alert_monitor_fallback_state()
                        shared: dict[str, str] = {}
                        warm = redis_cls(shared)
                        for idx, offset_s in enumerate((-180, -120, -60)):
                            ts = t0 + timedelta(seconds=offset_s)
                            _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                            run_dnpl_alert_check(warm, now=ts)

                        hits.clear()
                        _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                        assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                        t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                        t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                        _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                        ok_cli = redis_cls(shared, fault=fault)

                        def _during_ok(_src=src, _shared=shared, _t0=t0, _t_stop=t_stop, _ok_cli=ok_cli):
                            _seed(_shared, _t0, _t0 + timedelta(seconds=60), _t0 + timedelta(seconds=59), 180, stop_src=_src, stop_at=_t_stop)
                            stop_res = run_dnpl_alert_check(redis_cls(_shared), now=_t_stop)
                            assert stop_res["fail_ping_delivered"] is True
                            _ok_cli.arm_fault()

                        ok_hook["fn"] = _during_ok
                        ok_res = run_dnpl_alert_check(ok_cli, now=t_ok)
                        assert ok_res["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, (backend, src, fault, err_code)
                        assert ok_res["fail_ping_attempted"] is True
                        assert ok_res["fail_ping_delivered"] is (err_code == 200)
                        assert ok_res["confirmed_delivery"] is False
                        assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", f"/monitor-error/fail:{err_code}"]
                        # Old ack bit must be cleared on the intact sibling outage so +120.020 retries /fail.
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is False

                        # +120.020: stop persists -> retries primary /fail and acknowledges.
                        t_120 = t0 + timedelta(seconds=120, milliseconds=20)
                        _seed(shared, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), t0 + timedelta(seconds=119), 200, stop_src=src, stop_at=t_stop)
                        r120 = run_dnpl_alert_check(redis_cls(shared), now=t_120)
                        assert r120["fail_ping_attempted"] is True
                        assert r120["fail_ping_delivered"] is True
                        assert r120["alert_channel"] == HEARTBEAT_ENV_VAR
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                        # +180.020: deduplicates cleanly.
                        t_180 = t0 + timedelta(seconds=180, milliseconds=20)
                        _seed(shared, t0 + timedelta(seconds=120), t0 + timedelta(seconds=180), t0 + timedelta(seconds=179), 220, stop_src=src, stop_at=t_stop)
                        r180 = run_dnpl_alert_check(redis_cls(shared), now=t_180)
                        assert r180["deduplicated"] is True
                        assert r180["fail_ping_attempted"] is False

                # Control: healthy overlapping writer with valid active_outage=False and non-empty token passes cleanly.
                hits.clear()
                error_codes.clear()
                reset_dnpl_alert_monitor_fallback_state()
                shared = {}
                warm = redis_cls(shared)
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                    run_dnpl_alert_check(warm, now=ts)
                hits.clear()
                _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True
                _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)

                def _healthy_overlap(_shared=shared, _t0=t0):
                    cur = json.loads(_shared[MONITOR_STATE_REDIS_KEY])
                    cur["active_outage"] = False
                    cur["state_token"] = "valid-sibling-healthy-tok"
                    cur["state_updated_at"] = (_t0 + timedelta(seconds=60, milliseconds=15)).isoformat()
                    cur["state_updated_at_ms"] = int(round((_t0 + timedelta(seconds=60, milliseconds=15)).timestamp() * 1000))
                    _shared[MONITOR_STATE_REDIS_KEY] = json.dumps(cur)

                ok_hook["fn"] = _healthy_overlap
                ctrl = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=60, milliseconds=10))
                assert ctrl["ok_ping_sent"] is True
                assert ctrl["fail_ping_attempted"] is False
                assert ctrl["alert_channel"] == HEARTBEAT_ENV_VAR
                assert ctrl["confirmed_delivery"] is True
                assert hits == ["/poll/fail:200", "/poll:200"]
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_post_ok_sustained_read_fault_and_refused_error_retries_on_resume(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880511173): fault spanning both GETs + 503 error ping."""
    from http.server import ThreadingHTTPServer

    hits: list[str] = []
    ok_hook = {"fn": None}
    error_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            code = 200
            if self.path == "/monitor-error/fail" and error_codes:
                code = error_codes.pop(0)
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _PySustainedFaultRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, fault: str | None = None, remaining: int = 0):
            super().__init__()
            self.data = shared_data
            self._fault = fault
            self._remaining = remaining

        def arm_fault(self, count: int = 2):
            self._remaining = count

        def get(self, key):
            if self._remaining > 0 and key == MONITOR_STATE_REDIS_KEY:
                self._remaining -= 1
                if self._fault == "exception":
                    raise TimeoutError("transient read timeout")
                if self._fault == "missing":
                    return None
                if self._fault == "truncated":
                    return "{not-json"
            return self.data.get(key)

    class _LuaSustainedFaultRedis(_PySustainedFaultRedis):
        def eval(self, script, numkeys, key, *args):
            if script == _UNCERTAIN_OK_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("marker_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        for backend in ("python", "lua"):
            redis_cls = _PySustainedFaultRedis if backend == "python" else _LuaSustainedFaultRedis
            for src in ("kalshi", "polymarket"):
                for fault in ("exception", "missing", "truncated"):
                    for scenario in ("retry_at_120", "clean_recovery_records_unacked"):
                        hits.clear()
                        error_codes[:] = [503]
                        reset_dnpl_alert_monitor_fallback_state()
                        shared: dict[str, str] = {}
                        warm = redis_cls(shared)
                        for idx, offset_s in enumerate((-180, -120, -60)):
                            ts = t0 + timedelta(seconds=offset_s)
                            _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                            run_dnpl_alert_check(warm, now=ts)

                        hits.clear()
                        _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                        assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                        t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                        t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                        _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                        ok_cli = redis_cls(shared, fault=fault)

                        def _during_ok(_src=src, _shared=shared, _t0=t0, _t_stop=t_stop, _ok_cli=ok_cli):
                            _seed(_shared, _t0, _t0 + timedelta(seconds=60), _t0 + timedelta(seconds=59), 180, stop_src=_src, stop_at=_t_stop)
                            stop_res = run_dnpl_alert_check(redis_cls(_shared), now=_t_stop)
                            assert stop_res["fail_ping_delivered"] is True
                            # Fault spans BOTH the post-OK re-check GET and _clear_active_outage_ack's GET.
                            _ok_cli.arm_fault(count=2)

                        ok_hook["fn"] = _during_ok
                        ok_res = run_dnpl_alert_check(ok_cli, now=t_ok)
                        assert ok_res["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, (backend, src, fault, scenario)
                        assert ok_res["fail_ping_attempted"] is True
                        assert ok_res["fail_ping_delivered"] is False
                        assert ok_res["confirmed_delivery"] is False
                        assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", "/monitor-error/fail:503"]
                        marker = json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])
                        assert marker["active"] is True

                        if scenario == "retry_at_120":
                            # Reads and receivers restored before +120.020: must retry FAIL and clear marker.
                            t_120 = t0 + timedelta(seconds=120, milliseconds=20)
                            _seed(shared, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), t0 + timedelta(seconds=119), 200, stop_src=src, stop_at=t_stop)
                            r120 = run_dnpl_alert_check(redis_cls(shared), now=t_120)
                            assert r120["fail_ping_attempted"] is True, (backend, src, fault)
                            assert r120["fail_ping_delivered"] is True
                            assert r120["alert_channel"] == HEARTBEAT_ENV_VAR
                            assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                            assert (
                                MONITOR_UNCERTAIN_OK_REDIS_KEY not in shared
                                or json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["active"] is False
                            )

                            # +180.020: deduplicates cleanly.
                            t_180 = t0 + timedelta(seconds=180, milliseconds=20)
                            _seed(shared, t0 + timedelta(seconds=120), t0 + timedelta(seconds=180), t0 + timedelta(seconds=179), 220, stop_src=src, stop_at=t_stop)
                            r180 = run_dnpl_alert_check(redis_cls(shared), now=t_180)
                            assert r180["deduplicated"] is True
                            assert r180["fail_ping_attempted"] is False
                        else:
                            # Clean recovery right after uncertain OK records unacked_fail_delivery and clears marker.
                            t_122 = t0 + timedelta(seconds=122)
                            _seed(shared, t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 220)
                            rec = run_dnpl_alert_check(redis_cls(shared), now=t_122)
                            assert rec["status"] == "ok", (backend, src, fault)
                            assert rec["ok_ping_sent"] is True
                            assert rec["unacked_fail_delivery"] is not None
                            assert rec["unacked_fail_delivery"]["fail_acknowledged"] is False
                            assert (
                                MONITOR_UNCERTAIN_OK_REDIS_KEY not in shared
                                or json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["active"] is False
                            )
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_uncertain_ok_stale_cleanup_and_failed_marker_write(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880584408): marker CAS cleanup + local fallback on failed SET."""
    from http.server import ThreadingHTTPServer

    assert "cur.marker_id" in _UNCERTAIN_OK_ATOMIC_CLEAR_LUA
    assert "redis.call('DEL', KEYS[1])" in _UNCERTAIN_OK_ATOMIC_CLEAR_LUA

    hits: list[str] = []
    ok_hook = {"fn": None}
    error_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            code = 200
            if self.path == "/monitor-error/fail" and error_codes:
                code = error_codes.pop(0)
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _PyMarkerRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str], *, before_marker_clear=None):
            super().__init__()
            self.data = shared_data
            self._fault_gets = 0
            self._fail_marker_set = False
            self._before_marker_clear = before_marker_clear

        def arm_fault(self, gets: int = 2, *, fail_marker_set: bool = False):
            self._fault_gets = gets
            self._fail_marker_set = fail_marker_set

        def get(self, key):
            if self._fault_gets > 0 and key == MONITOR_STATE_REDIS_KEY:
                self._fault_gets -= 1
                raise TimeoutError("transient read timeout")
            return self.data.get(key)

        def set(self, key, value, ex=None):
            if key == MONITOR_UNCERTAIN_OK_REDIS_KEY:
                if self._fail_marker_set:
                    self._fail_marker_set = False
                    raise TimeoutError("marker write timeout")
                if self._before_marker_clear is not None and json.loads(value).get("active") is False:
                    fn = self._before_marker_clear
                    self._before_marker_clear = None
                    fn()
            super().set(key, value, ex=ex)

    class _LuaMarkerRedis(_PyMarkerRedis):
        def eval(self, script, numkeys, key, *args):
            if script == _UNCERTAIN_OK_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                if self._before_marker_clear is not None:
                    fn = self._before_marker_clear
                    self._before_marker_clear = None
                    fn()
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("marker_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        # Half 1: stale cleanup from A must never erase newer marker M2 written by B.
        for backend in ("python", "lua"):
            redis_cls = _PyMarkerRedis if backend == "python" else _LuaMarkerRedis
            for src in ("kalshi", "polymarket"):
                hits.clear()
                error_codes[:] = [200, 503]
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                warm = redis_cls(shared)
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                    run_dnpl_alert_check(warm, now=ts)

                # At T: clean OK + 1 read timeout during post-OK recheck creates marker M1.
                _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160)
                t_cli = redis_cls(shared)
                ok_hook["fn"] = lambda _c=t_cli: _c.arm_fault(gets=1)
                t_res = run_dnpl_alert_check(t_cli, now=t0)
                assert t_res["confirmed_delivery"] is False
                m1_id = json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["marker_id"]

                # Clean A at +60 verifies OK and pauses right before clearing M1.
                a_pause = threading.Event()
                rel_a = threading.Event()
                a_cli = redis_cls(shared, before_marker_clear=lambda: (a_pause.set(), rel_a.wait(timeout=5.0)))
                _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=50), 180)
                a_res: dict = {}
                t_a = threading.Thread(target=lambda: a_res.update(run_dnpl_alert_check(a_cli, now=t0 + timedelta(seconds=60))))
                t_a.start()
                assert a_pause.wait(timeout=5.0)

                # While A is paused before DELETE: stop accepted at +60.015 (clears M1), late OK B at +60.010 writes M2 (503 side channel).
                hits.clear()
                t_b = t0 + timedelta(seconds=60, milliseconds=10)
                t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                b_cli = redis_cls(shared)

                def _during_b_ok(_src=src, _shared=shared, _t0=t0, _t_stop=t_stop, _b_cli=b_cli):
                    _seed(_shared, _t0, _t0 + timedelta(seconds=60), _t0 + timedelta(seconds=59), 180, stop_src=_src, stop_at=_t_stop)
                    stop_res = run_dnpl_alert_check(redis_cls(_shared), now=_t_stop)
                    assert stop_res["fail_ping_delivered"] is True
                    _b_cli.arm_fault(gets=2)

                ok_hook["fn"] = _during_b_ok
                b_res = run_dnpl_alert_check(b_cli, now=t_b)
                assert b_res["confirmed_delivery"] is False
                m2 = json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])
                assert m2["active"] is True
                m2_id = m2["marker_id"]
                assert m2_id != m1_id

                # Resume A's delayed cleanup -> M2 must remain intact.
                rel_a.set()
                t_a.join(timeout=5.0)
                assert json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["marker_id"] == m2_id
                assert json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["active"] is True

                # +120.020 retries FAIL on main channel; +180.020 deduplicates.
                hits.clear()
                _seed(shared, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), t0 + timedelta(seconds=119), 200, stop_src=src, stop_at=t_stop)
                r120 = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=120, milliseconds=20))
                assert r120["fail_ping_attempted"] is True, (backend, src)
                assert r120["fail_ping_delivered"] is True
                assert hits == ["/poll/fail:200"]

                _seed(shared, t0 + timedelta(seconds=120), t0 + timedelta(seconds=180), t0 + timedelta(seconds=179), 220, stop_src=src, stop_at=t_stop)
                r180 = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=180, milliseconds=20))
                assert r180["deduplicated"] is True
                assert r180["fail_ping_attempted"] is False

        # Half 2: cache interruption spanning both GETs AND marker SET (same process retries via local fallback).
        for backend in ("python", "lua"):
            redis_cls = _PyMarkerRedis if backend == "python" else _LuaMarkerRedis
            for src in ("kalshi", "polymarket"):
                for scenario in ("retry_at_120", "clean_recovery_records_unacked"):
                    hits.clear()
                    error_codes[:] = [503]
                    reset_dnpl_alert_monitor_fallback_state()
                    shared = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = t0 + timedelta(seconds=offset_s)
                        _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                        run_dnpl_alert_check(warm, now=ts)

                    hits.clear()
                    _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                    assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                    t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                    t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                    _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                    ok_cli = redis_cls(shared)

                    def _during_full_fault(_src=src, _shared=shared, _t0=t0, _t_stop=t_stop, _ok_cli=ok_cli):
                        _seed(_shared, _t0, _t0 + timedelta(seconds=60), _t0 + timedelta(seconds=59), 180, stop_src=_src, stop_at=_t_stop)
                        stop_res = run_dnpl_alert_check(redis_cls(_shared), now=_t_stop)
                        assert stop_res["fail_ping_delivered"] is True
                        _ok_cli.arm_fault(gets=2, fail_marker_set=True)

                    ok_hook["fn"] = _during_full_fault
                    ok_res = run_dnpl_alert_check(ok_cli, now=t_ok)
                    assert ok_res["confirmed_delivery"] is False
                    assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", "/monitor-error/fail:503"]
                    assert MONITOR_UNCERTAIN_OK_REDIS_KEY not in shared

                    if scenario == "retry_at_120":
                        _seed(shared, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), t0 + timedelta(seconds=119), 200, stop_src=src, stop_at=t_stop)
                        r120 = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=120, milliseconds=20))
                        assert r120["fail_ping_attempted"] is True, (backend, src)
                        assert r120["fail_ping_delivered"] is True
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                        _seed(shared, t0 + timedelta(seconds=120), t0 + timedelta(seconds=180), t0 + timedelta(seconds=179), 220, stop_src=src, stop_at=t_stop)
                        r180 = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=180, milliseconds=20))
                        assert r180["deduplicated"] is True
                        assert r180["fail_ping_attempted"] is False
                    else:
                        _seed(shared, t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 220)
                        rec = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=122))
                        assert rec["status"] == "ok", (backend, src)
                        assert rec["ok_ping_sent"] is True
                        assert rec["unacked_fail_delivery"] is not None
                        assert rec["unacked_fail_delivery"]["fail_acknowledged"] is False
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_valid_post_ok_read_with_failed_ack_clear_marks_uncertain_ok(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880778700): mark uncertain_ok when valid-read ack clear fails."""
    from http.server import ThreadingHTTPServer

    hits: list[str] = []
    ok_hook = {"fn": None}
    fail_codes: list[int] = []
    error_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            code = 200
            if self.path == "/poll/fail" and fail_codes:
                code = fail_codes.pop(0)
            elif self.path == "/monitor-error/fail" and error_codes:
                code = error_codes.pop(0)
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _PyAckClearFailRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data
            self._fail_state_write = False

        def arm_ack_clear_timeout(self) -> None:
            self._fail_state_write = True

        def get(self, key):
            return self.data.get(key)

        def set(self, key, value, ex=None):
            if key == MONITOR_STATE_REDIS_KEY and self._fail_state_write:
                self._fail_state_write = False
                raise TimeoutError("ack-clear set timeout")
            super().set(key, value, ex=ex)

    class _LuaAckClearFailRedis(_PyAckClearFailRedis):
        def eval(self, script, numkeys, key, *args):
            if script == _UNCERTAIN_OK_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("marker_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            if key == MONITOR_STATE_REDIS_KEY and self._fail_state_write:
                self._fail_state_write = False
                raise TimeoutError("ack-clear eval timeout")
            payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        for backend in ("python", "lua"):
            redis_cls = _PyAckClearFailRedis if backend == "python" else _LuaAckClearFailRedis
            for src in ("kalshi", "polymarket"):
                for mode in ("fresh_client", "sibling_client", "clean_recovery"):
                    hits.clear()
                    fail_codes.clear()
                    error_codes.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = t0 + timedelta(seconds=offset_s)
                        _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                        run_dnpl_alert_check(warm, now=ts)

                    # Accept FAIL at T.
                    hits.clear()
                    _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                    assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                    t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                    t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                    _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                    ok_cli = redis_cls(shared)
                    sibling_holder: dict[str, object] = {}

                    def _during_ok(
                        _src=src,
                        _shared=shared,
                        _t0=t0,
                        _t_stop=t_stop,
                        _ok_cli=ok_cli,
                        _sibling_holder=sibling_holder,
                    ):
                        _seed(
                            _shared,
                            _t0,
                            _t0 + timedelta(seconds=60),
                            _t0 + timedelta(seconds=59),
                            180,
                            stop_src=_src,
                            stop_at=_t_stop,
                        )
                        sib = redis_cls(_shared)
                        _sibling_holder["cli"] = sib
                        stop_res = run_dnpl_alert_check(sib, now=_t_stop)
                        assert stop_res["fail_ping_delivered"] is True
                        # Valid post-OK read succeeds; compensating /fail returns 503; ack-clear times out; side channel returns 503.
                        fail_codes[:] = [503]
                        error_codes[:] = [503]
                        _ok_cli.arm_ack_clear_timeout()

                    ok_hook["fn"] = _during_ok
                    ok_res = run_dnpl_alert_check(ok_cli, now=t_ok)
                    assert ok_res["late_ok_reasserted_fail"] is True, (backend, src, mode)
                    assert ok_res["fail_ping_attempted"] is True
                    assert ok_res["fail_ping_delivered"] is False
                    assert ok_res["confirmed_delivery"] is False
                    assert ok_res["alert_channel"] == UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
                    assert hits == [
                        "/poll/fail:200",
                        "/poll/fail:200",
                        "/poll:200",
                        "/poll/fail:503",
                        "/monitor-error/fail:503",
                    ]
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["active_outage"] is True
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                    marker = json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])
                    assert marker["active"] is True

                    if mode in ("fresh_client", "sibling_client"):
                        hits.clear()
                        _seed(
                            shared,
                            t0 + timedelta(seconds=60),
                            t0 + timedelta(seconds=120),
                            t0 + timedelta(seconds=119),
                            200,
                            stop_src=src,
                            stop_at=t_stop,
                        )
                        next_cli = redis_cls(shared) if mode == "fresh_client" else sibling_holder["cli"]
                        r120 = run_dnpl_alert_check(next_cli, now=t0 + timedelta(seconds=120, milliseconds=20))
                        assert r120["fail_ping_attempted"] is True, (backend, src, mode)
                        assert r120["fail_ping_delivered"] is True
                        assert r120["alert_channel"] == HEARTBEAT_ENV_VAR
                        assert hits == ["/poll/fail:200"]
                        assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True
                        assert (
                            MONITOR_UNCERTAIN_OK_REDIS_KEY not in shared
                            or json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["active"] is False
                        )

                        _seed(
                            shared,
                            t0 + timedelta(seconds=120),
                            t0 + timedelta(seconds=180),
                            t0 + timedelta(seconds=179),
                            220,
                            stop_src=src,
                            stop_at=t_stop,
                        )
                        r180 = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=180, milliseconds=20))
                        assert r180["deduplicated"] is True
                        assert r180["fail_ping_attempted"] is False
                    else:
                        _seed(shared, t0 + timedelta(seconds=61), t0 + timedelta(seconds=121), t0 + timedelta(seconds=121), 220)
                        rec = run_dnpl_alert_check(redis_cls(shared), now=t0 + timedelta(seconds=122))
                        assert rec["status"] == "ok", (backend, src)
                        assert rec["ok_ping_sent"] is True
                        assert rec["unacked_fail_delivery"] is not None
                        assert rec["unacked_fail_delivery"]["fail_acknowledged"] is False
                        assert (
                            MONITOR_UNCERTAIN_OK_REDIS_KEY not in shared
                            or json.loads(shared[MONITOR_UNCERTAIN_OK_REDIS_KEY])["active"] is False
                        )
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_same_worker_retries_after_valid_ack_clear_advances_epoch(monkeypatch):
    """Checker FAIL (PR #16280 comment 7880855042): B retries at +120 after A's valid ack-clear bumps epoch at equal ts."""
    from http.server import ThreadingHTTPServer

    hits: list[str] = []
    ok_hook = {"fn": None}
    fail_codes: list[int] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/poll" and ok_hook["fn"] is not None:
                fn = ok_hook["fn"]
                ok_hook["fn"] = None
                fn()
            code = 200
            if self.path == "/poll/fail" and fail_codes:
                code = fail_codes.pop(0)
            hits.append(f"{self.path}:{code}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"err")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, f"http://127.0.0.1:{port}/monitor-error")

    def _rcpt(source: str, w_start: datetime, w_end: datetime, *, errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 25,
            "committed": 20,
            "preview_errors": errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
        }

    def _seed(
        store: dict[str, str],
        w_start: datetime,
        w_end: datetime,
        pub_at: datetime,
        count: int,
        *,
        err_src: str | None = None,
        stop_src: str | None = None,
        stop_at: datetime | None = None,
    ) -> None:
        for idx, src in enumerate(("kalshi", "polymarket")):
            stopped = src == stop_src and stop_at is not None
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
                "bound": not stopped,
                "authority_state": "stopped" if stopped else "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": pub_at.isoformat(),
                "dyno": "worker-ws.1",
            })
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _rcpt(src, w_start, w_end, errors=1 if src == err_src else 0)
            )
            hkey = f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"
            if stopped:
                store[hkey] = json.dumps({
                    "source": src,
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": stop_at.isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
            else:
                store.pop(hkey, None)

    class _PySharedRedis(_FakeRedis):
        def __init__(self, shared_data: dict[str, str]):
            super().__init__()
            self.data = shared_data

        def get(self, key):
            return self.data.get(key)

    class _LuaSharedRedis(_PySharedRedis):
        def eval(self, script, numkeys, key, *args):
            if script == _UNCERTAIN_OK_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("marker_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    try:
        t0 = T0.replace(microsecond=0)
        for backend in ("python", "lua"):
            redis_cls = _PySharedRedis if backend == "python" else _LuaSharedRedis
            for src in ("kalshi", "polymarket"):
                for recovery_s in (180, 240):
                    hits.clear()
                    fail_codes.clear()
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    warm = redis_cls(shared)
                    for idx, offset_s in enumerate((-180, -120, -60)):
                        ts = t0 + timedelta(seconds=offset_s)
                        _seed(shared, ts - timedelta(seconds=60), ts, ts - timedelta(seconds=10), 100 + idx * 20)
                        run_dnpl_alert_check(warm, now=ts)

                    # Accept FAIL at T0.
                    hits.clear()
                    _seed(shared, t0 - timedelta(seconds=60), t0, t0 - timedelta(seconds=10), 160, err_src=src)
                    assert run_dnpl_alert_check(redis_cls(shared), now=t0)["fail_ping_delivered"] is True

                    t_ok = t0 + timedelta(seconds=60, milliseconds=10)
                    t_stop = t0 + timedelta(seconds=60, milliseconds=15)
                    _seed(shared, t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=59), 180)
                    a_cli = redis_cls(shared)
                    b_holder: dict[str, object] = {}

                    def _during_ok(
                        _src=src,
                        _shared=shared,
                        _t0=t0,
                        _t_stop=t_stop,
                        _b_holder=b_holder,
                    ):
                        _seed(
                            _shared,
                            _t0,
                            _t0 + timedelta(seconds=60),
                            _t0 + timedelta(seconds=59),
                            180,
                            stop_src=_src,
                            stop_at=_t_stop,
                        )
                        b_cli = redis_cls(_shared)
                        _b_holder["cli"] = b_cli
                        stop_res = run_dnpl_alert_check(b_cli, now=_t_stop)
                        assert stop_res["fail_ping_delivered"] is True
                        # Only the corrective FAIL returns 503; all cache ops succeed.
                        fail_codes[:] = [503]

                    ok_hook["fn"] = _during_ok
                    ok_res = run_dnpl_alert_check(a_cli, now=t_ok)
                    assert ok_res["late_ok_reasserted_fail"] is True, (backend, src, recovery_s)
                    assert ok_res["fail_ping_delivered"] is False
                    assert ok_res["confirmed_delivery"] is False
                    assert hits == ["/poll/fail:200", "/poll/fail:200", "/poll:200", "/poll/fail:503"]

                    after_clear = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert after_clear["active_outage"] is True
                    assert after_clear["fail_acknowledged"] is False
                    assert after_clear["fail_retry_epoch"] >= 1
                    assert after_clear["state_updated_at"] == t_stop.isoformat()

                    # Poll at +120.020 using B's SAME client (whose local fallback has the older epoch at equal ts).
                    hits.clear()
                    b_cli = b_holder["cli"]
                    _seed(
                        shared,
                        t0 + timedelta(seconds=60),
                        t0 + timedelta(seconds=120),
                        t0 + timedelta(seconds=119),
                        200,
                        stop_src=src,
                        stop_at=t_stop,
                    )
                    r120 = run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=120, milliseconds=20))
                    assert r120["superseded"] is False, (backend, src, recovery_s)
                    assert r120["fail_ping_attempted"] is True
                    assert r120["fail_ping_delivered"] is True
                    assert r120["alert_channel"] == HEARTBEAT_ENV_VAR
                    assert hits == ["/poll/fail:200"]
                    assert json.loads(shared[MONITOR_STATE_REDIS_KEY])["fail_acknowledged"] is True

                    if recovery_s == 180:
                        hits.clear()
                        _seed(
                            shared,
                            t0 + timedelta(seconds=121),
                            t0 + timedelta(seconds=180),
                            t0 + timedelta(seconds=180),
                            220,
                        )
                        rec = run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=180, milliseconds=20))
                        assert rec["status"] == "ok", (backend, src, recovery_s)
                        assert rec["ok_ping_sent"] is True
                        assert hits == ["/poll:200"]
                    else:
                        hits.clear()
                        _seed(
                            shared,
                            t0 + timedelta(seconds=120),
                            t0 + timedelta(seconds=180),
                            t0 + timedelta(seconds=179),
                            220,
                            stop_src=src,
                            stop_at=t_stop,
                        )
                        r180 = run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=180, milliseconds=20))
                        assert r180["deduplicated"] is True
                        assert r180["fail_ping_attempted"] is False

                        hits.clear()
                        _seed(
                            shared,
                            t0 + timedelta(seconds=181),
                            t0 + timedelta(seconds=240),
                            t0 + timedelta(seconds=240),
                            240,
                        )
                        rec = run_dnpl_alert_check(b_cli, now=t0 + timedelta(seconds=240, milliseconds=20))
                        assert rec["status"] == "ok", (backend, src, recovery_s)
                        assert rec["ok_ping_sent"] is True
                        assert hits == ["/poll:200"]
    finally:
        ok_hook["fn"] = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_receipt_writer_preserves_committed_only_fallback_on_equal_window():
    """Coordinator CHANGES (PR #16280 comment 7880929298): equal-window writer keeps committed_only_fallback."""
    assert "local old_pub = tonumber(cur.published)" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "local old_com = tonumber(cur.committed) or 0" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "local old_committed_only = (old_pub == 0 and (old_com > 0 or old_ref > 0))" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "local old_fail = (old_err > 0 or old_ref > 0 or old_committed_only) and 1 or 0" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA

    def _mk_receipt(
        source: str,
        w_end: datetime,
        emitted_at_ms: int,
        *,
        published: int | None,
        committed: int,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        w_start = w_end - timedelta(seconds=60)
        doc: dict = {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": 60.0,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": datetime.fromtimestamp(emitted_at_ms / 1000.0, tz=timezone.utc).isoformat(),
            "emitted_at_ms": emitted_at_ms,
            "dyno": "worker-ws.1",
        }
        if published is not None:
            doc["published"] = published
        return doc

    end_ts = T0
    end_ms = int(round(end_ts.timestamp() * 1000))
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=0, committed=10)) == 1
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=0, committed=0)) == 0
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=20, committed=10)) == 0
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=20, committed=10, preview_errors=1)) == 1
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=20, committed=10, authority_refused=1)) == 1
    assert _snapshot_fail_flag(_mk_receipt("kalshi", end_ts, end_ms + 100, published=None, committed=10)) == 0

    def _lua_mirror_should_replace(existing_raw: str | None, candidate: dict) -> bool:
        if existing_raw is None:
            return True
        cur = json.loads(existing_raw)
        if not isinstance(cur, dict):
            return True
        new_end = int(candidate.get("window_end_ms") or 0)
        new_emit = int(candidate.get("emitted_at_ms") or 0)
        new_fail = _snapshot_fail_flag(candidate)
        old_end = int(cur.get("window_end_ms") or 0)
        old_emit = int(cur.get("emitted_at_ms") or 0)
        old_err = int(cur.get("preview_errors") or 0) if cur.get("preview_errors") is not None else 0
        old_ref = int(cur.get("authority_refused") or 0) if cur.get("authority_refused") is not None else 0
        old_pub = int(cur["published"]) if isinstance(cur.get("published"), (int, float)) and not isinstance(cur.get("published"), bool) else None
        old_com = int(cur.get("committed") or 0)
        old_committed_only = old_pub == 0 and old_com > 0
        old_fail = 1 if (old_err > 0 or old_ref > 0 or old_committed_only) else 0
        if new_end < old_end:
            return False
        if new_end == old_end:
            if old_fail == 1 and new_fail == 0:
                return False
            if new_fail == old_fail and new_emit < old_emit:
                return False
        return True

    def _apply_pair(impl: str, first: dict, second: dict) -> dict:
        raw: str | None = json.dumps(first)
        fn = should_replace_preview_receipt if impl == "python" else _lua_mirror_should_replace
        if fn(raw, second):
            raw = json.dumps(second)
        return json.loads(raw)

    def _eval_with_receipt(src: str, receipt: dict, now_ts: datetime) -> dict:
        other = "polymarket" if src == "kalshi" else "kalshi"
        other_end = datetime.fromisoformat(receipt["window_end"])
        receipts = {
            src: receipt,
            other: _mk_receipt(other, other_end, int(round(other_end.timestamp() * 1000)) + 50, published=20, committed=10),
        }
        return evaluate_dnpl_alert(_health(now_ts), receipts, {}, now=now_ts)

    for impl in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            clean_g = _mk_receipt(src, end_ts, end_ms + 200, published=20, committed=10)
            fail_f = _mk_receipt(src, end_ts, end_ms + 100, published=0, committed=10)
            # Both write orders preserve F and evaluate committed_only_fallback.
            for first, second in ((fail_f, clean_g), (clean_g, fail_f)):
                survivor = _apply_pair(impl, first, second)
                assert survivor["published"] == 0 and survivor["committed"] == 10, (impl, src)
                ev = _eval_with_receipt(src, survivor, end_ts + timedelta(seconds=5))
                assert ev["status"] == "alert", (impl, src, ev)
                assert ev["category"] == "committed_only_fallback", (impl, src, ev)

            # Controls: preview_errors=1 and authority_refused=1 survive clean_g in both orders.
            for field, expected_cat in (("preview_errors", "preview_errors"), ("authority_refused", "authority_refused")):
                ctrl = _mk_receipt(src, end_ts, end_ms + 100, published=20, committed=10, **{field: 1})
                for first, second in ((ctrl, clean_g), (clean_g, ctrl)):
                    survivor = _apply_pair(impl, first, second)
                    assert survivor[field] == 1, (impl, src, field)
                    ev = _eval_with_receipt(src, survivor, end_ts + timedelta(seconds=5))
                    assert ev["status"] == "alert", (impl, src, field, ev)
                    assert ev["category"] == expected_cat, (impl, src, field, ev)

            # Quiet 0/0 is replaced by later clean_g on the same window, and quiet 0/0 alone evaluates ok.
            quiet = _mk_receipt(src, end_ts, end_ms + 100, published=0, committed=0)
            assert _apply_pair(impl, quiet, clean_g)["published"] == 20
            ev_quiet = _eval_with_receipt(src, quiet, end_ts + timedelta(seconds=5))
            assert ev_quiet["status"] == "ok", (impl, src, ev_quiet)

            # Genuinely later clean window replaces committed_only_fallback F and evaluates ok.
            later_ts = end_ts + timedelta(seconds=60)
            later_clean = _mk_receipt(src, later_ts, int(round(later_ts.timestamp() * 1000)) + 100, published=20, committed=10)
            survivor = _apply_pair(impl, fail_f, later_clean)
            assert survivor["window_end_ms"] == later_clean["window_end_ms"]
            ev_later = _eval_with_receipt(src, survivor, later_ts + timedelta(seconds=5))
            assert ev_later["status"] == "ok", (impl, src, ev_later)


def test_shutdown_partial_receipt_does_not_erase_preceding_failed_minute():
    """Checker FAIL (PR #16280 comment 7881129756): close() partial slice must not hide a failed completed minute."""
    from types import SimpleNamespace

    assert "local new_partial = tonumber(ARGV[6]) or 0" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "local old_partial = (cur.partial == true) and 1 or 0" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "if old_fail == 1 and new_fail == 0 and new_partial == 1 then" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA

    def _lua_mirror_should_replace(existing_raw: str | None, candidate: dict) -> bool:
        if existing_raw is None:
            return True
        cur = json.loads(existing_raw)
        if not isinstance(cur, dict):
            return True
        new_end = int(candidate.get("window_end_ms") or 0)
        new_emit = int(candidate.get("emitted_at_ms") or 0)
        new_fail = _snapshot_fail_flag(candidate)
        new_partial = 1 if candidate.get("partial") is True else 0
        old_end = int(cur.get("window_end_ms") or 0)
        old_emit = int(cur.get("emitted_at_ms") or 0)
        old_err = int(cur.get("preview_errors") or 0) if cur.get("preview_errors") is not None else 0
        old_ref = int(cur.get("authority_refused") or 0) if cur.get("authority_refused") is not None else 0
        old_pub = (
            int(cur["published"])
            if isinstance(cur.get("published"), (int, float)) and not isinstance(cur.get("published"), bool)
            else None
        )
        old_com = int(cur.get("committed") or 0)
        old_committed_only = old_pub == 0 and old_com > 0
        old_fail = 1 if (old_err > 0 or old_ref > 0 or old_committed_only) else 0
        old_partial = 1 if cur.get("partial") is True else 0
        if new_end < old_end:
            return (
                old_partial == 1
                and old_fail == 0
                and new_fail == 1
                and (old_end - new_end) < 60000
            )
        if old_fail == 1 and new_fail == 0 and new_partial == 1:
            return False
        if new_end == old_end:
            if old_fail == 1 and new_fail == 0:
                return False
            if new_fail == old_fail and new_emit < old_emit:
                return False
        return True

    def _write_snap(store: dict[str, str], impl: str, snap: dict) -> None:
        key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
        existing = store.get(key)
        fn = should_replace_preview_receipt if impl == "python" else _lua_mirror_should_replace
        if fn(existing, snap):
            store[key] = json.dumps(snap)

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=2)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _clean_receipt_dict(source: str, w_end: datetime, *, partial: bool = False) -> dict:
        w_start = w_end - timedelta(seconds=60)
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": 60.0,
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 100,
            "dyno": "worker-ws.1",
            "partial": partial,
        }

    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()

    for impl in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            other = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, expected_cat in (
                ("committed_only", "committed_only_fallback"),
                ("preview_errors", "preview_errors"),
                ("authority_refused", "authority_refused"),
            ):
                for tail_s in (0.5, 1.0, 4.0):
                    for order in ("roll_then_close", "close_then_roll"):
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _FakeRedis()
                        # Warm baseline on clean completed minutes (-180, -120, -60).
                        for idx, offset_s in enumerate((-180, -120, -60)):
                            ts = t0 + timedelta(seconds=offset_s)
                            _seed_live(cli.data, ts, 100 + idx * 20)
                            for s in ("kalshi", "polymarket"):
                                _write_snap(cli.data, impl, _clean_receipt_dict(s, ts))
                            w = run_dnpl_alert_check(
                                cli,
                                now=ts,
                                ping_ok=lambda _e: True,
                                ping_fail=lambda _e: True,
                            )
                            if offset_s == -60:
                                assert w["status"] == "ok"

                        # Real PreviewReceipt starting at -60, 10 commits at -20, roll at +0.100, close at +tail_s.
                        clock = {"wall": t0_wall - 60.0}
                        counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
                        emitted: list[dict] = []
                        rcpt = PreviewReceipt(
                            source=src,
                            counters=lambda _c=counters: dict(_c),
                            wall=lambda _clk=clock: _clk["wall"],
                            mono=lambda _clk=clock: _clk["wall"],
                            on_emit=lambda snap, _e=emitted: _e.append(snap),
                        )
                        rcpt.roll()
                        clock["wall"] = t0_wall - 20.0
                        rcpt.committed({i: SimpleNamespace(recv_mono=clock["wall"]) for i in range(10)})
                        if fail_kind == "preview_errors":
                            counters["published"] = 20
                            counters["publish_errors"] = 1
                        elif fail_kind == "authority_refused":
                            counters["published"] = 20
                            counters["authority_refused"] = 1

                        clock["wall"] = t0_wall + 0.100
                        rcpt.roll()
                        clock["wall"] = t0_wall + tail_s
                        rcpt.close()
                        assert len(emitted) == 2
                        roll_snap, close_snap = emitted
                        assert roll_snap["partial"] is False
                        assert close_snap["partial"] is True

                        # Write both snapshots in the chosen order.
                        first_snap, second_snap = (roll_snap, close_snap) if order == "roll_then_close" else (close_snap, roll_snap)
                        _write_snap(cli.data, impl, first_snap)
                        _write_snap(cli.data, impl, second_snap)

                        # Keep the other feed clean with fresh live markers and no stop.
                        t_poll = t0 + timedelta(seconds=5)
                        _seed_live(cli.data, t_poll, 200)
                        _write_snap(cli.data, impl, _clean_receipt_dict(other, t0))

                        pings: list[str] = []
                        res = run_dnpl_alert_check(
                            cli,
                            now=t_poll,
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert res["status"] == "alert", (impl, src, fail_kind, tail_s, order, res)
                        assert res["category"] == expected_cat, (impl, src, fail_kind, tail_s, order, res)
                        assert res["fail_ping_delivered"] is True
                        assert pings == ["fail"]

            # Control 1: failing close() (partial=True) DOES overwrite an older clean receipt and triggers FAIL.
            for fail_kind, expected_cat in (
                ("committed_only", "committed_only_fallback"),
                ("preview_errors", "preview_errors"),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                cli = _FakeRedis()
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _seed_live(cli.data, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        _write_snap(cli.data, impl, _clean_receipt_dict(s, ts))
                    run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                clock = {"wall": t0_wall}
                counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
                emitted = []
                rcpt = PreviewReceipt(
                    source=src,
                    counters=lambda _c=counters: dict(_c),
                    wall=lambda _clk=clock: _clk["wall"],
                    mono=lambda _clk=clock: _clk["wall"],
                    on_emit=lambda snap, _e=emitted: _e.append(snap),
                )
                rcpt.roll()
                clock["wall"] = t0_wall + 5.0
                rcpt.committed({i: SimpleNamespace(recv_mono=clock["wall"]) for i in range(10)})
                if fail_kind == "preview_errors":
                    counters["published"] = 20
                    counters["publish_errors"] = 1
                clock["wall"] = t0_wall + 10.0
                rcpt.close()
                assert len(emitted) == 1 and emitted[0]["partial"] is True
                _write_snap(cli.data, impl, emitted[0])

                t_poll = t0 + timedelta(seconds=12)
                _seed_live(cli.data, t_poll, 200)
                _write_snap(cli.data, impl, _clean_receipt_dict(other, t0))
                res = run_dnpl_alert_check(cli, now=t_poll, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                assert res["status"] == "alert", (impl, src, fail_kind, res)
                assert res["category"] == expected_cat, (impl, src, fail_kind, res)

            # Control 2: genuinely later completed clean minute (partial=False) replaces failing receipt and recovers OK.
            reset_dnpl_alert_monitor_fallback_state()
            cli = _FakeRedis()
            for idx, offset_s in enumerate((-180, -120, -60)):
                ts = t0 + timedelta(seconds=offset_s)
                _seed_live(cli.data, ts, 100 + idx * 20)
                for s in ("kalshi", "polymarket"):
                    _write_snap(cli.data, impl, _clean_receipt_dict(s, ts))
                run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

            fail_snap = {
                **_clean_receipt_dict(src, t0, partial=False),
                "published": 0,
                "committed": 10,
            }
            _write_snap(cli.data, impl, fail_snap)
            _seed_live(cli.data, t0 + timedelta(seconds=5), 180)
            _write_snap(cli.data, impl, _clean_receipt_dict(other, t0))
            assert (
                run_dnpl_alert_check(
                    cli,
                    now=t0 + timedelta(seconds=5),
                    ping_ok=lambda _e: True,
                    ping_fail=lambda _e: True,
                )["status"]
                == "alert"
            )

            # Genuinely later completed clean minute (window strictly after recovery_after=t0+5s) recovers OK.
            t_bridge = t0 + timedelta(seconds=65)
            _seed_live(cli.data, t_bridge, 200)
            _write_snap(cli.data, impl, _clean_receipt_dict(src, t_bridge, partial=False))
            _write_snap(cli.data, impl, _clean_receipt_dict(other, t_bridge, partial=False))
            run_dnpl_alert_check(
                cli,
                now=t_bridge,
                ping_ok=lambda _e: True,
                ping_fail=lambda _e: True,
            )

            t_rec = t0 + timedelta(seconds=120)
            _write_snap(cli.data, impl, _clean_receipt_dict(src, t_rec, partial=False))
            _write_snap(cli.data, impl, _clean_receipt_dict(other, t_rec, partial=False))
            _seed_live(cli.data, t_rec + timedelta(seconds=5), 220)
            rec = run_dnpl_alert_check(
                cli,
                now=t_rec + timedelta(seconds=5),
                ping_ok=lambda _e: True,
                ping_fail=lambda _e: True,
            )
            assert rec["status"] == "ok", (impl, src, rec)
            assert rec["ok_ping_sent"] is True


@pytest.mark.asyncio
async def test_failing_shutdown_slice_survives_busy_snapshot_writer(monkeypatch):
    """Checker FAIL (PR #16280 comment 7881233384): failing close() must survive a pending clean snapshot write."""
    import asyncio
    from types import SimpleNamespace

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=2)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _clean_receipt_dict(source: str, w_end: datetime) -> dict:
        w_start = w_end - timedelta(seconds=60)
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": 60.0,
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 100,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()

    for src in ("kalshi", "polymarket"):
        other = "polymarket" if src == "kalshi" else "kalshi"
        for fail_kind, expected_cat in (
            ("preview_errors", "preview_errors"),
            ("authority_refused", "authority_refused"),
            ("committed_only", "committed_only_fallback"),
        ):
            for mode in ("no_yield", "held_first_write", "inverse_fail_roll_clean_close"):
                reset_dnpl_alert_monitor_fallback_state()
                lock = threading.Lock()
                entered_first = threading.Event()
                release_first = threading.Event()
                eval_calls = {"n": 0}
                cli = _FakeRedis()

                class _EvalRedis:
                    def eval(
                        self,
                        script,
                        numkeys,
                        key,
                        fail_key,
                        payload,
                        ttl_s,
                        new_end,
                        new_emit,
                        new_fail,
                        new_partial=0,
                        failure_id="",
                        fail_ttl_s=1800,
                        _lock=lock,
                        _cli=cli,
                        _entered=entered_first,
                        _release=release_first,
                        _calls=eval_calls,
                        _mode=mode,
                    ):
                        assert script == _PREVIEW_RECEIPT_ATOMIC_SET_LUA
                        assert numkeys == 2
                        with _lock:
                            _calls["n"] += 1
                            is_first = _calls["n"] == 1
                        if is_first and _mode == "held_first_write":
                            _entered.set()
                            _release.wait(timeout=0.3)
                        candidate = json.loads(payload)
                        with _lock:
                            if fail_key and int(new_fail) == 1 and should_replace_preview_receipt_failure(_cli.data.get(fail_key), candidate):
                                fdoc = dict(candidate)
                                if failure_id:
                                    fdoc["failure_id"] = failure_id
                                _cli.data[fail_key] = json.dumps(fdoc)
                            if should_replace_preview_receipt(_cli.data.get(key), candidate):
                                _cli.data[key] = payload
                                return 1
                            return 0

                monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _r=_EvalRedis(): _r)

                # Warm both feeds on clean completed minutes (-180, -120, -60).
                for idx, offset_s in enumerate((-180, -120, -60)):
                    ts = t0 + timedelta(seconds=offset_s)
                    _seed_live(cli.data, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_clean_receipt_dict(s, ts))
                    w = run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    if offset_s == -60:
                        assert w["status"] == "ok"

                # Start real PreviewReceipt with NO on_emit so real _schedule_preview_receipt_snapshot runs.
                clock = {"wall": t0_wall - 60.0}
                counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
                rcpt = PreviewReceipt(
                    source=src,
                    counters=lambda _c=counters: dict(_c),
                    wall=lambda _clk=clock: _clk["wall"],
                    mono=lambda _clk=clock: _clk["wall"],
                )
                rcpt.roll()
                clock["wall"] = t0_wall - 5.0
                counters["published"] = 1

                if mode == "inverse_fail_roll_clean_close":
                    if fail_kind == "preview_errors":
                        counters["publish_errors"] = 1
                    elif fail_kind == "authority_refused":
                        counters["authority_refused"] = 1
                    else:
                        counters["published"] = 0
                        rcpt.committed({1: SimpleNamespace(recv_mono=clock["wall"])})
                    clock["wall"] = t0_wall + 0.100
                    rcpt.roll()
                    clock["wall"] = t0_wall + 0.102
                    rcpt.close()
                else:
                    clock["wall"] = t0_wall + 0.100
                    rcpt.roll()
                    if mode == "held_first_write":
                        assert await asyncio.to_thread(entered_first.wait, 2.0) is True
                    clock["wall"] = t0_wall + 0.101
                    if fail_kind == "preview_errors":
                        counters["published"] = 20
                        counters["publish_errors"] = 1
                    elif fail_kind == "authority_refused":
                        counters["published"] = 20
                        counters["authority_refused"] = 1
                    else:
                        rcpt.committed({1: SimpleNamespace(recv_mono=clock["wall"])})
                    clock["wall"] = t0_wall + 0.102
                    t_close = time.monotonic()
                    rcpt.close()
                    # close() must stay non-blocking while the prior write is pending.
                    assert time.monotonic() - t_close < 0.1
                    if mode == "held_first_write":
                        release_first.set()

                assert rcpt._snapshot_task is not None
                await rcpt._snapshot_task

                # First poll at +5 with clean other feed and fresh bound markers must FAIL.
                t_poll = t0 + timedelta(seconds=5)
                _seed_live(cli.data, t_poll, 200)
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(_clean_receipt_dict(other, t0))
                pings: list[str] = []
                res = run_dnpl_alert_check(
                    cli,
                    now=t_poll,
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert res["status"] == "alert", (src, fail_kind, mode, res)
                assert res["category"] == expected_cat, (src, fail_kind, mode, res)
                assert res["fail_ping_delivered"] is True
                assert pings == ["fail"]


def test_partial_shutdown_receipt_cannot_clear_stop_or_outage():
    """Checker FAIL (PR #16280 comment 7881253946): partial=True close() slice cannot clear stop, outage, or baseline."""
    from types import SimpleNamespace

    def _seed_live(store: dict[str, str], ts: datetime, count: int, *, pub_at: datetime | None = None) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (pub_at if pub_at is not None else ts - timedelta(seconds=2)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _set_src_live(store: dict[str, str], src: str, count: int, pub_at: datetime) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": pub_at.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _receipt_dict(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
        partial: bool = False,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round(max(0.0, (w_end - w_start).total_seconds()), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 100,
            "dyno": "worker-ws.1",
            "partial": partial,
        }

    def _make_partial_close(src: str, start_wall: float, pub_wall: float, close_wall: float) -> dict:
        clock = {"wall": start_wall}
        counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
        emitted: list[dict] = []
        rcpt = PreviewReceipt(
            source=src,
            counters=lambda _c=counters: dict(_c),
            wall=lambda _clk=clock: _clk["wall"],
            mono=lambda _clk=clock: _clk["wall"],
            on_emit=lambda snap, _e=emitted: _e.append(snap),
        )
        rcpt.roll()
        clock["wall"] = pub_wall
        counters["published"] = 1
        clock["wall"] = close_wall
        rcpt.close()
        assert len(emitted) == 1 and emitted[0]["partial"] is True
        return emitted[0]

    def _warm_monitor(cli: _FakeRedis, t0: datetime) -> None:
        for idx, offset_s in enumerate((-240, -180, -120)):
            ts = t0 + timedelta(seconds=offset_s)
            _seed_live(cli.data, ts, 100 + idx * 20)
            for s in ("kalshi", "polymarket"):
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _receipt_dict(s, ts - timedelta(seconds=60), ts)
                )
            w = run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
            if offset_s == -120:
                assert w["status"] == "ok"

    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()

    for src in ("kalshi", "polymarket"):
        other = "polymarket" if src == "kalshi" else "kalshi"

        # 1. Stop supersession: 0.1s partial shutdown slice must not clear stop; completed [6,60] roll does.
        reset_dnpl_alert_monitor_fallback_state()
        cli = _FakeRedis()
        _warm_monitor(cli, t0)
        stop_at = t0 - timedelta(seconds=60, milliseconds=250)
        cli.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": stop_at.isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })
        t_fail = t0 - timedelta(seconds=55)
        _set_src_live(cli.data, src, 150, t0 - timedelta(seconds=61))
        _set_src_live(cli.data, other, 250, t_fail - timedelta(seconds=1))
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _receipt_dict(src, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60), published=10, committed=10)
        )
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
            _receipt_dict(other, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60))
        )
        r_fail = run_dnpl_alert_check(cli, now=t_fail, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_fail["status"] == "alert" and r_fail["fail_ping_delivered"] is True

        # Quiet completed minute ending 0 keeps outage active at +5.
        t_5 = t0 + timedelta(seconds=5)
        _set_src_live(cli.data, src, 150, t0 - timedelta(seconds=61))
        _set_src_live(cli.data, other, 270, t_5 - timedelta(seconds=1))
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _receipt_dict(src, t0 - timedelta(seconds=60), t0, published=0, committed=0)
        )
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
            _receipt_dict(other, t0 - timedelta(seconds=60), t0)
        )
        assert run_dnpl_alert_check(cli, now=t_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "alert"

        # 0.1s partial shutdown slice [+6, +6.10] with 1 publication and bound marker must withhold OK at +65.
        partial_snap = _make_partial_close(src, t0_wall + 6.0, t0_wall + 6.05, t0_wall + 6.10)
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(partial_snap)
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
            _receipt_dict(other, t0, t0 + timedelta(seconds=60))
        )
        t_65 = t0 + timedelta(seconds=65)
        _set_src_live(cli.data, src, 151, t0 + timedelta(seconds=6, milliseconds=50))
        _set_src_live(cli.data, other, 290, t_65 - timedelta(seconds=1))
        r_partial = run_dnpl_alert_check(cli, now=t_65, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_partial["status"] == "alert", (src, r_partial)
        assert r_partial["ok_ping_sent"] is False

        # Completed minute roll [6, 60] (partial=False, published >= 1) clears normally.
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _receipt_dict(src, t0 + timedelta(seconds=6), t0 + timedelta(seconds=60), published=5, committed=5, partial=False)
        )
        r_done = run_dnpl_alert_check(cli, now=t_65, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_done["status"] == "ok", (src, r_done)
        assert r_done["ok_ping_sent"] is True

        # 2. Active-outage clearance (all 3 failure classes x 0.1s and 6.1s partial slices).
        for fail_kind in ("preview_errors", "authority_refused", "committed_only"):
            for start_offset in (6.0, 0.0):
                reset_dnpl_alert_monitor_fallback_state()
                cli = _FakeRedis()
                _warm_monitor(cli, t0)

                t_fail = t0 - timedelta(seconds=55)
                _seed_live(cli.data, t_fail, 180)
                f_kwargs = (
                    {"published": 20, "committed": 10, "preview_errors": 1}
                    if fail_kind == "preview_errors"
                    else {"published": 20, "committed": 10, "authority_refused": 1}
                    if fail_kind == "authority_refused"
                    else {"published": 0, "committed": 10}
                )
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _receipt_dict(src, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60), **f_kwargs)
                )
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                    _receipt_dict(other, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60))
                )
                assert run_dnpl_alert_check(cli, now=t_fail, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "alert"

                # Quiet completed minute ending 0.
                t_5 = t0 + timedelta(seconds=5)
                _set_src_live(cli.data, src, 180, t0 - timedelta(seconds=61))
                _set_src_live(cli.data, other, 290, t_5 - timedelta(seconds=1))
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _receipt_dict(src, t0 - timedelta(seconds=60), t0, published=0, committed=0)
                )
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                    _receipt_dict(other, t0 - timedelta(seconds=60), t0)
                )
                assert run_dnpl_alert_check(cli, now=t_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "alert"

                # Partial shutdown slice with 1 publication and bound marker must NOT clear active outage.
                p_snap = _make_partial_close(src, t0_wall + start_offset, t0_wall + 6.05, t0_wall + 6.10)
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(p_snap)
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                    _receipt_dict(other, t0, t0 + timedelta(seconds=60))
                )
                t_65 = t0 + timedelta(seconds=65)
                _set_src_live(cli.data, src, 181, t0 + timedelta(seconds=6, milliseconds=50))
                _set_src_live(cli.data, other, 310, t_65 - timedelta(seconds=1))
                r_part = run_dnpl_alert_check(cli, now=t_65, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                assert r_part["status"] == "alert", (src, fail_kind, start_offset, r_part)
                assert r_part["ok_ping_sent"] is False

                # Completed clean minute (partial=False) clears outage and sends OK.
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _receipt_dict(src, t0 + timedelta(seconds=6), t0 + timedelta(seconds=60), published=5, committed=5, partial=False)
                )
                r_ok = run_dnpl_alert_check(cli, now=t_65, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                assert r_ok["status"] == "ok", (src, fail_kind, start_offset, r_ok)
                assert r_ok["ok_ping_sent"] is True

        # 3. Baseline-pending clearance: partial=True post-baseline slice keeps baseline_pending and withholds OK.
        reset_dnpl_alert_monitor_fallback_state()
        cli = _FakeRedis()
        t_base = t0
        _seed_live(cli.data, t_base, 100)
        for s in ("kalshi", "polymarket"):
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                _receipt_dict(s, t_base - timedelta(seconds=60), t_base)
            )
        r_base = run_dnpl_alert_check(cli, now=t_base, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_base["status"] == "baseline_pending" and r_base["ok_ping_sent"] is False

        t_check = t_base + timedelta(seconds=30)
        _set_src_live(cli.data, src, 101, t_base + timedelta(seconds=6, milliseconds=50))
        _set_src_live(cli.data, other, 210, t_check - timedelta(seconds=1))
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _make_partial_close(src, t0_wall + 6.0, t0_wall + 6.05, t0_wall + 6.10)
        )
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
            _receipt_dict(other, t_base + timedelta(seconds=1), t_check, partial=False)
        )
        r_bp = run_dnpl_alert_check(cli, now=t_check, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_bp["status"] == "baseline_pending", (src, r_bp)
        assert r_bp["ok_ping_sent"] is False

        # Completed minute clears baseline_pending and sends OK.
        t_done = t_base + timedelta(seconds=65)
        _set_src_live(cli.data, src, 120, t_done - timedelta(seconds=1))
        _set_src_live(cli.data, other, 230, t_done - timedelta(seconds=1))
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _receipt_dict(src, t_base + timedelta(seconds=1), t_base + timedelta(seconds=60), published=5, committed=5, partial=False)
        )
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
            _receipt_dict(other, t_base + timedelta(seconds=1), t_base + timedelta(seconds=60), published=5, committed=5, partial=False)
        )
        r_cleared = run_dnpl_alert_check(cli, now=t_done, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_cleared["status"] == "ok", (src, r_cleared)
        assert r_cleared["ok_ping_sent"] is True
        # Ensure SimpleNamespace unused warning never occurs if ref removed.
        assert SimpleNamespace is not None


def test_worker_restart_startup_partial_preserves_failures_and_blocks_early_clearance():
    """Checker FAIL (PR #16280 comment 7881500163): mid-minute startup slice is partial and partial-vs-partial keeps failure."""
    from types import SimpleNamespace

    assert "and new_partial == 0" not in _PREVIEW_RECEIPT_ATOMIC_SET_LUA

    def _lua_mirror_should_replace(existing_raw: str | None, candidate: dict) -> bool:
        if existing_raw is None:
            return True
        cur = json.loads(existing_raw)
        if not isinstance(cur, dict):
            return True
        new_end = int(candidate.get("window_end_ms") or 0)
        new_emit = int(candidate.get("emitted_at_ms") or 0)
        new_fail = _snapshot_fail_flag(candidate)
        new_partial = 1 if candidate.get("partial") is True else 0
        old_end = int(cur.get("window_end_ms") or 0)
        old_emit = int(cur.get("emitted_at_ms") or 0)
        old_err = int(cur.get("preview_errors") or 0) if cur.get("preview_errors") is not None else 0
        old_ref = int(cur.get("authority_refused") or 0) if cur.get("authority_refused") is not None else 0
        old_pub = (
            int(cur["published"])
            if isinstance(cur.get("published"), (int, float)) and not isinstance(cur.get("published"), bool)
            else None
        )
        old_com = int(cur.get("committed") or 0)
        old_committed_only = old_pub == 0 and old_com > 0
        old_fail = 1 if (old_err > 0 or old_ref > 0 or old_committed_only) else 0
        old_partial = 1 if cur.get("partial") is True else 0
        if new_end < old_end:
            return (
                old_partial == 1
                and old_fail == 0
                and new_fail == 1
                and (old_end - new_end) < 60000
            )
        if old_fail == 1 and new_fail == 0 and new_partial == 1:
            return False
        if new_end == old_end:
            if old_fail == 1 and new_fail == 0:
                return False
            if new_fail == old_fail and new_emit < old_emit:
                return False
        return True

    def _write_snap(store: dict[str, str], impl: str, snap: dict) -> None:
        key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
        fn = should_replace_preview_receipt if impl == "python" else _lua_mirror_should_replace
        if fn(store.get(key), snap):
            store[key] = json.dumps(snap)

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=2)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _set_src_live(store: dict[str, str], src: str, count: int, pub_at: datetime) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": pub_at.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _clean_dict(source: str, w_start: datetime, w_end: datetime, *, published: int = 20, committed: int = 10, partial: bool = False, **extra: int) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round(max(0.0, (w_end - w_start).total_seconds()), 3),
            "published": published,
            "committed": committed,
            "preview_errors": extra.get("preview_errors", 0),
            "authority_refused": extra.get("authority_refused", 0),
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 100,
            "dyno": "worker-ws.1",
            "partial": partial,
        }

    def _warm(cli: _FakeRedis, t0: datetime, offsets=(-240, -180, -120)) -> None:
        for idx, offset_s in enumerate(offsets):
            ts = t0 + timedelta(seconds=offset_s)
            _seed_live(cli.data, ts, 100 + idx * 20)
            for s in ("kalshi", "polymarket"):
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _clean_dict(s, ts - timedelta(seconds=60), ts)
                )
            w = run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
            if offset_s == offsets[-1]:
                assert w["status"] == "ok"

    def _emit_worker(src: str, start_w: float, fail_w: float | None, fail_kind: str | None, end_w: float, *, do_close: bool, pub_on_clean: bool = False) -> dict:
        clock = {"wall": start_w}
        counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
        emitted: list[dict] = []
        rcpt = PreviewReceipt(
            source=src,
            counters=lambda _c=counters: dict(_c),
            wall=lambda _clk=clock: _clk["wall"],
            mono=lambda _clk=clock: _clk["wall"],
            on_emit=lambda snap, _e=emitted: _e.append(snap),
        )
        rcpt.roll()
        if fail_w is not None and fail_kind is not None:
            clock["wall"] = fail_w
            if fail_kind == "preview_errors":
                counters["published"] = 20
                counters["publish_errors"] = 1
            elif fail_kind == "authority_refused":
                counters["published"] = 20
                counters["authority_refused"] = 1
            else:
                rcpt.committed({1: SimpleNamespace(recv_mono=clock["wall"])})
        elif pub_on_clean:
            clock["wall"] = (start_w + end_w) / 2.0
            counters["published"] = 1
        clock["wall"] = end_w
        if do_close:
            rcpt.close()
        else:
            rcpt.roll()
        assert len(emitted) == 1
        return emitted[0]

    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()

    for impl in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            other = "polymarket" if src == "kalshi" else "kalshi"

            # 1. Missed first alert across restart (A fails -20, closes -2; B starts -1/-0.5/-0.1, rolls +0.1).
            for fail_kind, expected_cat in (
                ("committed_only", "committed_only_fallback"),
                ("preview_errors", "preview_errors"),
                ("authority_refused", "authority_refused"),
            ):
                for b_start_off in (-1.0, -0.5, -0.1):
                    for pub_on_b in (False, True):
                        for order in ("a_then_b", "b_then_a"):
                            reset_dnpl_alert_monitor_fallback_state()
                            cli = _FakeRedis()
                            _warm(cli, t0, offsets=(-180, -120, -60))
                            snap_a = _emit_worker(src, t0_wall - 60.0, t0_wall - 20.0, fail_kind, t0_wall - 2.0, do_close=True)
                            snap_b = _emit_worker(src, t0_wall + b_start_off, None, None, t0_wall + 0.1, do_close=False, pub_on_clean=pub_on_b)
                            assert snap_a["partial"] is True
                            assert snap_b["partial"] is True
                            first, second = (snap_a, snap_b) if order == "a_then_b" else (snap_b, snap_a)
                            _write_snap(cli.data, impl, first)
                            _write_snap(cli.data, impl, second)

                            t_poll = t0 + timedelta(seconds=5)
                            _seed_live(cli.data, t_poll, 200)
                            _write_snap(cli.data, impl, _clean_dict(other, t0 - timedelta(seconds=60), t0))
                            res = run_dnpl_alert_check(cli, now=t_poll, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                            assert res["status"] == "alert", (impl, src, fail_kind, b_start_off, pub_on_b, order, res)
                            assert res["category"] == expected_cat, (impl, src, fail_kind, b_start_off, pub_on_b, order, res)

            # 2. Early clearance on 0.1s startup slice (with and without stop at -58).
            for with_stop in (False, True):
                for fail_kind in ("committed_only", "preview_errors", "authority_refused"):
                    reset_dnpl_alert_monitor_fallback_state()
                    cli = _FakeRedis()
                    _warm(cli, t0, offsets=(-240, -180, -120))
                    if with_stop:
                        cli.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                            "source": src,
                            "bound": False,
                            "authority_state": "stopped",
                            "reported_at": (t0 - timedelta(seconds=58)).isoformat(),
                            "reason": "identity_changed",
                            "dyno": "worker-ws.1",
                        })
                    t_fail = t0 - timedelta(seconds=55)
                    _seed_live(cli.data, t_fail, 180)
                    f_kw = (
                        {"published": 0, "committed": 10}
                        if fail_kind == "committed_only"
                        else {"published": 20, "committed": 10, fail_kind: 1}
                    )
                    _write_snap(cli.data, impl, _clean_dict(src, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60), **f_kw))
                    _write_snap(cli.data, impl, _clean_dict(other, t0 - timedelta(seconds=120), t0 - timedelta(seconds=60)))
                    assert run_dnpl_alert_check(cli, now=t_fail, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "alert"

                    # Quiet minute ending 0 holds at +5.
                    t_5 = t0 + timedelta(seconds=5)
                    _set_src_live(cli.data, src, 180, t0 - timedelta(seconds=61))
                    _set_src_live(cli.data, other, 290, t_5 - timedelta(seconds=1))
                    _write_snap(cli.data, impl, _clean_dict(src, t0 - timedelta(seconds=60), t0, published=0, committed=0))
                    _write_snap(cli.data, impl, _clean_dict(other, t0 - timedelta(seconds=60), t0))
                    assert run_dnpl_alert_check(cli, now=t_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "alert"

                    # Worker B restarts at +59.9, publishes once at +59.95, rolls at +60.1 -> partial=True.
                    startup_snap = _emit_worker(src, t0_wall + 59.9, None, None, t0_wall + 60.1, do_close=False, pub_on_clean=True)
                    assert startup_snap["partial"] is True
                    _write_snap(cli.data, impl, startup_snap)
                    _write_snap(cli.data, impl, _clean_dict(other, t0, t0 + timedelta(seconds=60)))
                    t_65 = t0 + timedelta(seconds=65)
                    _set_src_live(cli.data, src, 1, t0 + timedelta(seconds=59, milliseconds=950))
                    _set_src_live(cli.data, other, 310, t_65 - timedelta(seconds=1))
                    r_early = run_dnpl_alert_check(cli, now=t_65, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    assert r_early["status"] == "alert", (impl, src, with_stop, fail_kind, r_early)
                    assert r_early["ok_ping_sent"] is False

                    # Genuine full 60s clean minute [60, 120] (partial=False) recovers OK.
                    full_snap = _emit_worker(src, t0_wall + 60.0, None, None, t0_wall + 120.1, do_close=False, pub_on_clean=True)
                    assert full_snap["partial"] is False
                    _write_snap(cli.data, impl, full_snap)
                    _write_snap(cli.data, impl, _clean_dict(other, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120)))
                    t_125 = t0 + timedelta(seconds=125)
                    _set_src_live(cli.data, src, 5, t_125 - timedelta(seconds=1))
                    _set_src_live(cli.data, other, 330, t_125 - timedelta(seconds=1))
                    r_rec = run_dnpl_alert_check(cli, now=t_125, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    assert r_rec["status"] == "ok", (impl, src, with_stop, fail_kind, r_rec)
                    assert r_rec["ok_ping_sent"] is True

            # 3. Write order of two partial shutdown slices (A fails +0.05/closes +0.10; B starts +0.15/pub +0.25/closes +0.30).
            for fail_kind, expected_cat in (
                ("committed_only", "committed_only_fallback"),
                ("preview_errors", "preview_errors"),
                ("authority_refused", "authority_refused"),
            ):
                for order in ("b_then_a", "a_then_b"):
                    reset_dnpl_alert_monitor_fallback_state()
                    cli = _FakeRedis()
                    _warm(cli, t0, offsets=(-180, -120, -60))
                    snap_a = _emit_worker(src, t0_wall, t0_wall + 0.05, fail_kind, t0_wall + 0.10, do_close=True)
                    snap_b = _emit_worker(src, t0_wall + 0.15, None, None, t0_wall + 0.30, do_close=True, pub_on_clean=True)
                    assert snap_a["partial"] is True and snap_b["partial"] is True
                    first, second = (snap_b, snap_a) if order == "b_then_a" else (snap_a, snap_b)
                    _write_snap(cli.data, impl, first)
                    _write_snap(cli.data, impl, second)

                    t_poll = t0 + timedelta(seconds=5)
                    _seed_live(cli.data, t_poll, 200)
                    _write_snap(cli.data, impl, _clean_dict(other, t0 - timedelta(seconds=60), t0))
                    res = run_dnpl_alert_check(cli, now=t_poll, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    assert res["status"] == "alert", (impl, src, fail_kind, order, res)
                    assert res["category"] == expected_cat, (impl, src, fail_kind, order, res)


def test_unseen_failure_latch_survives_delayed_poll_and_overlap_and_recovers_cleanly():
    """Coordinator CHANGES 7881636469 + Checker 7881564779 / 7881632249: unseen-failure latch."""
    import uuid as _uuid

    assert "local function ratchet_failure()" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX" != PREVIEW_RECEIPT_REDIS_KEY_PREFIX
    assert "tostring(cur.failure_id or '') ~= expected_id" in _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA

    def _lua_mirror_apply(store: dict[str, str], snap: dict, *, failure_id: str = "") -> None:
        key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
        new_fail = _snapshot_fail_flag(snap)
        if new_fail == 1:
            existing_f_raw = store.get(fail_key)
            should_set_f = True
            if existing_f_raw is not None:
                ef = json.loads(existing_f_raw)
                old_f_end = int(ef.get("window_end_ms") or 0)
                old_f_emit = int(ef.get("emitted_at_ms") or 0)
                new_end = int(snap.get("window_end_ms") or 0)
                new_emit = int(snap.get("emitted_at_ms") or 0)
                should_set_f = new_end > old_f_end or (new_end == old_f_end and new_emit >= old_f_emit)
            if should_set_f:
                fdoc = dict(snap)
                if failure_id:
                    fdoc["failure_id"] = failure_id
                store[fail_key] = json.dumps(fdoc)
        if should_replace_preview_receipt(store.get(key), snap):
            store[key] = json.dumps(snap)

    class _LatchRedis(_FakeRedis):
        def __init__(self, impl: str, *, before_failure_clear=None):
            super().__init__()
            self._impl = impl
            self._before_failure_clear = before_failure_clear

        def write_receipt(self, snap: dict) -> str:
            fid = _uuid.uuid4().hex if _snapshot_fail_flag(snap) == 1 else ""
            if self._impl == "lua":
                _lua_mirror_apply(self.data, snap, failure_id=fid)
            else:
                fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
                if fid and should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                    self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
                key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
                if should_replace_preview_receipt(self.data.get(key), snap):
                    self.data[key] = json.dumps(snap)
            return fid

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                if self._before_failure_clear is not None:
                    fn = self._before_failure_clear
                    self._before_failure_clear = None
                    fn()
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            payload, ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 0 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        if not _healthy_proves_post_outage(cur, nxt):
                            if int(new_acked) == 1:
                                return 2
                            nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                            best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                            if best_ts is not None:
                                nxt["state_updated_at"] = best_ts
                            self.data[key] = json.dumps(nxt)
                            return 1
                    if (
                        old_active == 1
                        and old_acked == 0
                        and int(new_active) == 1
                        and str(expected_tok) != "__UNOBSERVED__"
                        and old_tok == str(expected_tok)
                        and (not old_outage_id or str(new_outage_id) == old_outage_id)
                    ):
                        nxt = _ratchet_active_outage_evidence(json.loads(payload), cur)
                        nxt["state_updated_at_ms"] = max(old_ms, int(new_ms))
                        best_ts = _max_iso_str(cur.get("state_updated_at"), nxt.get("state_updated_at"))
                        if best_ts is not None:
                            nxt["state_updated_at"] = best_ts
                        self.data[key] = json.dumps(nxt)
                        return 1
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = _merge_acked_outage_state(cur, json.loads(payload))
                    self.data[key] = json.dumps(merged)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0:
                        return 2
                    if old_acked == 0 and old_tok != str(expected_tok):
                        return 2
                    if old_outage_id and str(new_outage_id) != old_outage_id:
                        return 2
                if int(new_ms) == old_ms and not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0):
                    if int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                        return 0
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        if old_active == 1 and int(new_active) == 1:
                            self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                        return 0
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emit_offset_ms: int = 10,
        published: int = 20,
        committed: int = 10,
        partial: bool = False,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round(max(0.0, (w_end - w_start).total_seconds()), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=emit_offset_ms)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + emit_offset_ms,
            "dyno": "worker-ws.1",
            "partial": partial,
        }

    def _warm(cli: _LatchRedis, t0: datetime, offsets=(-180, -120, -60, 0)) -> None:
        for idx, off in enumerate(offsets):
            if off == 59.9:
                ts = t0 + timedelta(seconds=59, milliseconds=900)  # T+59.9
                w_end = t0
            else:
                ts = t0 + timedelta(seconds=off)
                w_end = ts
            _seed_live(cli.data, ts, 100 + idx * 20)
            for s in ("kalshi", "polymarket"):
                cli.write_receipt(_mk_rcpt(s, w_end - timedelta(seconds=60), w_end))
            w = run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
            if idx == len(offsets) - 1:
                assert w["status"] == "ok", (offsets, off, w)

    t0 = T0.replace(microsecond=0)

    for impl in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            other = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, expected_cat, f_kw in (
                ("preview_errors", "preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", "authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", "committed_only_fallback", {"published": 0, "committed": 10}),
            ):
                # 1. Coordinator 7881636469: single-writer 200ms delayed poll (T+59.9 -> T+120.1).
                reset_dnpl_alert_monitor_fallback_state()
                cli = _LatchRedis(impl)
                _warm(cli, t0, offsets=(-180, -120, -60, 0, 59.9))
                t_60 = t0 + timedelta(seconds=60)
                t_120 = t0 + timedelta(seconds=120)
                t_180 = t0 + timedelta(seconds=180)
                t_240 = t0 + timedelta(seconds=240)
                cli.write_receipt(_mk_rcpt(src, t0, t_60, emit_offset_ms=10, **f_kw))
                cli.write_receipt(_mk_rcpt(other, t0, t_60, emit_offset_ms=10))
                # Clean [+60, +120] arrives at +120.01 before delayed poll at +120.1.
                cli.write_receipt(_mk_rcpt(src, t_60, t_120, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(other, t_60, t_120, emit_offset_ms=10))

                pings: list[str] = []
                t_poll = t_120 + timedelta(milliseconds=100)
                _seed_live(cli.data, t_poll, 200)
                r120 = run_dnpl_alert_check(
                    cli,
                    now=t_poll,
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r120["status"] == "alert", (impl, src, fail_kind, r120)
                assert r120["category"] == expected_cat, (impl, src, fail_kind, r120)
                assert r120["fail_ping_delivered"] is True
                assert pings == ["fail"]
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in cli.data

                # Poll at +125: [+60, +120] was already underway at +60 -> still alert, no duplicate FAIL.
                pings.clear()
                _seed_live(cli.data, t_120 + timedelta(seconds=5), 210)
                r125 = run_dnpl_alert_check(
                    cli,
                    now=t_120 + timedelta(seconds=5),
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r125["status"] == "alert"
                assert r125["deduplicated"] is True
                assert pings == []

                # Genuinely clean completed [+120, +180] recovers OK cleanly with no stale replay.
                pings.clear()
                cli.write_receipt(_mk_rcpt(src, t_120, t_180, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(other, t_120, t_180, emit_offset_ms=10))
                _seed_live(cli.data, t_180 + timedelta(milliseconds=100), 230)
                r180 = run_dnpl_alert_check(
                    cli,
                    now=t_180 + timedelta(milliseconds=100),
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r180["status"] == "ok", (impl, src, fail_kind, r180)
                assert pings == ["ok"]

                pings.clear()
                cli.write_receipt(_mk_rcpt(src, t_180, t_240, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(other, t_180, t_240, emit_offset_ms=10))
                _seed_live(cli.data, t_240 + timedelta(milliseconds=100), 250)
                r240 = run_dnpl_alert_check(
                    cli,
                    now=t_240 + timedelta(milliseconds=100),
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r240["status"] == "ok" and pings == ["ok"]

                # 2. Checker 7881564779 & 7881632249: overlapping full-vs-partial & unbound quiet writer in both orders.
                for b_pub in (0, 1):
                    for order in ("a_then_b", "b_then_a"):
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis(impl)
                        _warm(cli, t0, offsets=(-180, -120, -60))
                        snap_a = _mk_rcpt(src, t0 - timedelta(seconds=3), t0 - timedelta(seconds=2), emit_offset_ms=10, partial=True, **f_kw)
                        snap_b = _mk_rcpt(src, t0 - timedelta(seconds=60), t0, emit_offset_ms=100, published=b_pub, committed=0, partial=False)
                        for s_item in ((snap_a, snap_b) if order == "a_then_b" else (snap_b, snap_a)):
                            cli.write_receipt(s_item)
                        cli.write_receipt(_mk_rcpt(other, t0 - timedelta(seconds=60), t0, emit_offset_ms=100))

                        pings.clear()
                        _seed_live(cli.data, t0 + timedelta(seconds=5), 200)
                        r5 = run_dnpl_alert_check(
                            cli,
                            now=t0 + timedelta(seconds=5),
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert r5["status"] == "alert", (impl, src, fail_kind, b_pub, order, r5)
                        assert r5["category"] == expected_cat
                        assert pings == ["fail"]

                        # Hold at +10 without duplicate FAIL; recover at +65 on clean [0, +60].
                        pings.clear()
                        _seed_live(cli.data, t0 + timedelta(seconds=10), 205)
                        r10 = run_dnpl_alert_check(
                            cli,
                            now=t0 + timedelta(seconds=10),
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert r10["status"] == "alert" and r10["deduplicated"] is True and pings == []

                        pings.clear()
                        cli.write_receipt(_mk_rcpt(src, t0, t0 + timedelta(seconds=60), emit_offset_ms=10))
                        cli.write_receipt(_mk_rcpt(other, t0, t0 + timedelta(seconds=60), emit_offset_ms=10))
                        _seed_live(cli.data, t0 + timedelta(seconds=65), 220)
                        r65 = run_dnpl_alert_check(
                            cli,
                            now=t0 + timedelta(seconds=65),
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert r65["status"] == "ok" and pings == ["ok"]

        # 3. 503 retry + CAS preservation of newer failure_id arriving before clear.
        reset_dnpl_alert_monitor_fallback_state()
        holder: dict[str, str] = {}
        cli_ref: dict[str, _LatchRedis] = {}

        def _inject_newer_failure():
            holder["newer_fid"] = cli_ref["cli"].write_receipt(
                _mk_rcpt(src, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), emit_offset_ms=50, published=20, committed=10, preview_errors=1)
            )

        cli = _LatchRedis(impl, before_failure_clear=_inject_newer_failure)
        cli_ref["cli"] = cli
        _warm(cli, t0, offsets=(-180, -120, -60, 0, 59.9))
        cli.write_receipt(_mk_rcpt(src, t0, t0 + timedelta(seconds=60), emit_offset_ms=10, published=20, committed=10, preview_errors=1))
        cli.write_receipt(_mk_rcpt(src, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120), emit_offset_ms=10))
        cli.write_receipt(_mk_rcpt(other, t0 + timedelta(seconds=60), t0 + timedelta(seconds=120)))
        _seed_live(cli.data, t0 + timedelta(seconds=120, milliseconds=100), 200)
        r_503 = run_dnpl_alert_check(cli, now=t0 + timedelta(seconds=120, milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: False)
        assert r_503["status"] == "alert" and r_503["fail_ping_delivered"] is False
        # Newer failure latch survived CAS-clear of the earlier failure_id.
        surviving = json.loads(cli.data[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}"])
        assert surviving["failure_id"] == holder["newer_fid"]

        # Retry at +125 delivers FAIL 200 and clears newer latch.
        _seed_live(cli.data, t0 + timedelta(seconds=125), 210)
        r_retry = run_dnpl_alert_check(cli, now=t0 + timedelta(seconds=125), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_retry["status"] == "alert" and r_retry["fail_ping_delivered"] is True
        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in cli.data

        # 4. Checker 7881672748: fixed 60.000s poll cadence (+0.100, +60.100, +120.100, +180.100, +240.100, +300.100)
        #    with failed roll at +60.101 overwritten by clean [+60, +120] at +120.010.
        for src in ("kalshi", "polymarket"):
            other = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, expected_cat, f_kw in (
                ("preview_errors", "preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", "authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", "committed_only_fallback", {"published": 0, "committed": 10}),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                cli = _LatchRedis(impl)
                _warm(cli, t0, offsets=(-180, -120, -60))
                t_0 = t0
                t_60 = t0 + timedelta(seconds=60)
                t_120 = t0 + timedelta(seconds=120)
                t_180 = t0 + timedelta(seconds=180)
                t_240 = t0 + timedelta(seconds=240)
                t_300 = t0 + timedelta(seconds=300)

                cli.write_receipt(_mk_rcpt(src, t_0 - timedelta(seconds=60), t_0, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(other, t_0 - timedelta(seconds=60), t_0, emit_offset_ms=10))
                _seed_live(cli.data, t_0 + timedelta(milliseconds=100), 200)
                assert run_dnpl_alert_check(cli, now=t_0 + timedelta(milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "ok"

                # Poll at +60.100 (1ms before failed roll at +60.101).
                _seed_live(cli.data, t_60 + timedelta(milliseconds=100), 220)
                assert run_dnpl_alert_check(cli, now=t_60 + timedelta(milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: True)["status"] == "ok"

                # Failed roll at +60.101, then clean [+60, +120] rolls at +120.010 before +120.100 poll.
                cli.write_receipt(_mk_rcpt(src, t_0, t_60, emit_offset_ms=101, **f_kw))
                cli.write_receipt(_mk_rcpt(other, t_0, t_60, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(src, t_60, t_120, emit_offset_ms=10))
                cli.write_receipt(_mk_rcpt(other, t_60, t_120, emit_offset_ms=10))

                pings = []
                _seed_live(cli.data, t_120 + timedelta(milliseconds=100), 240)
                r120 = run_dnpl_alert_check(
                    cli,
                    now=t_120 + timedelta(milliseconds=100),
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r120["status"] == "alert", (impl, src, fail_kind, r120)
                assert r120["category"] == expected_cat
                assert pings == ["fail"]

                for idx, t_mark in enumerate((t_180, t_240, t_300), start=1):
                    pings.clear()
                    prev_mark = t_mark - timedelta(seconds=60)
                    cli.write_receipt(_mk_rcpt(src, prev_mark, t_mark, emit_offset_ms=10))
                    cli.write_receipt(_mk_rcpt(other, prev_mark, t_mark, emit_offset_ms=10))
                    _seed_live(cli.data, t_mark + timedelta(milliseconds=100), 240 + idx * 20)
                    r = run_dnpl_alert_check(
                        cli,
                        now=t_mark + timedelta(milliseconds=100),
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                    )
                    assert r["status"] == "ok" and pings == ["ok"], (impl, src, fail_kind, t_mark, r)


@pytest.mark.asyncio
async def test_lost_failing_write_retries_without_replay_and_flushes_on_shutdown(monkeypatch):
    """Checker FAIL (PR #16280 comment 7881864501): lost write retries w/ stable failure_id, no replay, bounded shutdown flush."""
    import asyncio
    from pathlib import Path
    from types import SimpleNamespace

    # 4. Source wiring guard: flush_pending_failure awaited right after preview_receipt.close().
    backend_root = Path(__file__).resolve().parents[1]
    for rel in ("app/tasks/kalshi_ws.py", "app/tasks/polymarket_ws.py"):
        text = (backend_root / rel).read_text()
        assert "preview_receipt.close()" in text
        assert 'getattr(preview_receipt, "flush_pending_failure", None)' in text
        assert "await asyncio.wait_for(flush_fail(), timeout=1.0)" in text

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _clean_rcpt(source: str, w_start: datetime, w_end: datetime, *, emit_offset_ms: int = 10) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round(max(0.0, (w_end - w_start).total_seconds()), 3),
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=emit_offset_ms)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + emit_offset_ms,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _make_redis_cls(shared: dict[str, str], behavior: dict):
        lock = threading.Lock()

        class _R(_FakeRedis):
            def __init__(self):
                super().__init__()
                self.data = shared

            def eval(self, script, numkeys, key, *args):
                if script == _PREVIEW_RECEIPT_ATOMIC_SET_LUA:
                    assert numkeys == 2
                    fail_key, payload, ttl_s, new_end, new_emit, new_fail = args[:6]
                    failure_id = args[7] if len(args) > 7 else ""
                    candidate = json.loads(payload)
                    mode = behavior.get("mode")
                    if int(new_fail) == 1 and mode in ("fail_before_apply_immediate", "fail_before_apply_timeout") and behavior.get("armed"):
                        behavior["armed"] = False
                        behavior["failed_fid"] = failure_id
                        if mode == "fail_before_apply_timeout":
                            time.sleep(0.6)
                        raise TimeoutError("simulated lost write before apply")
                    if int(new_fail) == 0 and mode == "hold_clean_200ms" and behavior.get("armed"):
                        behavior["armed"] = False
                        behavior["clean_entered"].set()
                        behavior["release_clean"].wait(timeout=0.35)
                    with lock:
                        if fail_key and int(new_fail) == 1 and should_replace_preview_receipt_failure(self.data.get(fail_key), candidate):
                            fdoc = dict(candidate)
                            if failure_id:
                                fdoc["failure_id"] = failure_id
                            self.data[fail_key] = json.dumps(fdoc)
                        if should_replace_preview_receipt(self.data.get(key), candidate):
                            self.data[key] = payload
                    if int(new_fail) == 1 and mode == "apply_then_timeout" and behavior.get("armed"):
                        behavior["armed"] = False
                        behavior["applied_fid"] = failure_id
                        raise TimeoutError("simulated lost reply after apply")
                    return 1
                if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                    assert numkeys == 1
                    expected_id = str(args[0] or "")
                    with lock:
                        cur_raw = self.data.get(key)
                        if cur_raw is None or not expected_id:
                            return 0
                        cur = json.loads(cur_raw)
                        if str(cur.get("failure_id") or "") != expected_id:
                            return 0
                        self.data.pop(key, None)
                        return 1
                assert script == _MONITOR_STATE_ATOMIC_SET_LUA
                assert numkeys == 1
                payload, _ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
                with lock:
                    cur_raw = self.data.get(key)
                    if cur_raw is not None:
                        cur = json.loads(cur_raw)
                        old_epoch = int(cur.get("fail_retry_epoch") or 0)
                        if int(new_epoch) < old_epoch:
                            return 0
                        old_ms = int(cur.get("state_updated_at_ms") or 0)
                        if int(new_ms) < old_ms:
                            return 0
                    self.data[key] = payload
                    return 1

        return _R

    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()

    # 1. Lost write before apply (immediate + held past 0.5s timeout): retries on next roll, alerts FAIL, recovers OK.
    for src in ("kalshi", "polymarket"):
        other = "polymarket" if src == "kalshi" else "kalshi"
        for fail_kind, expected_cat in (
            ("preview_errors", "preview_errors"),
            ("authority_refused", "authority_refused"),
            ("committed_only", "committed_only_fallback"),
        ):
            for mode in ("fail_before_apply_immediate", "fail_before_apply_timeout"):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                behavior: dict = {"mode": mode, "armed": False}
                r_cls = _make_redis_cls(shared, behavior)
                monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=r_cls: _c())
                cli = r_cls()

                for idx, off in enumerate((-180, -120, -60, 0)):
                    ts = t0 + timedelta(seconds=off)
                    _seed_live(shared, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                            _clean_rcpt(s, ts - timedelta(seconds=60), ts)
                        )
                    w = run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    if off == 0:
                        assert w["status"] == "ok"

                t_60 = t0 + timedelta(seconds=60)
                t_120 = t0 + timedelta(seconds=120)
                t_180 = t0 + timedelta(seconds=180)
                t_240 = t0 + timedelta(seconds=240)

                clock = {"wall": t0_wall}
                counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
                rcpt = PreviewReceipt(
                    source=src,
                    counters=lambda _c=counters: dict(_c),
                    wall=lambda _clk=clock: _clk["wall"],
                    mono=lambda _clk=clock: _clk["wall"],
                )
                rcpt.roll()
                clock["wall"] = t0_wall + 30.0
                if fail_kind == "preview_errors":
                    counters["published"] = 20
                    counters["publish_errors"] = 1
                elif fail_kind == "authority_refused":
                    counters["published"] = 20
                    counters["authority_refused"] = 1
                else:
                    rcpt.committed({1: SimpleNamespace(recv_mono=clock["wall"])})

                behavior["armed"] = True
                clock["wall"] = t0_wall + 60.010
                rcpt.roll()
                assert rcpt._snapshot_task is not None
                await rcpt._snapshot_task
                # Pending failure retained for retry after failed write!
                assert rcpt._pending_failure_snapshot is not None
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in shared

                # +60.100 poll sees no latch yet (write never reached Redis).
                shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(_clean_rcpt(other, t0, t_60))
                _seed_live(shared, t_60 + timedelta(milliseconds=100), 200)
                run_dnpl_alert_check(cli, now=t_60 + timedelta(milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                # +120.010 clean roll retries pending +60 failure latch first, then writes +120 clean.
                clock["wall"] = t0_wall + 90.0
                counters["published"] += 20
                clock["wall"] = t0_wall + 120.010
                rcpt.roll()
                assert rcpt._snapshot_task is not None
                await rcpt._snapshot_task
                assert rcpt._pending_failure_snapshot is None

                shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(_clean_rcpt(other, t_60, t_120))
                _seed_live(shared, t_120 + timedelta(milliseconds=100), 220)
                pings: list[str] = []
                r120 = run_dnpl_alert_check(
                    cli,
                    now=t_120 + timedelta(milliseconds=100),
                    ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                )
                assert r120["status"] == "alert", (src, fail_kind, mode, r120)
                assert r120["category"] == expected_cat
                assert pings == ["fail"]

                # +180.100 recovers OK, +240.100 stays OK.
                for idx, t_mark in enumerate((t_180, t_240), start=1):
                    pings.clear()
                    clock["wall"] = t_mark.timestamp() - 30.0
                    counters["published"] += 20
                    clock["wall"] = t_mark.timestamp() + 0.010
                    rcpt.roll()
                    await rcpt._snapshot_task
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                        _clean_rcpt(other, t_mark - timedelta(seconds=60), t_mark)
                    )
                    _seed_live(shared, t_mark + timedelta(milliseconds=100), 220 + idx * 20)
                    r = run_dnpl_alert_check(
                        cli,
                        now=t_mark + timedelta(milliseconds=100),
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                    )
                    assert r["status"] == "ok" and pings == ["ok"], (src, fail_kind, mode, t_mark, r)

    # 2. Applied-then-lost-reply: retry re-writes same failure_id, monitor ignores seen failure_id (no replay!).
    reset_dnpl_alert_monitor_fallback_state()
    shared = {}
    behavior = {"mode": "apply_then_timeout", "armed": False}
    r_cls = _make_redis_cls(shared, behavior)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=r_cls: _c())
    cli = r_cls()
    for idx, off in enumerate((-180, -120, -60, 0)):
        ts = t0 + timedelta(seconds=off)
        _seed_live(shared, ts, 100 + idx * 20)
        for s in ("kalshi", "polymarket"):
            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_clean_rcpt(s, ts - timedelta(seconds=60), ts))
        run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    clock = {"wall": t0_wall}
    counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
    rcpt = PreviewReceipt(
        source="kalshi",
        counters=lambda _c=counters: dict(_c),
        wall=lambda _clk=clock: _clk["wall"],
        mono=lambda _clk=clock: _clk["wall"],
    )
    rcpt.roll()
    clock["wall"] = t0_wall + 30.0
    counters["published"] = 20
    counters["publish_errors"] = 1
    behavior["armed"] = True
    clock["wall"] = t0_wall + 60.010
    rcpt.roll()
    await rcpt._snapshot_task
    applied_fid = behavior["applied_fid"]
    assert rcpt._pending_failure_snapshot["failure_id"] == applied_fid

    # +60.100 observes applied_fid, alerts FAIL, records seen_failure_ids, and CAS-clears latch.
    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_clean_rcpt("polymarket", t0, t_60))
    _seed_live(shared, t_60 + timedelta(milliseconds=100), 200)
    pings = []
    r60 = run_dnpl_alert_check(
        cli,
        now=t_60 + timedelta(milliseconds=100),
        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
    )
    assert r60["status"] == "alert" and pings == ["fail"]
    assert applied_fid in json.loads(shared[MONITOR_STATE_REDIS_KEY])["seen_failure_ids"]

    # +120.010 clean roll retries same applied_fid, then writes +120 clean.
    clock["wall"] = t0_wall + 90.0
    counters["published"] += 20
    clock["wall"] = t0_wall + 120.010
    rcpt.roll()
    await rcpt._snapshot_task
    # +120.100 ignores already-seen applied_fid and CAS-clears it (no duplicate FAIL, holds underway [+60,+120]).
    pings.clear()
    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_clean_rcpt("polymarket", t_60, t_120))
    _seed_live(shared, t_120 + timedelta(milliseconds=100), 220)
    r120 = run_dnpl_alert_check(
        cli,
        now=t_120 + timedelta(milliseconds=100),
        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
    )
    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" not in shared
    assert pings == []  # zero duplicate FAIL

    # +180.100 recovers OK with zero stale replay.
    pings.clear()
    clock["wall"] = t0_wall + 150.0
    counters["published"] += 20
    clock["wall"] = t0_wall + 180.010
    rcpt.roll()
    await rcpt._snapshot_task
    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_clean_rcpt("polymarket", t_120, t_180))
    _seed_live(shared, t_180 + timedelta(milliseconds=100), 240)
    r180 = run_dnpl_alert_check(
        cli,
        now=t_180 + timedelta(milliseconds=100),
        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
    )
    assert r180["status"] == "ok" and pings == ["ok"]

    # 3. Bounded shutdown flush behind held 200ms clean write completes in < 0.1s and lands failing partial.
    reset_dnpl_alert_monitor_fallback_state()
    shared = {}
    clean_entered = threading.Event()
    release_clean = threading.Event()
    behavior = {
        "mode": "hold_clean_200ms",
        "armed": True,
        "clean_entered": clean_entered,
        "release_clean": release_clean,
    }
    r_cls = _make_redis_cls(shared, behavior)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=r_cls: _c())
    cli = r_cls()
    for idx, off in enumerate((-180, -120, -60)):
        ts = t0 + timedelta(seconds=off)
        _seed_live(shared, ts, 100 + idx * 20)
        for s in ("kalshi", "polymarket"):
            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_clean_rcpt(s, ts - timedelta(seconds=60), ts))
        run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

    clock = {"wall": t0_wall - 60.0}
    counters = {"published": 0, "publish_errors": 0, "authority_refused": 0}
    rcpt = PreviewReceipt(
        source="kalshi",
        counters=lambda _c=counters: dict(_c),
        wall=lambda _clk=clock: _clk["wall"],
        mono=lambda _clk=clock: _clk["wall"],
    )
    rcpt.roll()
    clock["wall"] = t0_wall - 5.0
    counters["published"] = 5
    clock["wall"] = t0_wall + 0.010
    rcpt.roll()
    assert await asyncio.to_thread(clean_entered.wait, 2.0) is True
    # Fault at +0.020, close + flush_pending_failure at +0.030 while clean write is still held!
    clock["wall"] = t0_wall + 0.020
    counters["publish_errors"] = 1
    clock["wall"] = t0_wall + 0.030
    rcpt.close()
    t_flush = time.monotonic()
    flushed = await rcpt.flush_pending_failure()
    elapsed = time.monotonic() - t_flush
    assert flushed is True
    assert elapsed < 0.1
    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" in shared
    release_clean.set()
    await rcpt._snapshot_task

    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_clean_rcpt("polymarket", t0 - timedelta(seconds=60), t0))
    _seed_live(shared, t0 + timedelta(seconds=5), 200)
    r_shut = run_dnpl_alert_check(cli, now=t0 + timedelta(seconds=5), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r_shut["status"] == "alert" and r_shut["category"] == "preview_errors"


def test_second_failure_during_open_outage_enforces_strict_boundary(monkeypatch):
    """Checker 7881888383: a second receipt failure during an open outage cannot clear on [+120, +180].

    Covers both feeds x same/peer feed x error/refused/committed_only across:
    - Case A: roll at +120.099, polls at +120.100, +180.100 (held), +240.100 (clears).
    - Case B: roll at +120.101, polls at +120.100, +180.100 (unseen observed),
      repeat poll at +185 with same [+120, +180] receipt (held), +240.100 (clears).
    """
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emit_at: datetime,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round(max(0.0, (w_end - w_start).total_seconds()), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": emit_at.isoformat(),
            "emitted_at_ms": int(round(emit_at.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _SimRedis(_FakeRedis):
        def write_receipt(self, snap: dict) -> str:
            fid = uuid.uuid4().hex if _snapshot_fail_flag(snap) == 1 else ""
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if fid and should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)
            return fid

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            assert numkeys == 1
            payload, _ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    self.data[key] = json.dumps(_merge_acked_outage_state(cur, json.loads(payload)))
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0 or (old_acked == 0 and old_tok != str(expected_tok)) or (old_outage_id and str(new_outage_id) != old_outage_id):
                        return 2
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
            self.data[key] = payload
            return 1

    import uuid

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_60_100 = t_60 + timedelta(milliseconds=100)
    t_120 = t0 + timedelta(seconds=120)
    t_120_099 = t_120 + timedelta(milliseconds=99)
    t_120_100 = t_120 + timedelta(milliseconds=100)
    t_120_101 = t_120 + timedelta(milliseconds=101)
    t_180 = t0 + timedelta(seconds=180)
    t_180_100 = t_180 + timedelta(milliseconds=100)
    t_185 = t0 + timedelta(seconds=185)
    t_240 = t0 + timedelta(seconds=240)
    t_240_100 = t_240 + timedelta(milliseconds=100)

    for first_src in ("kalshi", "polymarket"):
        for second_src in ("kalshi", "polymarket"):
            peer_src = "polymarket" if second_src == "kalshi" else "kalshi"
            for fail_kind, f_kw in (
                ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", {"published": 0, "committed": 10}),
            ):
                for case_name, roll_at, repeat_185 in (
                    ("roll_120_099", t_120_099, False),
                    ("roll_120_101", t_120_101, True),
                ):
                    reset_dnpl_alert_monitor_fallback_state()
                    cli = _SimRedis()
                    pings: list[str] = []

                    def _ok(_e: str, _p: list[str] = pings) -> bool:
                        _p.append("ok")
                        return True

                    def _fail(_e: str, _p: list[str] = pings) -> bool:
                        _p.append("fail")
                        return True

                    # Warm through T0.
                    for idx, off in enumerate((-120, -60, 0)):
                        ts = t0 + timedelta(seconds=off)
                        _seed_live(cli.data, ts, 100 + idx * 20)
                        for s in ("kalshi", "polymarket"):
                            cli.write_receipt(_mk_rcpt(s, ts - timedelta(seconds=60), ts, emit_at=ts + timedelta(milliseconds=10)))
                        w = run_dnpl_alert_check(cli, now=ts, ping_ok=_ok, ping_fail=_fail)
                        if idx == 2:
                            assert w["status"] == "ok", (first_src, second_src, fail_kind, case_name, w)
                    pings.clear()

                    # Open & acknowledge first error at +60.100.
                    other_first = "polymarket" if first_src == "kalshi" else "kalshi"
                    _seed_live(cli.data, t_60_100, 180)
                    cli.write_receipt(_mk_rcpt(first_src, t0, t_60, emit_at=t_60 + timedelta(milliseconds=10), preview_errors=1))
                    cli.write_receipt(_mk_rcpt(other_first, t0, t_60, emit_at=t_60 + timedelta(milliseconds=10)))
                    r1 = run_dnpl_alert_check(cli, now=t_60_100, ping_ok=_ok, ping_fail=_fail)
                    assert r1["status"] == "alert" and r1["fail_ping_delivered"] is True

                    # Second failure ending +120 rolled at +120.099 (Case A) or +120.101 (Case B).
                    if roll_at < t_120_100:
                        cli.write_receipt(_mk_rcpt(second_src, t_60, t_120, emit_at=roll_at, **f_kw))
                        cli.write_receipt(_mk_rcpt(peer_src, t_60, t_120, emit_at=roll_at))
                    _seed_live(cli.data, t_120_100, 220)
                    r2 = run_dnpl_alert_check(cli, now=t_120_100, ping_ok=_ok, ping_fail=_fail)
                    assert r2["status"] == "alert"
                    if roll_at > t_120_100:
                        cli.write_receipt(_mk_rcpt(second_src, t_60, t_120, emit_at=roll_at, **f_kw))
                        cli.write_receipt(_mk_rcpt(peer_src, t_60, t_120, emit_at=roll_at))

                    # Clean [+120, +180] arrives before +180.100 poll -> MUST hold OK.
                    cli.write_receipt(_mk_rcpt(second_src, t_120, t_180, emit_at=t_180 + timedelta(milliseconds=10)))
                    cli.write_receipt(_mk_rcpt(peer_src, t_120, t_180, emit_at=t_180 + timedelta(milliseconds=10)))
                    _seed_live(cli.data, t_180_100, 260)
                    r3 = run_dnpl_alert_check(cli, now=t_180_100, ping_ok=_ok, ping_fail=_fail)
                    assert r3["status"] == "alert", (first_src, second_src, fail_kind, case_name, r3)
                    assert r3["ok_ping_sent"] is False, (first_src, second_src, fail_kind, case_name, r3)
                    assert "ok" not in pings, (first_src, second_src, fail_kind, case_name, pings)

                    if repeat_185:
                        _seed_live(cli.data, t_185, 280)
                        r3b = run_dnpl_alert_check(cli, now=t_185, ping_ok=_ok, ping_fail=_fail)
                        assert r3b["status"] == "alert", (first_src, second_src, fail_kind, case_name, r3b)
                        assert r3b["ok_ping_sent"] is False, (first_src, second_src, fail_kind, case_name, r3b)
                        assert "ok" not in pings, (first_src, second_src, fail_kind, case_name, pings)

                    # Clean [+180, +240] clears cleanly at +240.100.
                    cli.write_receipt(_mk_rcpt(second_src, t_180, t_240, emit_at=t_240 + timedelta(milliseconds=10)))
                    cli.write_receipt(_mk_rcpt(peer_src, t_180, t_240, emit_at=t_240 + timedelta(milliseconds=10)))
                    _seed_live(cli.data, t_240_100, 320)
                    r4 = run_dnpl_alert_check(cli, now=t_240_100, ping_ok=_ok, ping_fail=_fail)
                    assert r4["status"] == "ok", (first_src, second_src, fail_kind, case_name, r4)
                    assert r4["ok_ping_sent"] is True, (first_src, second_src, fail_kind, case_name, r4)
                    expected_fails = 2 if fail_kind == "committed_only" else 1
                    assert pings == ["fail"] * expected_fails + ["ok"], (first_src, second_src, fail_kind, case_name, pings)


@pytest.mark.asyncio
async def test_shutdown_flush_covers_inflight_failing_write(monkeypatch):
    """Checker 7881960848: flush_pending_failure waits for and retries in-flight failing writes."""
    import asyncio
    import threading
    import time

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _clean_rcpt(source: str, w_start: datetime, w_end: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _make_store_cls(shared: dict[str, str], state: dict):
        class _Store(_FakeRedis):
            def __init__(self) -> None:
                super().__init__()
                self.data = shared

            def eval(self, script, numkeys, key, *args):
                if script == _PREVIEW_RECEIPT_ATOMIC_SET_LUA:
                    assert numkeys == 2
                    fail_key = args[0]
                    payload, ttl_s, new_end_ms, new_emit_ms, new_fail_flag, new_partial = args[1:7]
                    fail_id = args[7] if len(args) > 7 else ""
                    if int(new_fail_flag) == 1:
                        mode = state.get("mode")
                        if mode == "fail_first_after_200ms" and not state.get("failed_once"):
                            state["failed_once"] = True
                            state["entered"].set()
                            state["release"].wait(timeout=1.0)
                            raise TimeoutError("simulated in-flight timeout")
                        if mode == "hang_forever":
                            state["entered"].set()
                            state["release"].wait(timeout=2.0)
                            return 0
                        snap = json.loads(payload)
                        state.setdefault("written_fids", []).append(fail_id)
                        if should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                            self.data[fail_key] = json.dumps({**snap, "failure_id": fail_id})
                    snap = json.loads(payload)
                    if should_replace_preview_receipt(self.data.get(key), snap):
                        self.data[key] = json.dumps(snap)
                    return 1
                if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                    expected_id = str(args[0] or "")
                    cur_raw = self.data.get(key)
                    if cur_raw is None or not expected_id:
                        return 0
                    cur = json.loads(cur_raw)
                    if str(cur.get("failure_id") or "") != expected_id:
                        return 0
                    self.data.pop(key, None)
                    return 1
                return 1

        return _Store

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()
    t_60 = t0 + timedelta(seconds=60)

    # Variant A: in-flight failing write held 200ms then raises TimeoutError before applying.
    reset_dnpl_alert_monitor_fallback_state()
    shared_a: dict[str, str] = {}
    entered_a = threading.Event()
    release_a = threading.Event()
    state_a = {"mode": "fail_first_after_200ms", "entered": entered_a, "release": release_a}
    cls_a = _make_store_cls(shared_a, state_a)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=cls_a: _c())
    clock = {"wall": t0_wall + 0.010}
    counters = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
    rcpt_a = PreviewReceipt(
        "kalshi",
        counters=lambda _c=counters: dict(_c),
        wall=lambda _clk=clock: _clk["wall"],
        mono=lambda _clk=clock: _clk["wall"],
    )
    rcpt_a.roll()
    clock["wall"] = t0_wall + 30.0
    counters["publish_errors"] = 1
    clock["wall"] = t0_wall + 60.010
    rcpt_a.roll()
    assert await asyncio.to_thread(entered_a.wait, 2.0) is True
    # Release after 200ms so first failing write fails with TimeoutError while flush is waiting.
    timer_a = threading.Timer(0.20, release_a.set)
    timer_a.daemon = True
    timer_a.start()
    try:
        clock["wall"] = t0_wall + 60.020
        counters["published"] = 5
        clock["wall"] = t0_wall + 60.030
        rcpt_a.close()
        flushed_a = await rcpt_a.flush_pending_failure(timeout_s=0.5)
        assert flushed_a is True
    finally:
        timer_a.cancel()
        release_a.set()
        if rcpt_a._snapshot_task is not None:
            await rcpt_a._snapshot_task
    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" in shared_a
    saved_fail_a = json.loads(shared_a[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi"])
    assert saved_fail_a["preview_errors"] == 1
    assert saved_fail_a["failure_id"] in state_a["written_fids"]
    shared_a[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_clean_rcpt("polymarket", t0, t_60))
    _seed_live(shared_a, t_60 + timedelta(seconds=5), 200)
    res_a = run_dnpl_alert_check(cls_a(), now=t_60 + timedelta(seconds=5), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert res_a["status"] == "alert" and res_a["category"] == "preview_errors"

    # Variant B: default executor saturated for 200ms while failing write is already queued.
    shared_b: dict[str, str] = {}
    state_b: dict = {"mode": "normal"}
    cls_b = _make_store_cls(shared_b, state_b)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=cls_b: _c())
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, lambda: None)
    executor = getattr(loop, "_default_executor", None)
    max_workers = getattr(executor, "_max_workers", 9) if executor is not None else 9
    release_exec = threading.Event()
    started_exec = [threading.Event() for _ in range(max_workers)]

    def _block(idx: int) -> None:
        started_exec[idx].set()
        release_exec.wait(timeout=2.0)

    blocker_futs = [loop.run_in_executor(None, _block, i) for i in range(max_workers)]
    for evt in started_exec:
        assert evt.wait(timeout=2.0) is True
    timer_b = threading.Timer(0.20, release_exec.set)
    timer_b.daemon = True
    timer_b.start()
    clock_b = {"wall": t0_wall + 0.010}
    counters_b = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
    rcpt_b = PreviewReceipt(
        "kalshi",
        counters=lambda _c=counters_b: dict(_c),
        wall=lambda _clk=clock_b: _clk["wall"],
        mono=lambda _clk=clock_b: _clk["wall"],
    )
    try:
        rcpt_b.roll()
        clock_b["wall"] = t0_wall + 30.0
        counters_b["publish_errors"] = 1
        clock_b["wall"] = t0_wall + 60.010
        rcpt_b.roll()
        await asyncio.sleep(0.01)
        clock_b["wall"] = t0_wall + 60.020
        counters_b["published"] = 5
        clock_b["wall"] = t0_wall + 60.030
        rcpt_b.close()
        flushed_b = await rcpt_b.flush_pending_failure(timeout_s=0.5)
        assert flushed_b is True
    finally:
        timer_b.cancel()
        release_exec.set()
        await asyncio.gather(*blocker_futs, return_exceptions=True)
        if rcpt_b._snapshot_task is not None:
            await rcpt_b._snapshot_task
    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" in shared_b

    # Variant C: in-flight failing write hung past timeout_s returns False.
    shared_c: dict[str, str] = {}
    entered_c = threading.Event()
    release_c = threading.Event()
    state_c = {"mode": "hang_forever", "entered": entered_c, "release": release_c}
    cls_c = _make_store_cls(shared_c, state_c)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=cls_c: _c())
    clock_c = {"wall": t0_wall + 0.010}
    counters_c = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
    rcpt_c = PreviewReceipt(
        "kalshi",
        counters=lambda _c=counters_c: dict(_c),
        wall=lambda _clk=clock_c: _clk["wall"],
        mono=lambda _clk=clock_c: _clk["wall"],
    )
    try:
        rcpt_c.roll()
        clock_c["wall"] = t0_wall + 30.0
        counters_c["publish_errors"] = 1
        clock_c["wall"] = t0_wall + 60.010
        rcpt_c.roll()
        assert await asyncio.to_thread(entered_c.wait, 2.0) is True
        t_start = time.monotonic()
        flushed_c = await rcpt_c.flush_pending_failure(timeout_s=0.08)
        elapsed_c = time.monotonic() - t_start
        assert flushed_c is False
        assert elapsed_c < 0.35
    finally:
        release_c.set()
        if rcpt_c._snapshot_task is not None:
            await rcpt_c._snapshot_task


@pytest.mark.asyncio
async def test_shutdown_direct_flush_retries_transient_failure_within_budget(monkeypatch):
    """Checker 7882218498: direct shutdown flush retries transient TimeoutError within budget."""
    import time

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _clean_rcpt(source: str, w_start: datetime, w_end: datetime) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _make_store_cls(shared: dict[str, str], state: dict):
        class _Store(_FakeRedis):
            def __init__(self) -> None:
                super().__init__()
                self.data = shared

            def eval(self, script, numkeys, key, *args):
                if script == _PREVIEW_RECEIPT_ATOMIC_SET_LUA:
                    assert numkeys == 2
                    fail_key = args[0]
                    payload, _ttl_s, _end_ms, _emit_ms, new_fail_flag, _partial = args[1:7]
                    fail_id = args[7] if len(args) > 7 else ""
                    snap = json.loads(payload)
                    if int(new_fail_flag) == 1:
                        state["attempts"] = state.get("attempts", 0) + 1
                        state.setdefault("fids", []).append(fail_id)
                        if state.get("always_fail"):
                            raise TimeoutError("permanent timeout")
                        if state["attempts"] == 1:
                            delay_s = float(state.get("first_delay_s", 0.0))
                            if delay_s > 0:
                                time.sleep(delay_s)
                            raise TimeoutError("transient first timeout")
                        if should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                            self.data[fail_key] = json.dumps({**snap, "failure_id": fail_id})
                    if should_replace_preview_receipt(self.data.get(key), snap):
                        self.data[key] = json.dumps(snap)
                    return 1
                if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                    expected_id = str(args[0] or "")
                    cur_raw = self.data.get(key)
                    if cur_raw is None or not expected_id:
                        return 0
                    cur = json.loads(cur_raw)
                    if str(cur.get("failure_id") or "") != expected_id:
                        return 0
                    self.data.pop(key, None)
                    return 1
                return 1

        return _Store

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t0_wall = t0.timestamp()
    t_60 = t0 + timedelta(seconds=60)

    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        for shape in ("fault_0020_close_0030", "fault_30_close_60030_no_roll"):
            for delay_s in (0.0, 0.05):
                for fail_kind, expected_cat in (
                    ("preview_errors", "preview_errors"),
                    ("authority_refused", "authority_refused"),
                    ("committed_only", "committed_only_fallback"),
                ):
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    state: dict = {"first_delay_s": delay_s}
                    cls = _make_store_cls(shared, state)
                    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=cls: _c())
                    clock = {"wall": t0_wall + 0.010}
                    counters = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
                    rcpt = PreviewReceipt(
                        src,
                        counters=lambda _c=counters: dict(_c),
                        wall=lambda _clk=clock: _clk["wall"],
                        mono=lambda _clk=clock: _clk["wall"],
                    )
                    rcpt.roll()
                    if shape == "fault_0020_close_0030":
                        clock["wall"] = t0_wall + 0.020
                        close_at = t0_wall + 0.030
                        peer_end = t0 + timedelta(seconds=1)
                    else:
                        clock["wall"] = t0_wall + 30.0
                        close_at = t0_wall + 60.030
                        peer_end = t_60
                    if fail_kind == "preview_errors":
                        counters["published"] = 20
                        counters["publish_errors"] = 1
                    elif fail_kind == "authority_refused":
                        counters["published"] = 20
                        counters["authority_refused"] = 1
                    else:
                        rcpt._committed = 1
                    clock["wall"] = close_at
                    rcpt.close()
                    flushed = await rcpt.flush_pending_failure(timeout_s=0.5)
                    if rcpt._snapshot_task is not None:
                        await rcpt._snapshot_task
                    assert flushed is True, (src, shape, delay_s, fail_kind, state)
                    assert state["attempts"] == 2, (src, shape, delay_s, fail_kind, state)
                    assert state["fids"][0] == state["fids"][1]
                    fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}"
                    assert fail_key in shared
                    assert json.loads(shared[fail_key])["failure_id"] == state["fids"][0]

                    check_ts = datetime.fromtimestamp(close_at, tz=timezone.utc) + timedelta(seconds=2)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _clean_rcpt(peer, peer_end - timedelta(seconds=60), peer_end)
                    )
                    _seed_live(shared, check_ts, 200)
                    res = run_dnpl_alert_check(
                        cls(),
                        now=check_ts,
                        ping_ok=lambda _e: True,
                        ping_fail=lambda _e: True,
                    )
                    assert res["status"] == "alert", (src, shape, delay_s, fail_kind, res)
                    assert res["category"] == expected_cat, (src, shape, delay_s, fail_kind, res)

    # Negative control: permanent immediate TimeoutError exhausts max_attempts, re-stashes, returns False.
    shared_neg: dict[str, str] = {}
    state_neg: dict = {"always_fail": True}
    cls_neg = _make_store_cls(shared_neg, state_neg)
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda _c=cls_neg: _c())
    clock_neg = {"wall": t0_wall + 0.010}
    counters_neg = {"published": 0, "publish_errors": 0, "authority_refused": 0, "revoked": 0}
    rcpt_neg = PreviewReceipt(
        "kalshi",
        counters=lambda _c=counters_neg: dict(_c),
        wall=lambda _clk=clock_neg: _clk["wall"],
        mono=lambda _clk=clock_neg: _clk["wall"],
    )
    rcpt_neg.roll()
    clock_neg["wall"] = t0_wall + 0.020
    counters_neg["publish_errors"] = 1
    clock_neg["wall"] = t0_wall + 0.030
    rcpt_neg.close()
    t_neg_start = time.monotonic()
    flushed_neg = await rcpt_neg.flush_pending_failure(timeout_s=0.5)
    elapsed_neg = time.monotonic() - t_neg_start
    assert flushed_neg is False
    assert state_neg["attempts"] == 3
    assert len(set(state_neg["fids"])) == 1
    assert rcpt_neg._pending_failure_snapshot is not None
    assert elapsed_neg < 0.35
    if rcpt_neg._snapshot_task is not None:
        await rcpt_neg._snapshot_task


@pytest.mark.asyncio
async def test_ws_shutdown_flush_raising_or_hanging_never_blocks_exit():
    """claude[bot] 6428842887 #1: raising or hanging flush_pending_failure never blocks WS exit."""
    import asyncio
    import contextlib
    import time
    from pathlib import Path

    tasks_dir = Path(__file__).resolve().parents[1] / "app" / "tasks"
    expected_block = (
        "with contextlib.suppress(Exception):\n"
        "                preview_receipt = getattr(blend_refresher, \"preview_receipt\", None)\n"
        "                if preview_receipt is not None:\n"
        "                    preview_receipt.close()\n"
        "                    flush_fail = getattr(preview_receipt, \"flush_pending_failure\", None)\n"
        "                    if flush_fail is not None:\n"
        "                        await asyncio.wait_for(flush_fail(), timeout=1.0)"
    )
    for filename in ("kalshi_ws.py", "polymarket_ws.py"):
        src = (tasks_dir / filename).read_text(encoding="utf-8")
        assert expected_block in src, filename

    async def _run_shutdown_guard(flush_coro_fn, *, timeout_s: float = 0.05) -> None:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(flush_coro_fn(), timeout=timeout_s)

    async def _raising_flush() -> bool:
        raise RuntimeError("boom during shutdown")

    async def _hanging_flush() -> bool:
        await asyncio.sleep(10.0)
        return True

    t0 = time.monotonic()
    await _run_shutdown_guard(_raising_flush)
    await _run_shutdown_guard(_hanging_flush)
    assert time.monotonic() - t0 < 0.25


def test_dnpl_monitor_inert_when_heartbeat_env_vars_unset(monkeypatch):
    """claude[bot] 6428842887 #4: monitor sends zero outbound HTTP pings when HEARTBEAT_URL_DNPL_* are unset."""
    import urllib.request

    for env_name in (
        HEARTBEAT_ENV_VAR,
        UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR,
        STARTUP_REBIND_HEARTBEAT_ENV_VAR,
    ):
        monkeypatch.delenv(env_name, raising=False)

    def _forbid_http(*_args, **_kwargs):
        pytest.fail("unexpected outbound HTTP call while HEARTBEAT_URL_DNPL_* env vars are unset")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_http)
    monkeypatch.setattr(hb_mod._NO_REDIRECT_OPENER, "open", _forbid_http)

    def _seed_clean_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(source: str, w_start: datetime, w_end: datetime, *, preview_errors: int = 0) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 20,
            "committed": 10,
            "preview_errors": preview_errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    reset_dnpl_alert_monitor_fallback_state()
    cli = _FakeRedis()
    t0 = T0.replace(microsecond=0)
    _seed_clean_live(cli.data, t0, 100)
    for s in ("kalshi", "polymarket"):
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
            _mk_rcpt(s, t0 - timedelta(seconds=60), t0)
        )
    healthy = run_dnpl_alert_check(cli, now=t0)
    assert healthy["ok_ping_sent"] is False
    assert healthy["fail_ping_delivered"] is False

    t1 = t0 + timedelta(seconds=60)
    _seed_clean_live(cli.data, t1, 140)
    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_mk_rcpt("kalshi", t0, t1, preview_errors=1))
    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_mk_rcpt("polymarket", t0, t1))
    alert = run_dnpl_alert_check(cli, now=t1)
    assert alert["status"] == "alert"
    assert alert["ok_ping_sent"] is False
    assert alert["fail_ping_delivered"] is False


def test_overlapping_polls_already_acked_retains_seen_failure_ids_through_recovery(monkeypatch):
    """Checker 7882395971: Lua return-3 merge and fallback SET must retain seen_failure_ids."""
    import threading
    import uuid

    # 1. Contract check on the actual Lua script text shipped to Redis.
    assert "local function merge_seen_ids(first, second)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "local function merge_cur_and_nxt_seen(cur_list, nxt_list)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "merged.seen_failure_ids = seen" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "if (type(cur.seen_failure_ids) == 'table' and #cur.seen_failure_ids > 0) or type(cur.sources) == 'table' then" in _MONITOR_STATE_ATOMIC_SET_LUA

    def _merge_seen_ids_py(first, second):
        merged: list[str] = []
        for seq in (first, second):
            if not isinstance(seq, list):
                continue
            for item in seq:
                if isinstance(item, str) and item:
                    if item in merged:
                        merged.remove(item)
                    merged.append(item)
        return merged[-32:] if merged else None

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emit_offset_ms: int = 10,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=emit_offset_ms)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + emit_offset_ms,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _OverlapLuaRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, before_eval=None):
            super().__init__()
            self.data = shared
            self._before_eval = before_eval

        def write_latch(self, snap: dict, fid: str) -> None:
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            if self._before_eval is not None:
                fn = self._before_eval
                self._before_eval = None
                fn()
            payload, _ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 1 and int(new_active) == 1:
                        self.data[key] = json.dumps(_ratchet_active_outage_evidence(cur, json.loads(payload)))
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged = dict(cur)
                    nxt = json.loads(payload)
                    merged["active_outage"] = True
                    merged["fail_acknowledged"] = True
                    merged["state_updated_at"] = nxt.get("state_updated_at", cur.get("state_updated_at"))
                    merged["state_updated_at_ms"] = nxt.get("state_updated_at_ms", cur.get("state_updated_at_ms"))
                    merged["state_token"] = nxt.get("state_token", cur.get("state_token"))
                    seen = _merge_seen_ids_py(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                    if seen is not None:
                        merged["seen_failure_ids"] = seen
                    self.data[key] = json.dumps(_merge_acked_outage_state(merged, nxt))
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0 or (old_acked == 0 and old_tok != str(expected_tok)) or (old_outage_id and str(new_outage_id) != old_outage_id):
                        return 2
                if old_active == 1 and int(new_active) == 1:
                    self.data[key] = json.dumps(_ratchet_active_outage_evidence(json.loads(payload), cur))
                    return 1
                if cur.get("seen_failure_ids"):
                    nxt = json.loads(payload)
                    seen = _merge_seen_ids_py(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                    if seen is not None:
                        nxt["seen_failure_ids"] = seen
                    self.data[key] = json.dumps(nxt)
                    return 1
            self.data[key] = payload
            return 1

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_240 = t0 + timedelta(seconds=240)
    t_300 = t0 + timedelta(seconds=300)

    for first_src in ("kalshi", "polymarket"):
        for second_src in ("kalshi", "polymarket"):
            peer_second = "polymarket" if second_src == "kalshi" else "kalshi"
            peer_first = "polymarket" if first_src == "kalshi" else "kalshi"
            for fail_kind, f_kw in (
                ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", {"published": 0, "committed": 10}),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                pings: list[str] = []

                def _ok(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("ok")
                    return True

                def _fail(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("fail")
                    return True

                base_cli = _OverlapLuaRedis(shared)
                # Warm both feeds through T0.
                for idx, off in enumerate((-120, -60, 0)):
                    ts = t0 + timedelta(seconds=off)
                    _seed_live(shared, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        base_cli.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), f"warm-{idx}-{s}")
                    run_dnpl_alert_check(base_cli, now=ts, ping_ok=_ok, ping_fail=_fail)
                pings.clear()

                # Ack first error at +60.100.
                _seed_live(shared, t_60 + timedelta(milliseconds=100), 180)
                base_cli.write_latch(_mk_rcpt(first_src, t0, t_60, preview_errors=1), f"fid1-{first_src}")
                base_cli.write_latch(_mk_rcpt(peer_first, t0, t_60), "")
                r1 = run_dnpl_alert_check(base_cli, now=t_60 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r1["status"] == "alert" and pings == ["fail"]

                # Pause overlapping monitor X at +120.004 just before persisting.
                x_entered = threading.Event()
                x_release = threading.Event()
                x_cli = _OverlapLuaRedis(shared, before_eval=lambda _e=x_entered, _r=x_release: (_e.set(), _r.wait(timeout=5.0)))
                x_res: dict = {}
                t_x = threading.Thread(
                    target=lambda: x_res.update(
                        run_dnpl_alert_check(x_cli, now=t_120 + timedelta(milliseconds=4), ping_ok=_ok, ping_fail=_fail)
                    )
                )
                t_x.start()
                assert x_entered.wait(timeout=5.0)

                # Roll producer A's second failed minute at +120.005 (applied, reply lost).
                second_fid = uuid.uuid4().hex
                fail_snap = _mk_rcpt(second_src, t_60, t_120, emit_offset_ms=5, **f_kw)
                base_cli.write_latch(fail_snap, second_fid)

                # Start monitor Y at +120.006, pause right before eval so X persists first -> Y gets return 3.
                y_entered = threading.Event()
                y_release = threading.Event()
                y_cli = _OverlapLuaRedis(shared, before_eval=lambda _e=y_entered, _r=y_release: (_e.set(), _r.wait(timeout=5.0)))
                y_res: dict = {}
                t_y = threading.Thread(
                    target=lambda: y_res.update(
                        run_dnpl_alert_check(y_cli, now=t_120 + timedelta(milliseconds=6), ping_ok=_ok, ping_fail=_fail)
                    )
                )
                t_y.start()
                assert y_entered.wait(timeout=5.0)

                x_release.set()
                t_x.join(timeout=5.0)
                y_release.set()
                t_y.join(timeout=5.0)
                assert not t_x.is_alive() and not t_y.is_alive()

                # Second failure ID must survive in Redis seen_failure_ids even after latch is cleared.
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{second_src}" not in shared
                saved_mid = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                assert second_fid in saved_mid.get("seen_failure_ids", []), (first_src, second_src, fail_kind, saved_mid)

                # Clean receipts at +180 and +240 recover cleanly at +240.100.
                for w_s, w_e, poll_at, cnt in (
                    (t_120, t_180, t_180 + timedelta(milliseconds=100), 260),
                    (t_180, t_240, t_240 + timedelta(milliseconds=100), 300),
                ):
                    _seed_live(shared, poll_at, cnt)
                    base_cli.write_latch(_mk_rcpt(second_src, w_s, w_e), "")
                    base_cli.write_latch(_mk_rcpt(peer_second, w_s, w_e), "")
                    rec = run_dnpl_alert_check(base_cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                    if poll_at > t_240:
                        assert rec["status"] == "ok" and rec["ok_ping_sent"] is True

                # Delayed producer retry at +240.200 re-applies the SAME second_fid; +300.100 must NOT replay FAIL.
                base_cli.write_latch(fail_snap, second_fid)
                _seed_live(shared, t_300 + timedelta(milliseconds=100), 340)
                base_cli.write_latch(_mk_rcpt(second_src, t_240, t_300), "")
                base_cli.write_latch(_mk_rcpt(peer_second, t_240, t_300), "")
                r_after = run_dnpl_alert_check(base_cli, now=t_300 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_after["status"] == "ok", (first_src, second_src, fail_kind, r_after)
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{second_src}" not in shared
                expected_fails = 2 if fail_kind == "committed_only" else 1
                assert pings == ["fail"] * expected_fails + ["ok", "ok"], (first_src, second_src, fail_kind, pings)


def test_full_seen_failure_ids_history_delayed_writer_never_evicts_newest_id(monkeypatch):
    """Checker 7882602469: delayed writer repeating a full 32-slot history never evicts newest ID."""
    import threading
    import uuid
    from app.utils.dnpl_alert_monitor import _merge_seen_failure_ids

    # 1. Unit checks: append-only merge + Lua script contract.
    old_32 = [f"id-{i}" for i in range(32)]
    cur_32 = old_32[1:] + ["new-id"]
    merged = _merge_seen_failure_ids(cur_32, old_32)
    assert len(merged) == 32
    assert "new-id" in merged
    assert "not present[item]" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "ARGV[10]" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)" in _MONITOR_STATE_ATOMIC_SET_LUA

    def _merge_seen_ids_py(first, second):
        merged_ids: list[str] = []
        present: set[str] = set()
        for seq in (first, second):
            if not isinstance(seq, list):
                continue
            for item in seq:
                if isinstance(item, str) and item and item not in present:
                    present.add(item)
                    merged_ids.append(item)
        return merged_ids[-32:] if merged_ids else None

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emit_offset_ms: int = 10,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=emit_offset_ms)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + emit_offset_ms,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _FullHistoryRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str, before_write=None):
            super().__init__()
            self.data = shared
            self._backend = backend
            self._before_write = before_write
            if backend == "python":
                # Omit eval so monitor exercises its pure-Python CAS fallback directly.
                self.eval = None  # type: ignore[assignment]

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            if key == MONITOR_STATE_REDIS_KEY and self._before_write is not None and self._backend == "python":
                fn = self._before_write
                self._before_write = None
                fn()
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def write_latch(self, snap: dict, fid: str) -> None:
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            if self._before_write is not None:
                fn = self._before_write
                self._before_write = None
                fn()
            payload, _ttl_s, new_ms, new_active, expected_tok, new_epoch, new_acked = args[:7]
            new_outage_id = args[7] if len(args) > 7 else ""
            new_fp = args[8] if len(args) > 8 else ""
            new_seen_raw = args[9] if len(args) > 9 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None

            def _merge_cur_nxt(cur_list, nxt_list):
                if explicit_new_seen is not None and isinstance(cur_list, list) and cur_list:
                    return _merge_seen_ids_py(cur_list, explicit_new_seen)
                return _merge_seen_ids_py(cur_list, nxt_list)

            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_epoch = int(cur.get("fail_retry_epoch") or 0)
                if int(new_epoch) < old_epoch:
                    if old_active == 1 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        rat = _ratchet_active_outage_evidence(cur, nxt, incoming_seen_ids=explicit_new_seen)
                        seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                        if seen is not None:
                            rat["seen_failure_ids"] = seen
                        self.data[key] = json.dumps(rat)
                    return 0
                old_ms = int(cur.get("state_updated_at_ms") or 0)
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0 and (str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok)):
                    return 0
                if old_active == 1 and int(new_active) == 0 and not _healthy_clears_active_outage(cur, json.loads(payload)):
                    return 0
                if int(new_ms) < old_ms:
                    if old_active == 1 and int(new_active) == 1:
                        nxt = json.loads(payload)
                        rat = _ratchet_active_outage_evidence(cur, nxt, incoming_seen_ids=explicit_new_seen)
                        seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                        if seen is not None:
                            rat["seen_failure_ids"] = seen
                        self.data[key] = json.dumps(rat)
                    return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    nxt = json.loads(payload)
                    merged_doc = _merge_acked_outage_state(cur, nxt, incoming_seen_ids=explicit_new_seen)
                    seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                    if seen is not None:
                        merged_doc["seen_failure_ids"] = seen
                    self.data[key] = json.dumps(merged_doc)
                    return 3
                if int(new_active) == 1 and int(new_acked) == 1:
                    if old_active == 0 or (old_acked == 0 and old_tok != str(expected_tok)) or (old_outage_id and str(new_outage_id) != old_outage_id):
                        return 2
                if int(new_ms) == old_ms:
                    from app.utils.dnpl_alert_monitor import (
                        _ESCALATION_OVER_PREVIEW_ERRORS,
                        _NON_STOP_WARNING_CATEGORIES,
                    )
                    nxt_e = json.loads(payload)
                    old_cat = cur.get("outage_category")
                    same_ms_escalation = (
                        old_active == 1
                        and old_acked == 1
                        and int(new_active) == 1
                        and int(new_acked) == 0
                        and old_cat in _NON_STOP_WARNING_CATEGORIES
                        and nxt_e.get("outage_category") in _ESCALATION_OVER_PREVIEW_ERRORS
                    )
                    if not (old_active == 0 and int(new_active) == 1 and int(new_acked) == 0) and not same_ms_escalation:
                        if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                            if old_active == 1 and int(new_active) == 1:
                                rat = _ratchet_active_outage_evidence(cur, nxt_e, incoming_seen_ids=explicit_new_seen)
                                seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt_e.get("seen_failure_ids"))
                                if seen is not None:
                                    rat["seen_failure_ids"] = seen
                                self.data[key] = json.dumps(rat)
                            return 0
                if old_active == 1 and int(new_active) == 1:
                    nxt = json.loads(payload)
                    rat = _ratchet_active_outage_evidence(nxt, cur, incoming_seen_ids=explicit_new_seen, cur_is_donor=True)
                    seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                    if seen is not None:
                        rat["seen_failure_ids"] = seen
                    self.data[key] = json.dumps(rat)
                    return 1
                if cur.get("seen_failure_ids"):
                    nxt = json.loads(payload)
                    seen = _merge_cur_nxt(cur.get("seen_failure_ids"), nxt.get("seen_failure_ids"))
                    if seen is not None:
                        nxt["seen_failure_ids"] = seen
                    self.data[key] = json.dumps(nxt)
                    return 1
            self.data[key] = payload
            return 1

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_240 = t0 + timedelta(seconds=240)
    t_300 = t0 + timedelta(seconds=300)

    for backend in ("python", "lua"):
        for first_src in ("kalshi", "polymarket"):
            for second_src in ("kalshi", "polymarket"):
                peer_first = "polymarket" if first_src == "kalshi" else "kalshi"
                peer_second = "polymarket" if second_src == "kalshi" else "kalshi"
                for fail_kind, f_kw in (
                    ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                    ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                    ("committed_only", {"published": 0, "committed": 10}),
                ):
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    pings: list[str] = []

                    def _ok(_e: str, _p: list[str] = pings) -> bool:
                        _p.append("ok")
                        return True

                    def _fail(_e: str, _p: list[str] = pings) -> bool:
                        _p.append("fail")
                        return True

                    cli = _FullHistoryRedis(shared, backend=backend)
                    # Warm both feeds through T0.
                    for idx, off in enumerate((-120, -60, 0)):
                        ts = t0 + timedelta(seconds=off)
                        _seed_live(shared, ts, 100 + idx * 20)
                        for s in ("kalshi", "polymarket"):
                            cli.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
                        run_dnpl_alert_check(cli, now=ts, ping_ok=_ok, ping_fail=_fail)
                    # Pre-fill 31 prior seen IDs so the +60.100 ack fills all 32 slots.
                    st = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    st["seen_failure_ids"] = [f"prior-{i}" for i in range(31)]
                    shared[MONITOR_STATE_REDIS_KEY] = json.dumps(st)
                    pings.clear()

                    # Ack outage at +60.100 -> 32/32 slots full.
                    _seed_live(shared, t_60 + timedelta(milliseconds=100), 180)
                    cli.write_latch(_mk_rcpt(first_src, t0, t_60, preview_errors=1), "fid-slot-32")
                    cli.write_latch(_mk_rcpt(peer_first, t0, t_60), "")
                    r1 = run_dnpl_alert_check(cli, now=t_60 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                    assert r1["status"] == "alert" and pings == ["fail"]
                    assert len(json.loads(shared[MONITOR_STATE_REDIS_KEY])["seen_failure_ids"]) == 32

                    # Start X at +120.00465 (holds old 32-slot list), pause just before write.
                    x_entered = threading.Event()
                    x_release = threading.Event()
                    x_cli = _FullHistoryRedis(
                        shared,
                        backend=backend,
                        before_write=lambda _e=x_entered, _r=x_release: (_e.set(), _r.wait(timeout=5.0)),
                    )
                    x_res: dict = {}
                    t_x = threading.Thread(
                        target=lambda: x_res.update(
                            run_dnpl_alert_check(
                                x_cli,
                                now=t_120 + timedelta(microseconds=4650),
                                ping_ok=_ok,
                                ping_fail=_fail,
                            )
                        )
                    )
                    t_x.start()
                    assert x_entered.wait(timeout=5.0)

                    # At +120.005 apply new failed minute (reply lost).
                    new_fid = uuid.uuid4().hex
                    fail_snap = _mk_rcpt(second_src, t_60, t_120, emit_offset_ms=5, **f_kw)
                    cli.write_latch(fail_snap, new_fid)

                    # Run Y at +120.00535 all the way through persistence -> retains new_fid & clears latch.
                    run_dnpl_alert_check(
                        cli,
                        now=t_120 + timedelta(microseconds=5350),
                        ping_ok=_ok,
                        ping_fail=_fail,
                    )
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{second_src}" not in shared
                    assert new_fid in json.loads(shared[MONITOR_STATE_REDIS_KEY])["seen_failure_ids"]

                    # Finish X (writes last at same rounded ms) -> new_fid MUST NOT be evicted!
                    x_release.set()
                    t_x.join(timeout=5.0)
                    assert not t_x.is_alive()
                    saved_after_x = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert new_fid in saved_after_x["seen_failure_ids"], (backend, first_src, second_src, fail_kind)

                    # Recover cleanly at +180 and +240 (+240.100 sends OK).
                    for w_s, w_e, poll_at, cnt in (
                        (t_120, t_180, t_180 + timedelta(milliseconds=100), 260),
                        (t_180, t_240, t_240 + timedelta(milliseconds=100), 300),
                    ):
                        _seed_live(shared, poll_at, cnt)
                        cli.write_latch(_mk_rcpt(second_src, w_s, w_e), "")
                        cli.write_latch(_mk_rcpt(peer_second, w_s, w_e), "")
                        rec = run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                        if poll_at > t_240:
                            assert rec["status"] == "ok" and rec["ok_ping_sent"] is True

                    # Delayed retry at +240.200 writes same new_fid; +300.100 must NOT replay FAIL.
                    cli.write_latch(fail_snap, new_fid)
                    _seed_live(shared, t_300 + timedelta(milliseconds=100), 340)
                    cli.write_latch(_mk_rcpt(second_src, t_240, t_300), "")
                    cli.write_latch(_mk_rcpt(peer_second, t_240, t_300), "")
                    r_after = run_dnpl_alert_check(cli, now=t_300 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                    assert r_after["status"] == "ok", (backend, first_src, second_src, fail_kind, r_after)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{second_src}" not in shared
                    expected_fails = 2 if fail_kind == "committed_only" else 1
                    assert pings == ["fail"] * expected_fails + ["ok", "ok"], (backend, first_src, second_src, fail_kind, pings)


def test_late_retry_after_32_intervening_failures_suppressed_without_losing_unseen_alerts(monkeypatch):
    """Coordinator 7883021478 / Checker 7882927616: suppress late retries past 32-ID cap via per-source watermark."""
    import uuid
    from app.utils.dnpl_alert_monitor import _SEEN_FAILURE_IDS_MAX, _merge_observed_watermarks

    assert _SEEN_FAILURE_IDS_MAX == 32
    assert "local function merge_observed_watermarks(target, donor, cur_is_donor)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "last_observed_failure_end" in _MONITOR_STATE_ATOMIC_SET_LUA

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emit_offset_ms: int = 10,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=emit_offset_ms)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + emit_offset_ms,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _WatermarkRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def write_latch(self, snap: dict, fid: str) -> None:
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if fid and should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, _expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)

    # Case 1: Checker 7882927616 — 32 distinct intervening failures across both feeds.
    for backend in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, f_kw in (
                ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", {"published": 0, "committed": 10}),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                pings: list[str] = []

                def _ok(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("ok")
                    return True

                def _fail(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("fail")
                    return True

                cli = _WatermarkRedis(shared, backend=backend)
                for idx, off in enumerate((-120, -60, 0)):
                    ts = t0 + timedelta(seconds=off)
                    _seed_live(shared, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        cli.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
                    run_dnpl_alert_check(cli, now=ts, ping_ok=_ok, ping_fail=_fail)
                pings.clear()

                # Original failed minute at +60 (reply lost on producer).
                t_60 = t0 + timedelta(seconds=60)
                orig_fid = f"orig-{uuid.uuid4().hex}"
                orig_snap = _mk_rcpt(src, t0, t_60, emit_offset_ms=10, **f_kw)
                cli.write_latch(orig_snap, orig_fid)
                cli.write_latch(_mk_rcpt(peer, t0, t_60), "")
                _seed_live(shared, t_60 + timedelta(milliseconds=100), 180)
                r1 = run_dnpl_alert_check(cli, now=t_60 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r1["status"] == "alert" and pings == ["fail"]

                # 16 minutes x 2 sources = 32 distinct newer failures (+120 .. +1020).
                for m in range(2, 18):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 180 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e, preview_errors=1), f"mid-{m}-{src}")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e, preview_errors=1), f"mid-{m}-{peer}")
                    run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)

                # Two clean minutes -> OK at +1140.100.
                for m in (18, 19):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 600 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    rec = run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                    if m == 19:
                        assert rec["status"] == "ok" and rec["ok_ping_sent"] is True
                assert orig_fid not in json.loads(shared[MONITOR_STATE_REDIS_KEY])["seen_failure_ids"]

                # Delayed retry of original +60 failure at +1200.020 -> suppressed, latch cleared, OK!
                cli.write_latch(orig_snap, orig_fid)
                t_1140 = t0 + timedelta(seconds=1140)
                t_1200 = t0 + timedelta(seconds=1200)
                _seed_live(shared, t_1200 + timedelta(milliseconds=100), 1100)
                cli.write_latch(_mk_rcpt(src, t_1140, t_1200), "")
                cli.write_latch(_mk_rcpt(peer, t_1140, t_1200), "")
                r_late = run_dnpl_alert_check(cli, now=t_1200 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_late["status"] == "ok", (backend, src, fail_kind, r_late)
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in shared
                assert pings == ["fail", "ok", "ok"], (backend, src, fail_kind, pings)

                # Case 3a: genuinely unseen NEW failure at +1260 (f_end > prev_obs_end) STILL alerts.
                t_1260 = t0 + timedelta(seconds=1260)
                cli.write_latch(_mk_rcpt(src, t_1200, t_1260, **f_kw), f"genuine-new-{uuid.uuid4().hex}")
                cli.write_latch(_mk_rcpt(peer, t_1200, t_1260), "")
                _seed_live(shared, t_1260 + timedelta(milliseconds=100), 1200)
                r_new = run_dnpl_alert_check(cli, now=t_1260 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_new["status"] == "alert", (backend, src, fail_kind, r_new)

    # Case 2: 33 intervening failures solely on sibling source (Polymarket) evict Kalshi's orig_fid.
    reset_dnpl_alert_monitor_fallback_state()
    shared2: dict[str, str] = {}
    pings2: list[str] = []
    cli2 = _WatermarkRedis(shared2, backend="lua")
    for idx, off in enumerate((-120, -60, 0)):
        ts = t0 + timedelta(seconds=off)
        _seed_live(shared2, ts, 100 + idx * 20)
        for s in ("kalshi", "polymarket"):
            cli2.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
        run_dnpl_alert_check(cli2, now=ts, ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    pings2.clear()
    k_orig_fid = "k-orig-sibling-evict"
    k_orig_snap = _mk_rcpt("kalshi", t0, t0 + timedelta(seconds=60), preview_errors=1)
    cli2.write_latch(k_orig_snap, k_orig_fid)
    cli2.write_latch(_mk_rcpt("polymarket", t0, t0 + timedelta(seconds=60)), "")
    _seed_live(shared2, t0 + timedelta(seconds=60, milliseconds=100), 180)
    run_dnpl_alert_check(cli2, now=t0 + timedelta(seconds=60, milliseconds=100), ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    for m in range(2, 35):
        w_s = t0 + timedelta(seconds=(m - 1) * 60)
        w_e = t0 + timedelta(seconds=m * 60)
        poll_at = w_e + timedelta(milliseconds=100)
        _seed_live(shared2, poll_at, 180 + m * 20)
        cli2.write_latch(_mk_rcpt("kalshi", w_s, w_e), "")
        cli2.write_latch(_mk_rcpt("polymarket", w_s, w_e, preview_errors=1), f"poly-{m}")
        run_dnpl_alert_check(cli2, now=poll_at, ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    for m in (35, 36):
        w_s = t0 + timedelta(seconds=(m - 1) * 60)
        w_e = t0 + timedelta(seconds=m * 60)
        poll_at = w_e + timedelta(milliseconds=100)
        _seed_live(shared2, poll_at, 1000 + m * 20)
        cli2.write_latch(_mk_rcpt("kalshi", w_s, w_e), "")
        cli2.write_latch(_mk_rcpt("polymarket", w_s, w_e), "")
        run_dnpl_alert_check(cli2, now=poll_at, ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    assert k_orig_fid not in json.loads(shared2[MONITOR_STATE_REDIS_KEY])["seen_failure_ids"]
    cli2.write_latch(k_orig_snap, k_orig_fid)
    t_37 = t0 + timedelta(seconds=37 * 60)
    _seed_live(shared2, t_37 + timedelta(milliseconds=100), 2000)
    cli2.write_latch(_mk_rcpt("kalshi", t_37 - timedelta(seconds=60), t_37), "")
    cli2.write_latch(_mk_rcpt("polymarket", t_37 - timedelta(seconds=60), t_37), "")
    rk_late = run_dnpl_alert_check(cli2, now=t_37 + timedelta(milliseconds=100), ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    assert rk_late["status"] == "ok"
    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" not in shared2
    # Case 3b: genuine distinct failure_id at SAME f_end (+60) STILL alerts!
    cli2.write_latch(k_orig_snap, "k-distinct-same-end")
    rk_same = run_dnpl_alert_check(cli2, now=t_37 + timedelta(seconds=60), ping_ok=lambda _e: (pings2.append("ok") or True), ping_fail=lambda _e: (pings2.append("fail") or True))
    assert rk_same["status"] == "alert"

    # Case 3c: delayed unseen failure at +60 arriving behind clean minutes (prev_obs_end is None) alerts!
    reset_dnpl_alert_monitor_fallback_state()
    shared3: dict[str, str] = {}
    cli3 = _WatermarkRedis(shared3, backend="lua")
    for idx, off in enumerate((-120, -60, 0, 60)):
        ts = t0 + timedelta(seconds=off)
        _seed_live(shared3, ts, 100 + idx * 20)
        for s in ("kalshi", "polymarket"):
            cli3.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
        run_dnpl_alert_check(cli3, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    cli3.write_latch(_mk_rcpt("kalshi", t0, t0 + timedelta(seconds=60), preview_errors=1), "k-delayed-first")
    _seed_live(shared3, t0 + timedelta(seconds=120), 220)
    cli3.write_latch(_mk_rcpt("kalshi", t0 + timedelta(seconds=60), t0 + timedelta(seconds=120)), "")
    cli3.write_latch(_mk_rcpt("polymarket", t0 + timedelta(seconds=60), t0 + timedelta(seconds=120)), "")
    r3 = run_dnpl_alert_check(cli3, now=t0 + timedelta(seconds=120), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r3["status"] == "alert"


def test_separate_earlier_unseen_incident_alerts_while_covered_interval_stays_quiet(monkeypatch):
    """Checker 7883345629: distinguish a distinct earlier unseen incident from an already-covered interval."""
    from app.utils.dnpl_alert_monitor import _SEEN_FAILURE_IDS_MAX, _merge_observed_watermarks

    assert _SEEN_FAILURE_IDS_MAX == 32
    assert "local function merge_observed_windows(a, b)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "observed_failure_windows" in _MONITOR_STATE_ATOMIC_SET_LUA

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _WindowRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def write_latch(self, snap: dict, fid: str) -> None:
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if fid and should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, _expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)

    for backend in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, f_kw in (
                ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", {"published": 0, "committed": 10}),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                pings: list[str] = []

                def _ok(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("ok")
                    return True

                def _fail(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("fail")
                    return True

                cli = _WindowRedis(shared, backend=backend)
                for idx, off in enumerate((-120, -60, 0)):
                    ts = t0 + timedelta(seconds=off)
                    _seed_live(shared, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        cli.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
                    run_dnpl_alert_check(cli, now=ts, ping_ok=_ok, ping_fail=_fail)

                # Hold unseen [0, +60] failure; supply clean +60, +120, +180 receipts.
                for m in (1, 2, 3):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 180 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    r_clean = run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                    assert r_clean["status"] == "ok"

                # Fail same feed at [+180, +240] and ack alert.
                t_180 = t0 + timedelta(seconds=180)
                t_240 = t0 + timedelta(seconds=240)
                cli.write_latch(_mk_rcpt(src, t_180, t_240, **f_kw), f"inc240-{src}")
                cli.write_latch(_mk_rcpt(peer, t_180, t_240), "")
                _seed_live(shared, t_240 + timedelta(milliseconds=100), 300)
                pings.clear()
                r_240 = run_dnpl_alert_check(cli, now=t_240 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_240["status"] == "alert" and pings == ["fail"]

                # Clean +300 and +360 recover OK.
                for m in (5, 6):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 300 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    rec = run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                    if m == 6:
                        assert rec["status"] == "ok" and rec["ok_ping_sent"] is True

                # Now deliver the SEPARATE unseen [0, +60] incident to the empty latch -> MUST ALERT!
                t_60 = t0 + timedelta(seconds=60)
                t_360 = t0 + timedelta(seconds=360)
                t_420 = t0 + timedelta(seconds=420)
                cli.write_latch(_mk_rcpt(src, t0, t_60, **f_kw), f"unseen60-{src}")
                cli.write_latch(_mk_rcpt(src, t_360, t_420), "")
                cli.write_latch(_mk_rcpt(peer, t_360, t_420), "")
                _seed_live(shared, t_420 + timedelta(milliseconds=100), 500)
                r_420 = run_dnpl_alert_check(cli, now=t_420 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_420["status"] == "alert", (backend, src, fail_kind, r_420)
                assert r_420["fail_ping_delivered"] is True
                assert pings == ["fail", "ok", "fail"], (backend, src, fail_kind, pings)

                # Covered partial [+180, +239.8] inside already-observed [+180, +240] stays quiet after recovery.
                for m in (8, 9):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 500 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                t_540 = t0 + timedelta(seconds=540)
                t_600 = t0 + timedelta(seconds=600)
                partial_covered = _mk_rcpt(src, t_180, t_240 - timedelta(milliseconds=200), **f_kw)
                cli.write_latch(partial_covered, f"partial-covered-{src}")
                cli.write_latch(_mk_rcpt(src, t_540, t_600), "")
                cli.write_latch(_mk_rcpt(peer, t_540, t_600), "")
                _seed_live(shared, t_600 + timedelta(milliseconds=100), 750)
                r_cov = run_dnpl_alert_check(cli, now=t_600 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_cov["status"] == "ok", (backend, src, fail_kind, r_cov)
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in shared


def test_concurrent_writers_older_interval_boundary_id_preserved(monkeypatch):
    """Checker 7883763819 / Coordinator 7883874745: retain bounded end IDs on disjoint intervals."""
    from app.utils.dnpl_alert_monitor import (
        _OBSERVED_FAILURE_WINDOWS_MAX,
        _OBSERVED_WINDOW_END_IDS_MAX,
        _SEEN_FAILURE_IDS_MAX,
        _merge_observed_failure_windows,
        _merge_observed_watermarks,
    )

    assert _SEEN_FAILURE_IDS_MAX == 32
    assert _OBSERVED_FAILURE_WINDOWS_MAX == 16
    assert _OBSERVED_WINDOW_END_IDS_MAX == 8
    assert "local function merge_end_ids(first, second)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "local function merge_observed_windows(a, b)" in _MONITOR_STATE_ATOMIC_SET_LUA

    t0 = T0.replace(microsecond=0)

    def _iso(sec: float) -> str:
        return (t0 + timedelta(seconds=sec)).isoformat()

    # Coalescing, legacy 2-element compatibility, and delayed-donor append-only priority.
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60), ["id-a"]]],
        [[_iso(60), _iso(120), ["id-b"]]],
    ) == [[_iso(0), _iso(120), ["id-b"]]]
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60), ["id-a"]]],
        [[_iso(30), _iso(60), ["id-b"]]],
    ) == [[_iso(0), _iso(60), ["id-a", "id-b"]]]
    # Legacy 2-element saved state merges safely in both orders without wiping IDs.
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60)]],
        [[_iso(0), _iso(60), ["id-a"]]],
    ) == [[_iso(0), _iso(60), ["id-a"]]]
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60), ["id-a"]]],
        [[_iso(0), _iso(60)]],
    ) == [[_iso(0), _iso(60), ["id-a"]]]
    assert _merge_observed_failure_windows([[_iso(0), _iso(60)]]) == [[_iso(0), _iso(60)]]
    # Non-string / empty IDs are filtered out; empty list serializes as legacy 2-element.
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60), ["", None, 123, "ok-id"]]],
    ) == [[_iso(0), _iso(60), ["ok-id"]]]
    assert _merge_observed_failure_windows(
        [[_iso(0), _iso(60), ["", None]]],
    ) == [[_iso(0), _iso(60)]]
    # Delayed donor repeating older IDs must never evict current state's newest ID (same or different start).
    cur_full = [f"id-{i}" for i in range(1, 9)]
    donor_old = [f"id-{i}" for i in range(1, 8)]
    merged_same_start = _merge_observed_failure_windows(
        [[_iso(0), _iso(60), cur_full]],
        [[_iso(0), _iso(60), donor_old]],
    )
    assert merged_same_start == [[_iso(0), _iso(60), cur_full]]
    merged_diff_start = _merge_observed_failure_windows(
        [[_iso(30), _iso(60), cur_full]],
        [[_iso(0), _iso(60), donor_old]],
    )
    assert merged_diff_start == [[_iso(0), _iso(60), cur_full]]
    # Cap enforcement: <= 8 end IDs and <= 16 intervals.
    capped_ids = _merge_observed_failure_windows(
        [[_iso(0), _iso(60), [f"e-{i}" for i in range(1, 12)]]],
    )
    assert len(capped_ids[0][2]) == 8
    assert capped_ids[0][2] == [f"e-{i}" for i in range(4, 12)]
    capped_wins = _merge_observed_failure_windows(
        [[_iso(i * 120), _iso(i * 120 + 60), [f"w-{i}"]] for i in range(20)],
    )
    assert len(capped_wins) == 16
    assert capped_wins[0][2] == ["w-4"]
    assert capped_wins[-1][2] == ["w-19"]

    def _seed_live(store: dict[str, str], ts: datetime, count: int) -> None:
        for idx, s in enumerate(("kalshi", "polymarket")):
            store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count + idx * 100,
                "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
        authority_refused: int = 0,
    ) -> dict:
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": authority_refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (w_end + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _BoundaryRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def write_latch(self, snap: dict, fid: str) -> None:
            fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{snap['source']}"
            if fid and should_replace_preview_receipt_failure(self.data.get(fail_key), snap):
                self.data[fail_key] = json.dumps({**snap, "failure_id": fid})
            key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{snap['source']}"
            if should_replace_preview_receipt(self.data.get(key), snap):
                self.data[key] = json.dumps(snap)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                expected_id = str(args[0] or "")
                cur_raw = self.data.get(key)
                if cur_raw is None or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if str(cur.get("failure_id") or "") != expected_id:
                    return 0
                self.data.pop(key, None)
                return 1
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, _expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    for backend in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for fail_kind, f_kw in (
                ("preview_errors", {"published": 20, "committed": 10, "preview_errors": 1}),
                ("authority_refused", {"published": 20, "committed": 10, "authority_refused": 1}),
                ("committed_only", {"published": 0, "committed": 10}),
            ):
                reset_dnpl_alert_monitor_fallback_state()
                shared: dict[str, str] = {}
                pings: list[str] = []

                def _ok(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("ok")
                    return True

                def _fail(_e: str, _p: list[str] = pings) -> bool:
                    _p.append("fail")
                    return True

                cli = _BoundaryRedis(shared, backend=backend)
                for idx, off in enumerate((-120, -60, 0)):
                    ts = t0 + timedelta(seconds=off)
                    _seed_live(shared, ts, 100 + idx * 20)
                    for s in ("kalshi", "polymarket"):
                        cli.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
                    run_dnpl_alert_check(cli, now=ts, ping_ok=_ok, ping_fail=_fail)

                # Writer A fails at [0, +60]; alert acknowledged at +60.1.
                t_60 = t0 + timedelta(seconds=60)
                a_snap = _mk_rcpt(src, t0, t_60, **f_kw)
                a_fid = f"writer-a-60-{src}"
                cli.write_latch(a_snap, a_fid)
                cli.write_latch(_mk_rcpt(peer, t0, t_60), "")
                _seed_live(shared, t_60 + timedelta(milliseconds=100), 200)
                pings.clear()
                r_a = run_dnpl_alert_check(cli, now=t_60 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_a["status"] == "alert" and pings == ["fail"]

                # Independent writer B reports clean +120, then fails +180..+1080 (16 IDs).
                # Peer fails +120..+1020 (16 IDs). Total = 32 later IDs, evicting a_fid.
                for m in range(2, 19):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 200 + m * 20)
                    if m >= 3:
                        cli.write_latch(_mk_rcpt(src, w_s, w_e, **f_kw), f"writer-b-{m}-{src}")
                    else:
                        cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    if m <= 17:
                        cli.write_latch(_mk_rcpt(peer, w_s, w_e, **f_kw), f"peer-{m}-{peer}")
                    else:
                        cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)

                # Both clean at +1140 and +1200 -> OK recovery.
                for m in (19, 20):
                    w_s = t0 + timedelta(seconds=(m - 1) * 60)
                    w_e = t0 + timedelta(seconds=m * 60)
                    poll_at = w_e + timedelta(milliseconds=100)
                    _seed_live(shared, poll_at, 600 + m * 20)
                    cli.write_latch(_mk_rcpt(src, w_s, w_e), "")
                    cli.write_latch(_mk_rcpt(peer, w_s, w_e), "")
                    rec = run_dnpl_alert_check(cli, now=poll_at, ping_ok=_ok, ping_fail=_fail)
                    if m == 20:
                        assert rec["status"] == "ok" and rec["ok_ping_sent"] is True

                saved = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                assert a_fid not in saved["seen_failure_ids"]
                assert saved["sources"][src]["last_observed_failure_id"] != a_fid
                src_wins = saved["sources"][src]["observed_failure_windows"]
                assert len(src_wins) == 2
                assert src_wins[0][1] == t_60.isoformat()
                assert a_fid in src_wins[0][2]

                # Writer A retries identical ID at +1260.02 -> MUST stay quiet at +1260.1!
                t_1200 = t0 + timedelta(seconds=1200)
                t_1260 = t0 + timedelta(seconds=1260)
                cli.write_latch(a_snap, a_fid)
                cli.write_latch(_mk_rcpt(src, t_1200, t_1260), "")
                cli.write_latch(_mk_rcpt(peer, t_1200, t_1260), "")
                _seed_live(shared, t_1260 + timedelta(milliseconds=100), 1100)
                pings_before = len(pings)
                r_retry = run_dnpl_alert_check(cli, now=t_1260 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_retry["status"] == "ok", (backend, src, fail_kind, r_retry)
                assert "fail" not in pings[pings_before:]
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in shared

                # Control: distinct failure_id ending at exact same +60 MUST STILL ALERT!
                t_1320 = t0 + timedelta(seconds=1320)
                distinct_fid = f"distinct-same-end-60-{src}"
                cli.write_latch(a_snap, distinct_fid)
                cli.write_latch(_mk_rcpt(src, t_1260, t_1320), "")
                cli.write_latch(_mk_rcpt(peer, t_1260, t_1320), "")
                _seed_live(shared, t_1320 + timedelta(milliseconds=100), 1150)
                r_dist = run_dnpl_alert_check(cli, now=t_1320 + timedelta(milliseconds=100), ping_ok=_ok, ping_fail=_fail)
                assert r_dist["status"] == "alert", (backend, src, fail_kind, r_dist)
                assert pings[-1] == "fail"
                after_dist = json.loads(shared[MONITOR_STATE_REDIS_KEY])["sources"][src]["observed_failure_windows"]
                assert a_fid in after_dist[0][2] and distinct_fid in after_dist[0][2]

    # Legacy 2-element state control: never matches an arbitrary ID at f_end == iv_e.
    reset_dnpl_alert_monitor_fallback_state()
    shared_leg: dict[str, str] = {}
    cli_leg = _BoundaryRedis(shared_leg, backend="lua")
    for idx, off in enumerate((-120, -60, 0)):
        ts = t0 + timedelta(seconds=off)
        _seed_live(shared_leg, ts, 100 + idx * 20)
        for s in ("kalshi", "polymarket"):
            cli_leg.write_latch(_mk_rcpt(s, ts - timedelta(seconds=60), ts), "")
        run_dnpl_alert_check(cli_leg, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    st_leg = json.loads(shared_leg[MONITOR_STATE_REDIS_KEY])
    st_leg["sources"] = {
        "kalshi": {
            "observed_failure_windows": [[t0.isoformat(), (t0 + timedelta(seconds=60)).isoformat()]],
        }
    }
    shared_leg[MONITOR_STATE_REDIS_KEY] = json.dumps(st_leg)
    t_120 = t0 + timedelta(seconds=120)
    cli_leg.write_latch(_mk_rcpt("kalshi", t0, t0 + timedelta(seconds=60), preview_errors=1), "legacy-unknown-id")
    cli_leg.write_latch(_mk_rcpt("kalshi", t0 + timedelta(seconds=60), t_120), "")
    cli_leg.write_latch(_mk_rcpt("polymarket", t0 + timedelta(seconds=60), t_120), "")
    _seed_live(shared_leg, t_120 + timedelta(milliseconds=100), 300)
    r_leg = run_dnpl_alert_check(cli_leg, now=t_120 + timedelta(milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r_leg["status"] == "alert"


def test_boundary_end_ids_evict_oldest_and_keep_newest_eight_on_persistence(monkeypatch):
    """Coordinator 7884057021: adding 9th ID at one window_end keeps newest 8 (2..9) on persistence."""
    from app.utils.dnpl_alert_monitor import (
        _merge_observed_failure_windows,
        _merge_observed_watermarks,
        _persist_monitor_state_monotonic,
    )

    assert "local function merge_cur_and_nxt_windows(src, cur_wins, nxt_wins)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "local new_wins_raw = ARGV[11] or ''" in _MONITOR_STATE_ATOMIC_SET_LUA

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    first_eight = [f"id-{i}" for i in range(1, 9)]
    expected_newest_eight = [f"id-{i}" for i in range(2, 10)]

    # 1. Direct _persist_monitor_state_monotonic checks on Python fallback and simulated Lua.
    class _DeltaRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                return 0
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, _expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                if old_active == 1 and int(new_active) == 1:
                    merged_doc = _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                else:
                    merged_doc = _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    for backend in ("python", "lua"):
        for old_active, new_active in ((False, True), (True, True), (False, False)):
            shared: dict[str, str] = {
                MONITOR_STATE_REDIS_KEY: json.dumps({
                    "active_outage": old_active,
                    "fail_acknowledged": False,
                    "fail_retry_epoch": 1,
                    "state_token": "tok-8",
                    "state_updated_at": t_60.isoformat(),
                    "state_updated_at_ms": int(round(t_60.timestamp() * 1000)),
                    "seen_failure_ids": first_eight,
                    "sources": {
                        "kalshi": {
                            "last_observed_failure_end": t_60.isoformat(),
                            "last_observed_failure_id": "id-8",
                            "observed_failure_windows": [[t0.isoformat(), t_60.isoformat(), first_eight]],
                        }
                    },
                })
            }
            delta = {"kalshi": [[t0.isoformat(), t_60.isoformat(), ["id-9"]]]}
            next_wins = _merge_observed_failure_windows(
                [[t0.isoformat(), t_60.isoformat(), first_eight]],
                delta["kalshi"],
            )
            assert next_wins == [[t0.isoformat(), t_60.isoformat(), expected_newest_eight]]
            next_state = {
                "active_outage": new_active,
                "fail_acknowledged": False,
                "fail_retry_epoch": 1,
                "seen_failure_ids": expected_newest_eight,
                "sources": {
                    "kalshi": {
                        "last_observed_failure_end": t_60.isoformat(),
                        "last_observed_failure_id": "id-9",
                        "observed_failure_windows": next_wins,
                    }
                },
            }
            cli = _DeltaRedis(shared, backend=backend)
            status, _ = _persist_monitor_state_monotonic(
                cli,
                next_state,
                t_60 + timedelta(seconds=1),
                expected_token="tok-8",
                new_failure_ids=["id-9"],
                new_observed_windows=delta,
            )
            assert status == "written", (backend, old_active, new_active, status)
            saved_wins = json.loads(shared[MONITOR_STATE_REDIS_KEY])["sources"]["kalshi"]["observed_failure_windows"]
            assert saved_wins == [[t0.isoformat(), t_60.isoformat(), expected_newest_eight]], (
                backend,
                old_active,
                new_active,
                saved_wins,
            )

            # Delayed poll carrying no new window must keep newest 8 untouched.
            stale_status, _ = _persist_monitor_state_monotonic(
                cli,
                {
                    "active_outage": new_active,
                    "fail_acknowledged": False,
                    "fail_retry_epoch": 1,
                    "seen_failure_ids": first_eight,
                    "sources": {
                        "kalshi": {
                            "last_observed_failure_end": t_60.isoformat(),
                            "last_observed_failure_id": "id-8",
                            "observed_failure_windows": [[t0.isoformat(), t_60.isoformat(), first_eight]],
                        }
                    },
                },
                t_60 + timedelta(seconds=2),
                expected_token="tok-8",
                new_failure_ids=[],
                new_observed_windows={},
            )
            assert stale_status in ("written", "superseded", "already_acked")
            after_stale = json.loads(shared[MONITOR_STATE_REDIS_KEY])["sources"]["kalshi"]["observed_failure_windows"]
            assert after_stale == [[t0.isoformat(), t_60.isoformat(), expected_newest_eight]], (backend, after_stale)

            # Repeating an already-retained ID ("id-8") keeps newest 8 untouched.
            _persist_monitor_state_monotonic(
                cli,
                next_state,
                t_60 + timedelta(seconds=3),
                expected_token="tok-8",
                new_failure_ids=[],
                new_observed_windows={"kalshi": [[t0.isoformat(), t_60.isoformat(), ["id-8"]]]},
            )
            after_repeat = json.loads(shared[MONITOR_STATE_REDIS_KEY])["sources"]["kalshi"]["observed_failure_windows"]
            assert after_repeat == [[t0.isoformat(), t_60.isoformat(), expected_newest_eight]], (backend, after_repeat)

    # 2. Full run_dnpl_alert_check end-to-end: 8 distinct IDs at [t0, t_60], then 9th ID persists 2..9.
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    for backend in ("python", "lua"):
        reset_dnpl_alert_monitor_fallback_state()
        shared = {}
        cli = _DeltaRedis(shared, backend=backend)
        for idx, off in enumerate((-120, -60, 0)):
            ts = t0 + timedelta(seconds=off)
            for s_idx, s in enumerate(("kalshi", "polymarket")):
                shared[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                    "bound": True,
                    "authority_state": "ready",
                    "incarnation": 4,
                    "frames_published_total": 100 + idx * 20 + s_idx * 100,
                    "last_frame_published_at": (ts - timedelta(seconds=1)).isoformat(),
                    "dyno": "worker-ws.1",
                })
                shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps({
                    "source": s,
                    "window_start": (ts - timedelta(seconds=60)).isoformat(),
                    "window_end": ts.isoformat(),
                    "window_end_ms": int(round(ts.timestamp() * 1000)),
                    "window_s": 60.0,
                    "published": 20,
                    "committed": 10,
                    "preview_errors": 0,
                    "authority_refused": 0,
                    "revoked": 0,
                    "unpreviewed": 0,
                    "emitted_at": (ts + timedelta(milliseconds=10)).isoformat(),
                    "emitted_at_ms": int(round(ts.timestamp() * 1000)) + 10,
                    "dyno": "worker-ws.1",
                    "partial": False,
                })
            run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        seed_state = json.loads(shared[MONITOR_STATE_REDIS_KEY])
        seed_state["active_outage"] = False
        seed_state["seen_failure_ids"] = list(first_eight)
        seed_state["sources"] = {
            "kalshi": {
                "last_observed_failure_end": t_60.isoformat(),
                "last_observed_failure_id": "id-8",
                "observed_failure_windows": [[t0.isoformat(), t_60.isoformat(), list(first_eight)]],
            }
        }
        shared[MONITOR_STATE_REDIS_KEY] = json.dumps(seed_state)
        t_120 = t0 + timedelta(seconds=120)
        for s_idx, s in enumerate(("kalshi", "polymarket")):
            shared[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": 300 + s_idx * 100,
                "last_frame_published_at": (t_120 - timedelta(seconds=1)).isoformat(),
                "dyno": "worker-ws.1",
            })
            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps({
                "source": s,
                "window_start": t_60.isoformat(),
                "window_end": t_120.isoformat(),
                "window_end_ms": int(round(t_120.timestamp() * 1000)),
                "window_s": 60.0,
                "published": 20,
                "committed": 10,
                "preview_errors": 0,
                "authority_refused": 0,
                "revoked": 0,
                "unpreviewed": 0,
                "emitted_at": (t_120 + timedelta(milliseconds=10)).isoformat(),
                "emitted_at_ms": int(round(t_120.timestamp() * 1000)) + 10,
                "dyno": "worker-ws.1",
                "partial": False,
            })
        shared[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi"] = json.dumps({
            "source": "kalshi",
            "window_start": t0.isoformat(),
            "window_end": t_60.isoformat(),
            "window_end_ms": int(round(t_60.timestamp() * 1000)),
            "window_s": 60.0,
            "published": 20,
            "committed": 10,
            "preview_errors": 1,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": (t_60 + timedelta(milliseconds=10)).isoformat(),
            "emitted_at_ms": int(round(t_60.timestamp() * 1000)) + 10,
            "dyno": "worker-ws.1",
            "partial": False,
            "failure_id": "id-9",
        })
        res = run_dnpl_alert_check(cli, now=t_120 + timedelta(milliseconds=100), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert res["status"] == "alert", (backend, res)
        saved_end = json.loads(shared[MONITOR_STATE_REDIS_KEY])["sources"]["kalshi"]["observed_failure_windows"]
        assert saved_end == [[t0.isoformat(), t_60.isoformat(), expected_newest_eight]], (backend, saved_end)


def test_future_dated_evidence_never_clears_stop_or_pending_alarm(monkeypatch):
    """Coordinator 7884416611: future-dated receipts or live markers cannot clear stops or pending alarms."""
    from app.utils.dnpl_alert_monitor import MAX_FUTURE_CLOCK_SKEW_S, evaluate_dnpl_alert
    from app.utils.dnpl_authority_registry import PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S, read_preview_authority_health

    assert MAX_FUTURE_CLOCK_SKEW_S == PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S == 5.0
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emitted_at: datetime | None = None,
        published: int = 20,
        committed: int = 10,
        preview_errors: int = 0,
    ) -> dict:
        em = emitted_at or w_end
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": preview_errors,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": em.isoformat(),
            "emitted_at_ms": int(round(em.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _seed_live(store: _FakeRedis, src: str, ts: datetime, count: int) -> None:
        store.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _seed_stop(store: _FakeRedis, src: str, stop_at: datetime) -> None:
        store.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": stop_at.isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })

    def _warm(store: _FakeRedis, base_t: datetime) -> None:
        for idx, off in enumerate((-180, -120, -60)):
            ts = base_t + timedelta(seconds=off)
            for s_idx, s in enumerate(("kalshi", "polymarket")):
                _seed_live(store, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
                store.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                )
            r = run_dnpl_alert_check(store, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
            if idx == 2:
                assert r["status"] == "ok"

    # 1. Direct read_preview_authority_health: reject >5s future live markers, allow +2s jitter.
    for future_s in (60, 600):
        reg_cli = _FakeRedis()
        _seed_live(reg_cli, "kalshi", t0 + timedelta(seconds=future_s), 50)
        _seed_live(reg_cli, "polymarket", t0 - timedelta(seconds=1), 60)
        h = read_preview_authority_health(reg_cli, now=t0)
        assert h is not None and h["bound"] is False
        k = h["sources"]["kalshi"]
        assert k["bound"] is False
        assert k["authority_state"] == "unknown"
        assert k["incarnation"] is None
        assert k["last_frame_published_at"] is None
        assert k["last_frame_age_s"] is None
        assert k["dyno"] is None
    jitter_cli = _FakeRedis()
    _seed_live(jitter_cli, "kalshi", t0 + timedelta(seconds=2), 50)
    _seed_live(jitter_cli, "polymarket", t0 - timedelta(seconds=1), 60)
    hj = read_preview_authority_health(jitter_cli, now=t0)
    assert hj is not None and hj["bound"] is True and hj["sources"]["kalshi"]["authority_state"] == "ready"

    # 2. Coordinator exact repro: future receipts [T, T+60] and [T+540, T+600] must NOT clear stop (4/4).
    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        # Baseline: clean [T-60, T] correctly sends FAIL.
        reset_dnpl_alert_monitor_fallback_state()
        base_cli = _FakeRedis()
        _warm(base_cli, t0)
        _seed_stop(base_cli, src, t0 - timedelta(seconds=5))
        _seed_live(base_cli, src, t0 - timedelta(seconds=1), 200)
        _seed_live(base_cli, peer, t0 - timedelta(seconds=1), 300)
        base_cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _mk_rcpt(src, t0 - timedelta(seconds=60), t0)
        )
        base_cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
            _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
        )
        base_pings: list[str] = []
        r_base = run_dnpl_alert_check(
            base_cli,
            now=t0,
            ping_ok=lambda _e, _p=base_pings: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=base_pings: (_p.append("fail") or True),
        )
        assert r_base["status"] == "alert" and base_pings == ["fail"]

        for w_start_off, w_end_off in ((0, 60), (540, 600)):
            reset_dnpl_alert_monitor_fallback_state()
            cli = _FakeRedis()
            _warm(cli, t0)
            _seed_stop(cli, src, t0 - timedelta(seconds=5))
            _seed_live(cli, src, t0 - timedelta(seconds=1), 200)
            _seed_live(cli, peer, t0 - timedelta(seconds=1), 300)
            w_s = t0 + timedelta(seconds=w_start_off)
            w_e = t0 + timedelta(seconds=w_end_off)
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                _mk_rcpt(src, w_s, w_e, emitted_at=w_e)
            )
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
            )
            pings: list[str] = []
            res = run_dnpl_alert_check(
                cli,
                now=t0,
                ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
            )
            assert res["status"] == "alert", (src, w_start_off, w_end_off, res)
            assert res["sources"][src]["stop_superseded_by_recovery"] is False
            assert pings == ["fail"], (src, w_start_off, w_end_off, pings)

        # Control: [T, T+60] evaluated at T+60 clears cleanly on both feeds.
        reset_dnpl_alert_monitor_fallback_state()
        ctrl = _FakeRedis()
        _warm(ctrl, t0)
        _seed_live(ctrl, src, t0 - timedelta(seconds=1), 200)
        _seed_live(ctrl, peer, t0 - timedelta(seconds=1), 300)
        ctrl.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_mk_rcpt(src, t0 - timedelta(seconds=60), t0))
        ctrl.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0 - timedelta(seconds=60), t0))
        run_dnpl_alert_check(ctrl, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _seed_stop(ctrl, src, t0 - timedelta(seconds=5))
        t_60 = t0 + timedelta(seconds=60)
        _seed_live(ctrl, src, t_60 - timedelta(seconds=1), 220)
        _seed_live(ctrl, peer, t_60 - timedelta(seconds=1), 320)
        ctrl.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_mk_rcpt(src, t0, t_60, emitted_at=t_60))
        ctrl.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0, t_60, emitted_at=t_60))
        ctrl_pings: list[str] = []
        r_ctrl = run_dnpl_alert_check(
            ctrl,
            now=t_60,
            ping_ok=lambda _e, _p=ctrl_pings: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=ctrl_pings: (_p.append("fail") or True),
        )
        assert r_ctrl["status"] == "ok", (src, r_ctrl)
        assert r_ctrl["sources"][src]["stop_superseded_by_recovery"] is True
        assert ctrl_pings == ["ok"]

        # Polling jitter control: +2s skew within MAX_FUTURE_CLOCK_SKEW_S still clears.
        reset_dnpl_alert_monitor_fallback_state()
        jit = _FakeRedis()
        _warm(jit, t0)
        _seed_live(jit, src, t0 - timedelta(seconds=1), 200)
        _seed_live(jit, peer, t0 - timedelta(seconds=1), 300)
        jit.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_mk_rcpt(src, t0 - timedelta(seconds=60), t0))
        jit.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0 - timedelta(seconds=60), t0))
        run_dnpl_alert_check(jit, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _seed_stop(jit, src, t0 - timedelta(seconds=5))
        _seed_live(jit, src, t_60 + timedelta(seconds=2), 220)
        _seed_live(jit, peer, t_60 - timedelta(seconds=1), 320)
        jit.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
            _mk_rcpt(src, t0, t_60 + timedelta(seconds=2), emitted_at=t_60 + timedelta(seconds=2))
        )
        jit.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0, t_60, emitted_at=t_60))
        r_jit = run_dnpl_alert_check(jit, now=t_60, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert r_jit["status"] == "ok" and r_jit["sources"][src]["stop_superseded_by_recovery"] is True

        # Future live marker path: valid clean receipt [T, T+60] at T+60 + future live marker T+120 must NOT clear.
        reset_dnpl_alert_monitor_fallback_state()
        lm = _FakeRedis()
        _warm(lm, t0)
        _seed_live(lm, src, t0 - timedelta(seconds=1), 200)
        _seed_live(lm, peer, t0 - timedelta(seconds=1), 300)
        lm.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_mk_rcpt(src, t0 - timedelta(seconds=60), t0))
        lm.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0 - timedelta(seconds=60), t0))
        run_dnpl_alert_check(lm, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _seed_stop(lm, src, t0 - timedelta(seconds=5))
        _seed_live(lm, src, t0 + timedelta(seconds=120), 220)
        _seed_live(lm, peer, t_60 - timedelta(seconds=1), 320)
        lm.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(_mk_rcpt(src, t0, t_60, emitted_at=t_60))
        lm.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(_mk_rcpt(peer, t0, t_60, emitted_at=t_60))
        lm_pings: list[str] = []
        r_lm = run_dnpl_alert_check(
            lm,
            now=t_60,
            ping_ok=lambda _e, _p=lm_pings: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=lm_pings: (_p.append("fail") or True),
        )
        assert r_lm["status"] == "alert" and r_lm["sources"][src]["stop_superseded_by_recovery"] is False
        assert lm_pings == ["fail"]

        # Direct evaluate_dnpl_alert with caller-supplied last_frame_age_s=0.0 and future published_at also blocked.
        direct_res = evaluate_dnpl_alert(
            {
                "bound": True,
                "sources": {
                    src: {
                        "bound": True,
                        "authority_state": "stopped",
                        "incarnation": 4,
                        "frames_published_total": 220,
                        "last_frame_published_at": (t_60 + timedelta(seconds=60)).isoformat(),
                        "last_frame_age_s": 0.0,
                        "reported_at": (t0 - timedelta(seconds=5)).isoformat(),
                        "reason": "identity_changed",
                    },
                    peer: {
                        "bound": True,
                        "authority_state": "ready",
                        "incarnation": 4,
                        "frames_published_total": 320,
                        "last_frame_published_at": (t_60 - timedelta(seconds=1)).isoformat(),
                    },
                },
            },
            {
                src: _mk_rcpt(src, t0, t_60, emitted_at=t_60),
                peer: _mk_rcpt(peer, t0, t_60, emitted_at=t_60),
            },
            None,
            now=t_60,
        )
        assert direct_res["status"] == "alert"
        assert direct_res["sources"][src]["stop_superseded_by_recovery"] is False

        # 3. Pending-alarm (active outage, no stop marker) path: future receipt or future marker must NOT clear.
        for case in ("future_receipt_60", "future_receipt_600", "future_live_marker"):
            reset_dnpl_alert_monitor_fallback_state()
            pend = _FakeRedis()
            _warm(pend, t0)
            st = json.loads(pend.data[MONITOR_STATE_REDIS_KEY])
            st["active_outage"] = True
            st["outage_opened_at"] = (t0 - timedelta(seconds=5)).isoformat()
            st["recovery_after"] = (t0 - timedelta(seconds=5)).isoformat()
            st["outage_category"] = "preview_errors"
            st["fail_acknowledged"] = True
            pend.data[MONITOR_STATE_REDIS_KEY] = json.dumps(st)
            _seed_live(pend, peer, t0 - timedelta(seconds=1), 320)
            pend.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
            )
            if case == "future_live_marker":
                _seed_live(pend, src, t0 + timedelta(seconds=60), 220)
                pend.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _mk_rcpt(src, t0 - timedelta(seconds=5), t0)
                )
            else:
                off_s = 60 if case == "future_receipt_60" else 600
                _seed_live(pend, src, t0 - timedelta(seconds=1), 220)
                pend.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _mk_rcpt(src, t0 + timedelta(seconds=off_s - 60), t0 + timedelta(seconds=off_s))
                )
            pend_pings: list[str] = []
            r_pend = run_dnpl_alert_check(
                pend,
                now=t0,
                ping_ok=lambda _e, _p=pend_pings: (_p.append("ok") or True),
                ping_fail=lambda _e, _p=pend_pings: (_p.append("fail") or True),
            )
            assert r_pend["status"] == "alert", (src, case, r_pend)
            assert "ok" not in pend_pings, (src, case, pend_pings)


def test_rejected_future_evidence_cannot_clear_later_poll_or_restart(monkeypatch):
    """Checker 7884565268: previously rejected future bytes cannot clear later recovery on T+60 or restart."""
    from app.utils.dnpl_alert_monitor import _merge_acked_outage_state, _merge_observed_watermarks

    assert "rejected_future_live_at" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "rejected_future_receipt_at" in _MONITOR_STATE_ATOMIC_SET_LUA
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        emitted_at: datetime | None = None,
        published: int = 20,
        committed: int = 10,
    ) -> dict:
        em = emitted_at or w_end
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": em.isoformat(),
            "emitted_at_ms": int(round(em.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _seed_live(store: dict[str, str], src: str, ts: datetime, count: int) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _seed_stop(store: dict[str, str], src: str, stop_at: datetime) -> None:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": stop_at.isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })

    class _RetainedRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                return 0
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                if old_active == 1 and int(new_active) == 0:
                    if str(expected_tok) == "__UNOBSERVED__" or str(cur.get("state_token") or "") != str(expected_tok):
                        return 0
                    if not _healthy_clears_active_outage(cur, nxt):
                        return 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    # 16/16 matrix: both backends × both feeds × first FAIL accepted/refused × same/recreated monitor.
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    for backend in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for fail_accepted in (True, False):
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    cli = _RetainedRedis(shared, backend=backend)
                    for idx, off in enumerate((-180, -120, -60)):
                        ts = t0 + timedelta(seconds=off)
                        for s_idx, s in enumerate(("kalshi", "polymarket")):
                            _seed_live(shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
                            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                            )
                        run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    # Fast producer (70s ahead) writes [T, T+60] emitted at T+60 + live frame T+59, then stop at T-5.
                    _seed_live(shared, src, t0 + timedelta(seconds=59), 200)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _mk_rcpt(src, t0, t_60, emitted_at=t_60)
                    )
                    _seed_stop(shared, src, t0 - timedelta(seconds=5))
                    _seed_live(shared, peer, t0 - timedelta(seconds=1), 300)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
                    )

                    pings: list[str] = []
                    r_t0 = run_dnpl_alert_check(
                        cli,
                        now=t0,
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or fail_accepted),
                    )
                    assert r_t0["status"] == "alert", (backend, src, fail_accepted, restart, r_t0)
                    assert r_t0["sources"][src]["stop_superseded_by_recovery"] is False
                    st_after_t0 = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert st_after_t0["sources"][src]["rejected_future_live_at"] == (t0 + timedelta(seconds=59)).isoformat()
                    assert st_after_t0["sources"][src]["rejected_future_receipt_at"] == t_60.isoformat()

                    # Simulate restart by clearing local fallback state and creating a fresh client over retained Redis.
                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli_next = _RetainedRedis(shared, backend=backend)
                    else:
                        cli_next = cli

                    # Refresh ONLY peer; leave affected stop, live, and receipt bytes unchanged.
                    _seed_live(shared, peer, t_60 - timedelta(seconds=1), 320)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk_rcpt(peer, t0, t_60, emitted_at=t_60)
                    )
                    pings_before = len(pings)
                    r_t60 = run_dnpl_alert_check(
                        cli_next,
                        now=t_60,
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                    )
                    assert r_t60["status"] == "alert", (backend, src, fail_accepted, restart, r_t60)
                    assert r_t60["sources"][src]["stop_superseded_by_recovery"] is False
                    assert "ok" not in pings[pings_before:], (backend, src, fail_accepted, restart, pings)

                    # Genuine subsequent full window [T+60, T+120] + new live frame T+119 recovers cleanly.
                    _seed_live(shared, src, t_120 - timedelta(seconds=1), 220)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _mk_rcpt(src, t_60, t_120, emitted_at=t_120)
                    )
                    _seed_live(shared, peer, t_120 - timedelta(seconds=1), 340)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk_rcpt(peer, t_60, t_120, emitted_at=t_120)
                    )
                    r_t120 = run_dnpl_alert_check(
                        cli_next,
                        now=t_120,
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                    )
                    assert r_t120["status"] == "ok", (backend, src, fail_accepted, restart, r_t120)
                    assert r_t120["sources"][src]["stop_superseded_by_recovery"] is True
                    assert pings[-1] == "ok"
                    st_rec = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert "rejected_future_live_at" not in st_rec["sources"][src]
                    assert "rejected_future_receipt_at" not in st_rec["sources"][src]

    # Verify _merge_acked_outage_state and _healthy_clears_active_outage preserve rejected_future_* guards.
    cur_st = {
        "active_outage": True,
        "outage_opened_at": (t0 - timedelta(seconds=5)).isoformat(),
        "sources": {
            "kalshi": {
                "rejected_future_live_at": (t0 + timedelta(seconds=59)).isoformat(),
                "rejected_future_receipt_at": t_60.isoformat(),
            }
        },
    }
    merged = _merge_acked_outage_state(cur_st, {"sources": {"kalshi": {}}})
    assert merged["sources"]["kalshi"]["rejected_future_live_at"] == (t0 + timedelta(seconds=59)).isoformat()
    assert merged["sources"]["kalshi"]["rejected_future_receipt_at"] == t_60.isoformat()
    assert not _healthy_clears_active_outage(
        cur_st,
        {"sources": {"kalshi": {"clean_window_start": t0.isoformat(), "clean_published_at": (t0 + timedelta(seconds=59)).isoformat()}}},
    )
    assert _healthy_clears_active_outage(
        cur_st,
        {"sources": {"kalshi": {"clean_window_start": t_60.isoformat(), "clean_published_at": t_120.isoformat()}}},
    )

    # Control: full window [T, T+60] + live frame T+59 FIRST arriving on time at T+60 clears cleanly.
    reset_dnpl_alert_monitor_fallback_state()
    ctrl_shared: dict[str, str] = {}
    ctrl_cli = _RetainedRedis(ctrl_shared, backend="lua")
    for idx, off in enumerate((-120, -60, 0)):
        ts = t0 + timedelta(seconds=off)
        for s_idx, s in enumerate(("kalshi", "polymarket")):
            _seed_live(ctrl_shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
            ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
            )
        run_dnpl_alert_check(ctrl_cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    _seed_stop(ctrl_shared, "kalshi", t0 - timedelta(seconds=5))
    _seed_live(ctrl_shared, "kalshi", t_60 - timedelta(seconds=1), 220)
    ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_mk_rcpt("kalshi", t0, t_60, emitted_at=t_60))
    _seed_live(ctrl_shared, "polymarket", t_60 - timedelta(seconds=1), 320)
    ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_mk_rcpt("polymarket", t0, t_60, emitted_at=t_60))
    r_ctrl = run_dnpl_alert_check(ctrl_cli, now=t_60, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r_ctrl["status"] == "ok" and r_ctrl["sources"]["kalshi"]["stop_superseded_by_recovery"] is True


def test_partial_mget_timeout_preserves_rejected_future_watermarks(monkeypatch):
    """Checker 7884958115: single MGET timeout at T still preserves rejected_future_* watermarks."""
    from app.utils.dnpl_alert_monitor import _merge_observed_watermarks

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)

    def _mk_rcpt(source: str, w_start: datetime, w_end: datetime, *, emitted_at: datetime | None = None) -> dict:
        em = emitted_at or w_end
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": 20,
            "committed": 10,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": em.isoformat(),
            "emitted_at_ms": int(round(em.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _seed_live(store: dict[str, str], src: str, ts: datetime, count: int) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _seed_stop(store: dict[str, str], src: str, stop_at: datetime) -> None:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": stop_at.isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })

    class _FaultingMgetRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend
            self._mget_calls = 0
            self._fail_mget_num: int | None = None

        def arm_mget_timeout(self, call_num: int) -> None:
            self._mget_calls = 0
            self._fail_mget_num = call_num

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def mget(self, keys):
            self._mget_calls += 1
            if self._fail_mget_num is not None and self._mget_calls == self._fail_mget_num:
                self._fail_mget_num = None
                raise TimeoutError(f"simulated mget #{self._mget_calls} timeout")
            return [self.data.get(k) for k in keys]

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                return 0
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                if old_active == 1 and int(new_active) == 0:
                    if str(expected_tok) == "__UNOBSERVED__" or str(cur.get("state_token") or "") != str(expected_tok):
                        return 0
                    if not _healthy_clears_active_outage(cur, nxt):
                        return 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    # 16/16 for timeout_first_mget + 16/16 for timeout_second_mget.
    for fail_mget_num in (1, 2):
        for backend in ("python", "lua"):
            for src in ("kalshi", "polymarket"):
                peer = "polymarket" if src == "kalshi" else "kalshi"
                for fail_accepted in (True, False):
                    for restart in (False, True):
                        reset_dnpl_alert_monitor_fallback_state()
                        shared: dict[str, str] = {}
                        cli = _FaultingMgetRedis(shared, backend=backend)
                        for idx, off in enumerate((-180, -120, -60)):
                            ts = t0 + timedelta(seconds=off)
                            for s_idx, s in enumerate(("kalshi", "polymarket")):
                                _seed_live(shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
                                shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                    _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                                )
                            run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                        _seed_live(shared, src, t0 + timedelta(seconds=59), 200)
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                            _mk_rcpt(src, t0, t_60, emitted_at=t_60)
                        )
                        _seed_stop(shared, src, t0 - timedelta(seconds=5))
                        _seed_live(shared, peer, t0 - timedelta(seconds=1), 300)
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                            _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
                        )

                        cli.arm_mget_timeout(fail_mget_num)
                        pings: list[str] = []
                        r_t0 = run_dnpl_alert_check(
                            cli,
                            now=t0,
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or fail_accepted),
                        )
                        assert r_t0["status"] == "alert", (fail_mget_num, backend, src, fail_accepted, restart, r_t0)
                        st_t0 = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                        assert st_t0["sources"][src]["rejected_future_live_at"] == (t0 + timedelta(seconds=59)).isoformat()
                        if fail_mget_num == 1:
                            assert st_t0["sources"][src]["rejected_future_receipt_at"] == t_60.isoformat()

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                            cli_next = _FaultingMgetRedis(shared, backend=backend)
                        else:
                            cli_next = cli

                        _seed_live(shared, peer, t_60 - timedelta(seconds=1), 320)
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                            _mk_rcpt(peer, t0, t_60, emitted_at=t_60)
                        )
                        pings_before = len(pings)
                        r_t60 = run_dnpl_alert_check(
                            cli_next,
                            now=t_60,
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert r_t60["status"] == "alert", (fail_mget_num, backend, src, fail_accepted, restart, r_t60)
                        assert r_t60["sources"][src]["stop_superseded_by_recovery"] is False
                        assert "ok" not in pings[pings_before:], (fail_mget_num, backend, src, fail_accepted, restart, pings)

                        # Genuine subsequent full window [T+60, T+120] + new live frame T+119 recovers cleanly.
                        _seed_live(shared, src, t_120 - timedelta(seconds=1), 220)
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                            _mk_rcpt(src, t_60, t_120, emitted_at=t_120)
                        )
                        _seed_live(shared, peer, t_120 - timedelta(seconds=1), 340)
                        shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                            _mk_rcpt(peer, t_60, t_120, emitted_at=t_120)
                        )
                        r_t120 = run_dnpl_alert_check(
                            cli_next,
                            now=t_120,
                            ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                        )
                        assert r_t120["status"] == "ok", (fail_mget_num, backend, src, fail_accepted, restart, r_t120)
                        assert r_t120["sources"][src]["stop_superseded_by_recovery"] is True
                        assert pings[-1] == "ok"

    # Control: first-seen on-time [T, T+60] arriving at T+60 clears cleanly.
    reset_dnpl_alert_monitor_fallback_state()
    ctrl_shared: dict[str, str] = {}
    ctrl_cli = _FaultingMgetRedis(ctrl_shared, backend="lua")
    for idx, off in enumerate((-120, -60, 0)):
        ts = t0 + timedelta(seconds=off)
        for s_idx, s in enumerate(("kalshi", "polymarket")):
            _seed_live(ctrl_shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
            ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
            )
        run_dnpl_alert_check(ctrl_cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    _seed_stop(ctrl_shared, "kalshi", t0 - timedelta(seconds=5))
    _seed_live(ctrl_shared, "kalshi", t_60 - timedelta(seconds=1), 220)
    ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_mk_rcpt("kalshi", t0, t_60, emitted_at=t_60))
    _seed_live(ctrl_shared, "polymarket", t_60 - timedelta(seconds=1), 320)
    ctrl_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_mk_rcpt("polymarket", t0, t_60, emitted_at=t_60))
    r_ctrl = run_dnpl_alert_check(ctrl_cli, now=t_60, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r_ctrl["status"] == "ok" and r_ctrl["sources"]["kalshi"]["stop_superseded_by_recovery"] is True


def test_quiet_poll_preserves_rejected_future_live_watermark_until_newer_evidence(monkeypatch):
    """Coordinator 7885463130: quiet_period_ok must preserve rejected_future_live_at across polls and restarts."""
    from app.utils.dnpl_alert_monitor import _merge_observed_watermarks

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_121 = t0 + timedelta(seconds=121)

    def _mk_rcpt(
        source: str,
        w_start: datetime,
        w_end: datetime,
        *,
        published: int = 20,
        committed: int = 10,
        emitted_at: datetime | None = None,
    ) -> dict:
        em = emitted_at or w_end
        return {
            "source": source,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": em.isoformat(),
            "emitted_at_ms": int(round(em.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _seed_live(store: dict[str, str], src: str, ts: datetime, count: int) -> None:
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _seed_stop(store: dict[str, str], src: str, stop_at: datetime) -> None:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": stop_at.isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })

    class _QuietRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python backend")
            return object.__getattribute__(self, name)

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                return 0
            assert script == _MONITOR_STATE_ATOMIC_SET_LUA
            payload, _ttl_s, _new_ms, new_active, expected_tok, _new_epoch, _new_acked = args[:7]
            new_seen_raw = args[9] if len(args) > 9 else ""
            new_wins_raw = args[10] if len(args) > 10 else ""
            explicit_new_seen = json.loads(new_seen_raw) if new_seen_raw else None
            explicit_new_wins = json.loads(new_wins_raw) if new_wins_raw else None
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                if old_active == 1 and int(new_active) == 0:
                    if str(expected_tok) == "__UNOBSERVED__" or str(cur.get("state_token") or "") != str(expected_tok):
                        return 0
                    if not _healthy_clears_active_outage(cur, nxt):
                        return 0
                merged_doc = (
                    _ratchet_active_outage_evidence(
                        nxt,
                        cur,
                        incoming_seen_ids=explicit_new_seen,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                    if old_active == 1 and int(new_active) == 1
                    else _merge_observed_watermarks(
                        nxt,
                        cur,
                        incoming_windows=explicit_new_wins,
                        cur_is_donor=True,
                    )
                )
                self.data[key] = json.dumps(merged_doc)
                return 1
            self.data[key] = payload
            return 1

    # 8/8: both backends × both feeds × warm/recreated monitor.
    for backend in ("python", "lua"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for restart in (False, True):
                for new_marker_at_t61 in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    shared: dict[str, str] = {}
                    cli = _QuietRedis(shared, backend=backend)
                    for idx, off in enumerate((-180, -120, -60)):
                        ts = t0 + timedelta(seconds=off)
                        for s_idx, s in enumerate(("kalshi", "polymarket")):
                            _seed_live(shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
                            shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                            )
                        run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    # At T: affected source quiet (0/0 receipt) with bound live marker stamped T+59.
                    _seed_live(shared, src, t0 + timedelta(seconds=59), 200)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _mk_rcpt(src, t0 - timedelta(seconds=60), t0, published=0, committed=0)
                    )
                    _seed_live(shared, peer, t0 - timedelta(seconds=1), 300)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk_rcpt(peer, t0 - timedelta(seconds=60), t0)
                    )
                    r_quiet = run_dnpl_alert_check(cli, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    assert r_quiet["status"] == "ok", (backend, src, restart, r_quiet)
                    assert r_quiet["sources"][src]["category"] == "quiet_period_ok"
                    st_q = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                    assert st_q["sources"][src]["rejected_future_live_at"] == (t0 + timedelta(seconds=59)).isoformat()

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli_next = _QuietRedis(shared, backend=backend)
                    else:
                        cli_next = cli

                    # At T+61: stop at T+1, clean positive [T+1, T+61] receipt.
                    _seed_stop(shared, src, t0 + timedelta(seconds=1))
                    if new_marker_at_t61:
                        _seed_live(shared, src, t_61, 220)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _mk_rcpt(src, t0 + timedelta(seconds=1), t_61, emitted_at=t_61)
                    )
                    _seed_live(shared, peer, t_61 - timedelta(seconds=1), 320)
                    shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk_rcpt(peer, t0 + timedelta(seconds=1), t_61, emitted_at=t_61)
                    )
                    pings: list[str] = []
                    r_61 = run_dnpl_alert_check(
                        cli_next,
                        now=t_61,
                        ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
                    )
                    if new_marker_at_t61:
                        assert r_61["status"] == "ok", (backend, src, restart, r_61)
                        assert r_61["sources"][src]["stop_superseded_by_recovery"] is True
                        assert pings == ["ok"]
                        st_ok = json.loads(shared[MONITOR_STATE_REDIS_KEY])
                        assert "rejected_future_live_at" not in st_ok["sources"][src]
                    else:
                        assert r_61["status"] == "alert", (backend, src, restart, r_61)
                        assert r_61["sources"][src]["stop_superseded_by_recovery"] is False
                        assert pings == ["fail"]

    # Multi-poll quiet persistence: two consecutive quiet polls retain rejected_future_live_at.
    reset_dnpl_alert_monitor_fallback_state()
    m_shared: dict[str, str] = {}
    m_cli = _QuietRedis(m_shared, backend="lua")
    for idx, off in enumerate((-180, -120, -60)):
        ts = t0 + timedelta(seconds=off)
        for s_idx, s in enumerate(("kalshi", "polymarket")):
            _seed_live(m_shared, s, ts - timedelta(seconds=1), 100 + idx * 20 + s_idx * 100)
            m_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
            )
        run_dnpl_alert_check(m_cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    _seed_live(m_shared, "kalshi", t0 + timedelta(seconds=59), 200)
    for q_start, q_end in ((t0 - timedelta(seconds=60), t0), (t0, t_60)):
        m_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _mk_rcpt("kalshi", q_start, q_end, published=0, committed=0)
        )
        _seed_live(m_shared, "polymarket", q_end - timedelta(seconds=1), 300)
        m_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_mk_rcpt("polymarket", q_start, q_end))
        rq = run_dnpl_alert_check(m_cli, now=q_end, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        assert rq["status"] == "ok"
        assert json.loads(m_shared[MONITOR_STATE_REDIS_KEY])["sources"]["kalshi"]["rejected_future_live_at"] == (
            t0 + timedelta(seconds=59)
        ).isoformat()
    _seed_stop(m_shared, "kalshi", t_61)
    m_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_mk_rcpt("kalshi", t_61, t_121, emitted_at=t_121))
    _seed_live(m_shared, "polymarket", t_121 - timedelta(seconds=1), 340)
    m_shared[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_mk_rcpt("polymarket", t_61, t_121, emitted_at=t_121))
    r_121 = run_dnpl_alert_check(m_cli, now=t_121, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    assert r_121["status"] == "alert" and r_121["sources"]["kalshi"]["stop_superseded_by_recovery"] is False


def test_preview_errors_warning_never_suppresses_stop_or_committed_only_escalation(
    monkeypatch,
):
    """Coordinator 7887886606: acked preview_errors warning must not suppress escalation.

    Covers:
    - Kalshi and Polymarket warning sources (17 then 14 preview_errors, acked).
    - Poll 3 escalates on same OR other source to:
      * identity_changed stop without a live marker (failed_reconnect)
      * zero-published, positive-committed receipt (committed_only_fallback)
      * explicit_stop (authority_stopped)
    - Both Python fallback and Lua CAS paths, with and without monitor restart.
    - Poll 3 failed send retries on Poll 4; Poll 3 acked send deduplicates on Poll 4.
    - Stale OK (window ending before Poll 3) cannot clear the escalated stop.
    - Repeating preview_errors stays deduplicated (no duplicate page).
    - Returning to preview_errors after escalation does not downgrade category.
    - Simultaneous preview_errors on one source + hard fault on other (or same receipt)
      classifies as the hard fault.
    """
    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)

    class _EscRedis(_FakeRedis):
        def __init__(self, shared: dict[str, str], *, backend: str):
            super().__init__()
            self.data = shared
            self._backend = backend

        def __getattribute__(self, name: str):
            if name == "eval" and object.__getattribute__(self, "_backend") == "python":
                raise AttributeError("eval disabled for python-fallback check")
            return super().__getattribute__(name)

        def eval(
            self,
            _script,
            _numkeys,
            key,
            payload,
            _ttl_s,
            new_ms,
            new_active,
            expected_tok,
            new_epoch,
            new_acked,
            new_outage_id,
            new_fp,
            *_rest,
        ):
            cur_raw = self.data.get(key)
            if cur_raw is not None:
                cur = json.loads(cur_raw)
                nxt = json.loads(payload)
                old_active = 1 if cur.get("active_outage") is True else 0
                old_acked = 1 if cur.get("fail_acknowledged") is True else 0
                old_outage_id = str(cur.get("outage_id") or "")
                old_fp = str(cur.get("outage_fingerprint") or "")
                old_tok = str(cur.get("state_token") or "")
                if old_active == 1 and int(new_active) == 0:
                    if str(expected_tok) == "__UNOBSERVED__" or old_tok != str(expected_tok):
                        return 0
                    if not _healthy_clears_active_outage(cur, nxt):
                        return 0
                same_outage_late_ack = (
                    bool(old_outage_id)
                    and str(new_outage_id) == old_outage_id
                    and str(expected_tok) != "__UNOBSERVED__"
                    and old_tok != str(expected_tok)
                )
                diff_outage_same_fp = (
                    bool(old_outage_id)
                    and str(new_outage_id) != old_outage_id
                    and bool(old_fp)
                    and str(new_fp) == old_fp
                )
                if (
                    int(new_active) == 1
                    and old_active == 1
                    and old_acked == 1
                    and (same_outage_late_ack or diff_outage_same_fp)
                ):
                    merged_doc = _merge_acked_outage_state(cur, nxt)
                    self.data[key] = json.dumps(merged_doc)
                    return 3
            self.data[key] = payload
            return 1

    def _rcpt(src, w_start, w_end, *, published=20, committed=15, errors=0, refused=0):
        return {
            "source": src,
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "window_end_ms": int(round(w_end.timestamp() * 1000)),
            "window_s": round((w_end - w_start).total_seconds(), 3),
            "published": published,
            "committed": committed,
            "preview_errors": errors,
            "authority_refused": refused,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": w_end.isoformat(),
            "emitted_at_ms": int(round(w_end.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    def _seed_live(store, src, ts, count):
        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps(
            {
                "bound": True,
                "authority_state": "ready",
                "incarnation": 4,
                "frames_published_total": count,
                "last_frame_published_at": ts.isoformat(),
                "dyno": "worker-ws.1",
            }
        )
        store.pop(f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}", None)

    def _seed_stop(store, src, ts, reason="identity_changed"):
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps(
            {
                "source": src,
                "bound": False,
                "authority_state": "stopped",
                "reported_at": ts.isoformat(),
                "reason": reason,
                "dyno": "worker-ws.1",
            }
        )
        store.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}", None)

    def _seed_errors_two_polls(store, cli, warn_src, *, count_base=100):
        other = "polymarket" if warn_src == "kalshi" else "kalshi"
        for idx, errs in enumerate((17, 14)):
            w_end = t0 + timedelta(seconds=60 * idx)
            w_start = w_end - timedelta(seconds=60)
            _seed_live(store, warn_src, w_end - timedelta(seconds=1), count_base + idx * 10)
            _seed_live(store, other, w_end - timedelta(seconds=1), count_base + 50 + idx * 10)
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{warn_src}"] = json.dumps(
                _rcpt(warn_src, w_start, w_end, published=334, committed=236, errors=errs)
            )
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                _rcpt(other, w_start, w_end, published=756, committed=1079, errors=0)
            )
            pings: list[str] = []
            r = run_dnpl_alert_check(
                cli,
                now=w_end,
                ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
            )
            assert r["status"] == "alert"
            assert r["category"] == "preview_errors"
            if idx == 0:
                assert pings == ["fail"] and r["fail_ping_delivered"] is True
            else:
                assert pings == [] and r["deduplicated"] is True

    # 2 (backend) x 2 (warn_src) x 2 (esc_src) x 3 (fault) x 2 (restart) = 48 cases.
    checked = 0
    for backend in ("python", "lua"):
        for warn_src in ("kalshi", "polymarket"):
            for esc_src in ("kalshi", "polymarket"):
                for fault in ("failed_reconnect", "committed_only_fallback", "explicit_stop"):
                    for restart in (False, True):
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        cli = _EscRedis(store, backend=backend)
                        _seed_errors_two_polls(store, cli, warn_src)
                        prev_state = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        prev_outage_id = prev_state["outage_id"]
                        assert prev_state["outage_category"] == "preview_errors"
                        assert prev_state["fail_acknowledged"] is True

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                            cli = _EscRedis(store, backend=backend)

                        t2 = t0 + timedelta(seconds=60)
                        t3 = t0 + timedelta(seconds=120)
                        other = "polymarket" if esc_src == "kalshi" else "kalshi"
                        _seed_live(store, other, t3 - timedelta(seconds=1), 200)
                        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                            _rcpt(other, t2, t3, published=700, committed=1000, errors=0)
                        )
                        if fault == "failed_reconnect":
                            _seed_stop(store, esc_src, t3, reason="identity_changed")
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t2, t3, published=100, committed=200, errors=0)
                            )
                            expected_cat = "failed_reconnect"
                        elif fault == "committed_only_fallback":
                            _seed_live(store, esc_src, t3 - timedelta(seconds=1), 210)
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t2, t3, published=0, committed=50, errors=0)
                            )
                            expected_cat = "committed_only_fallback"
                        else:
                            _seed_stop(store, esc_src, t3, reason="authority_stopped")
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t2, t3, published=100, committed=200, errors=0)
                            )
                            expected_cat = (
                                "both_sources_stopped" if warn_src != esc_src else "explicit_stop"
                            )

                        pings3: list[str] = []
                        r3 = run_dnpl_alert_check(
                            cli,
                            now=t3,
                            ping_ok=lambda _e, _p=pings3: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings3: (_p.append("fail") or True),
                        )
                        key = (backend, warn_src, esc_src, fault, restart)
                        assert r3["status"] == "alert", key
                        assert r3["category"] == expected_cat, (key, r3["category"])
                        assert r3["fail_ping_attempted"] is True, (key, r3)
                        assert r3["fail_ping_delivered"] is True, (key, r3)
                        assert r3["deduplicated"] is False, (key, r3)
                        assert pings3 == ["fail"], (key, pings3)
                        st3 = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert st3["active_outage"] is True
                        assert st3["outage_category"] == expected_cat
                        assert st3["outage_id"] != prev_outage_id
                        assert st3["fail_acknowledged"] is True
                        assert st3["outage_opened_at"] == prev_state["outage_opened_at"]

                        # Poll 4 repeats the same escalated fault -> deduplicates.
                        t4 = t0 + timedelta(seconds=180)
                        _seed_live(store, other, t4 - timedelta(seconds=1), 220)
                        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                            _rcpt(other, t3, t4, published=700, committed=1000, errors=0)
                        )
                        if fault == "failed_reconnect":
                            _seed_stop(store, esc_src, t4, reason="identity_changed")
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t3, t4, published=100, committed=200, errors=0)
                            )
                        elif fault == "committed_only_fallback":
                            _seed_live(store, esc_src, t4 - timedelta(seconds=1), 225)
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t3, t4, published=0, committed=60, errors=0)
                            )
                        else:
                            _seed_stop(store, esc_src, t4, reason="authority_stopped")
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{esc_src}"] = json.dumps(
                                _rcpt(esc_src, t3, t4, published=100, committed=200, errors=0)
                            )
                        pings4: list[str] = []
                        r4 = run_dnpl_alert_check(
                            cli,
                            now=t4,
                            ping_ok=lambda _e, _p=pings4: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings4: (_p.append("fail") or True),
                        )
                        expected_cat_4 = "explicit_stop" if fault == "explicit_stop" else expected_cat
                        assert r4["status"] == "alert" and r4["category"] == expected_cat_4, key
                        assert r4["fail_ping_attempted"] is False and r4["deduplicated"] is True, key
                        assert pings4 == [], key

                        # Stale OK window ending before Poll 3 (t3) cannot clear the stop.
                        t5 = t0 + timedelta(seconds=240)
                        for s_idx, s in enumerate(("kalshi", "polymarket")):
                            _seed_live(store, s, t3 - timedelta(seconds=1), 300 + s_idx)
                            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                _rcpt(s, t2, t3, published=500, committed=500, errors=0)
                            )
                        pings5: list[str] = []
                        r5 = run_dnpl_alert_check(
                            cli,
                            now=t5,
                            ping_ok=lambda _e, _p=pings5: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pings5: (_p.append("fail") or True),
                        )
                        assert r5["status"] == "alert" and r5["ok_ping_sent"] is False, key
                        assert json.loads(store[MONITOR_STATE_REDIS_KEY])["active_outage"] is True
                        checked += 1

    assert checked == 48

    # Failed send on Poll 3 retries on Poll 4, then deduplicates on Poll 5 after ack.
    reset_dnpl_alert_monitor_fallback_state()
    rstore: dict[str, str] = {}
    rcli = _EscRedis(rstore, backend="python")
    _seed_errors_two_polls(rstore, rcli, "kalshi")
    for idx, send_result in enumerate((False, True, True)):
        ws = t0 + timedelta(seconds=60 * (idx + 1))
        we = t0 + timedelta(seconds=60 * (idx + 2))
        _seed_live(rstore, "kalshi", we - timedelta(seconds=1), 300 + idx * 10)
        _seed_stop(rstore, "polymarket", we, reason="identity_changed")
        rstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", ws, we, published=334, committed=236, errors=0)
        )
        rstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", ws, we, published=0, committed=20, errors=0)
        )
        pings_r: list[str] = []
        rr = run_dnpl_alert_check(
            rcli,
            now=we,
            ping_ok=lambda _e, _p=pings_r: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=pings_r, _ok=send_result: (_p.append("fail") or _ok),
        )
        assert rr["status"] == "alert" and rr["category"] == "failed_reconnect"
        if idx in (0, 1):
            assert rr["fail_ping_attempted"] is True and pings_r == ["fail"]
            assert rr["fail_ping_delivered"] is send_result
        else:
            assert rr["fail_ping_attempted"] is False and rr["deduplicated"] is True and pings_r == []
        assert json.loads(rstore[MONITOR_STATE_REDIS_KEY])["outage_category"] == "failed_reconnect"

    # Returning to preview_errors after escalation does not downgrade category or re-page.
    t_back_s = t0 + timedelta(seconds=240)
    t_back_e = t0 + timedelta(seconds=300)
    _seed_live(rstore, "kalshi", t_back_e - timedelta(seconds=1), 400)
    _seed_live(rstore, "polymarket", t_back_e - timedelta(seconds=1), 410)
    rstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
        _rcpt("kalshi", t_back_s, t_back_e, published=334, committed=236, errors=14)
    )
    rstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
        _rcpt("polymarket", t_back_s, t_back_e, published=700, committed=900, errors=0)
    )
    pings_back: list[str] = []
    r_back = run_dnpl_alert_check(
        rcli,
        now=t_back_e,
        ping_ok=lambda _e, _p=pings_back: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings_back: (_p.append("fail") or True),
    )
    assert r_back["status"] == "alert" and r_back["category"] in ("preview_errors", "stale_recovery_marker")
    assert r_back["fail_ping_attempted"] is False and r_back["deduplicated"] is True
    assert json.loads(rstore[MONITOR_STATE_REDIS_KEY])["outage_category"] == "failed_reconnect"

    # Simultaneous preview_errors on one source + hard fault on the other.
    reset_dnpl_alert_monitor_fallback_state()
    sstore: dict[str, str] = {}
    scli = _EscRedis(sstore, backend="python")
    _seed_errors_two_polls(sstore, scli, "kalshi")
    ts3 = t0 + timedelta(seconds=120)
    _seed_live(sstore, "kalshi", ts3 - timedelta(seconds=1), 300)
    _seed_stop(sstore, "polymarket", ts3, reason="identity_changed")
    sstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
        _rcpt("kalshi", t0 + timedelta(seconds=60), ts3, published=334, committed=236, errors=14)
    )
    sstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
        _rcpt("polymarket", t0 + timedelta(seconds=60), ts3, published=700, committed=900, errors=0)
    )
    pings_s: list[str] = []
    rs = run_dnpl_alert_check(
        scli,
        now=ts3,
        ping_ok=lambda _e, _p=pings_s: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings_s: (_p.append("fail") or True),
    )
    assert rs["category"] == "failed_reconnect" and rs["fail_ping_attempted"] is True and pings_s == ["fail"]

    # Same receipt with preview_errors > 0 AND published=0, committed>0 classifies as committed_only_fallback.
    reset_dnpl_alert_monitor_fallback_state()
    cstore: dict[str, str] = {}
    ccli = _EscRedis(cstore, backend="python")
    _seed_errors_two_polls(cstore, ccli, "kalshi")
    _seed_live(cstore, "kalshi", ts3 - timedelta(seconds=1), 310)
    _seed_live(cstore, "polymarket", ts3 - timedelta(seconds=1), 320)
    cstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
        _rcpt("kalshi", t0 + timedelta(seconds=60), ts3, published=0, committed=200, errors=14)
    )
    cstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
        _rcpt("polymarket", t0 + timedelta(seconds=60), ts3, published=700, committed=900, errors=0)
    )
    pings_c: list[str] = []
    rc = run_dnpl_alert_check(
        ccli,
        now=ts3,
        ping_ok=lambda _e, _p=pings_c: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pings_c: (_p.append("fail") or True),
    )
    assert rc["category"] == "committed_only_fallback" and rc["fail_ping_attempted"] is True and pings_c == ["fail"]

    # Coordinator 7888241088: simultaneous authority_refused=1 on the other feed must never hide a stop.
    # Paired control: peer_refused=0 vs peer_refused=1 across both backends, both warning sources,
    # both stopped sources, failed_reconnect & explicit_stop, and with/without restart (64 cases).
    paired_checked = 0
    for backend in ("python", "lua"):
        for warn_src in ("kalshi", "polymarket"):
            for stop_src in ("kalshi", "polymarket"):
                other = "polymarket" if stop_src == "kalshi" else "kalshi"
                for reason, expected_cat in (
                    ("identity_changed", "failed_reconnect"),
                    ("authority_stopped", "explicit_stop"),
                ):
                    for restart in (False, True):
                        for peer_refused in (0, 1):
                            reset_dnpl_alert_monitor_fallback_state()
                            pstore: dict[str, str] = {}
                            pcli = _EscRedis(pstore, backend=backend)
                            _seed_errors_two_polls(pstore, pcli, warn_src)
                            prev_st = json.loads(pstore[MONITOR_STATE_REDIS_KEY])
                            if restart:
                                reset_dnpl_alert_monitor_fallback_state()
                                pcli = _EscRedis(pstore, backend=backend)

                            pt2 = t0 + timedelta(seconds=60)
                            pt3 = t0 + timedelta(seconds=120)
                            pt4 = t0 + timedelta(seconds=180)
                            _seed_stop(pstore, stop_src, pt3, reason=reason)
                            _seed_live(pstore, other, pt3 - timedelta(seconds=1), 300)
                            pstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{stop_src}"] = json.dumps(
                                _rcpt(stop_src, pt2, pt3, published=20, committed=15, errors=0, refused=0)
                            )
                            pstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                                _rcpt(other, pt2, pt3, published=20, committed=15, errors=0, refused=peer_refused)
                            )
                            pkey = (backend, warn_src, stop_src, reason, restart, peer_refused)
                            expected_p3 = (
                                "both_sources_stopped"
                                if expected_cat == "explicit_stop" and (warn_src != stop_src or peer_refused == 1)
                                else expected_cat
                            )
                            pp3: list[str] = []
                            pr3 = run_dnpl_alert_check(
                                pcli,
                                now=pt3,
                                ping_ok=lambda _e, _p=pp3: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=pp3: (_p.append("fail") or True),
                            )
                            assert pr3["status"] == "alert", pkey
                            assert pr3["category"] == expected_p3, (pkey, pr3["category"])
                            assert pr3["fail_ping_attempted"] is True, (pkey, pr3)
                            assert pr3["fail_ping_delivered"] is True, (pkey, pr3)
                            assert pr3["deduplicated"] is False, (pkey, pr3)
                            assert pp3 == ["fail"], (pkey, pp3)
                            pst3 = json.loads(pstore[MONITOR_STATE_REDIS_KEY])
                            assert pst3["active_outage"] is True
                            assert pst3["outage_category"] == expected_p3
                            assert pst3["outage_id"] != prev_st["outage_id"]
                            assert pst3["fail_acknowledged"] is True

                            # Poll 4 repeats the exact same condition -> deduplicates (no second page).
                            _seed_stop(pstore, stop_src, pt4, reason=reason)
                            _seed_live(pstore, other, pt4 - timedelta(seconds=1), 320)
                            pstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{stop_src}"] = json.dumps(
                                _rcpt(stop_src, pt3, pt4, published=20, committed=15, errors=0, refused=0)
                            )
                            pstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                                _rcpt(other, pt3, pt4, published=20, committed=15, errors=0, refused=peer_refused)
                            )
                            pp4: list[str] = []
                            pr4 = run_dnpl_alert_check(
                                pcli,
                                now=pt4,
                                ping_ok=lambda _e, _p=pp4: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=pp4: (_p.append("fail") or True),
                            )
                            assert pr4["status"] == "alert", pkey
                            assert pr4["fail_ping_attempted"] is False and pr4["deduplicated"] is True, (pkey, pr4)
                            assert pp4 == [], (pkey, pp4)
                            paired_checked += 1

    assert paired_checked == 64

    # Failed send on stop + simultaneous peer authority_refused=1 retries on Poll 4, then dedups on Poll 5.
    reset_dnpl_alert_monitor_fallback_state()
    fstore: dict[str, str] = {}
    fcli = _EscRedis(fstore, backend="python")
    _seed_errors_two_polls(fstore, fcli, "kalshi")
    for idx, send_ok in enumerate((False, True, True)):
        ws = t0 + timedelta(seconds=60 * (idx + 1))
        we = t0 + timedelta(seconds=60 * (idx + 2))
        _seed_stop(fstore, "polymarket", we, reason="identity_changed")
        _seed_live(fstore, "kalshi", we - timedelta(seconds=1), 400 + idx * 10)
        fstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", ws, we, published=20, committed=15, errors=0, refused=0)
        )
        fstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", ws, we, published=20, committed=15, errors=0, refused=1)
        )
        pf: list[str] = []
        fr = run_dnpl_alert_check(
            fcli,
            now=we,
            ping_ok=lambda _e, _p=pf: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=pf, _ok=send_ok: (_p.append("fail") or _ok),
        )
        assert fr["status"] == "alert" and fr["category"] == "failed_reconnect"
        if idx in (0, 1):
            assert fr["fail_ping_attempted"] is True and pf == ["fail"]
            assert fr["fail_ping_delivered"] is send_ok
        else:
            assert fr["fail_ping_attempted"] is False and fr["deduplicated"] is True and pf == []
        assert json.loads(fstore[MONITOR_STATE_REDIS_KEY])["outage_category"] == "failed_reconnect"

    # Coordinator 7888355722: prior acked authority_refused (while both feeds still publish)
    # must never consume the first confirmed stop alert, with or without peer_refused=1,
    # across both backends, both warning sources, both stopped sources, and warm/restarted monitor.
    def _seed_refusal_two_polls(store, cli, warn_src, *, count_base=100):
        other = "polymarket" if warn_src == "kalshi" else "kalshi"
        for idx in range(2):
            w_end = t0 + timedelta(seconds=60 * idx)
            w_start = w_end - timedelta(seconds=60)
            _seed_live(store, warn_src, w_end - timedelta(seconds=1), count_base + idx * 10)
            _seed_live(store, other, w_end - timedelta(seconds=1), count_base + 50 + idx * 10)
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{warn_src}"] = json.dumps(
                _rcpt(warn_src, w_start, w_end, published=20, committed=15, errors=0, refused=1)
            )
            store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                _rcpt(other, w_start, w_end, published=20, committed=15, errors=0, refused=0)
            )
            pings: list[str] = []
            r = run_dnpl_alert_check(
                cli,
                now=w_end,
                ping_ok=lambda _e, _p=pings: (_p.append("ok") or True),
                ping_fail=lambda _e, _p=pings: (_p.append("fail") or True),
            )
            assert r["status"] == "alert"
            assert r["category"] == "authority_refused"
            if idx == 0:
                assert pings == ["fail"] and r["fail_ping_delivered"] is True
            else:
                assert pings == [] and r["deduplicated"] is True

    refusal_checked = 0
    for backend in ("python", "lua"):
        for warn_src in ("kalshi", "polymarket"):
            for stop_src in ("kalshi", "polymarket"):
                other = "polymarket" if stop_src == "kalshi" else "kalshi"
                for reason, expected_cat in (
                    ("identity_changed", "failed_reconnect"),
                    ("authority_stopped", "explicit_stop"),
                ):
                    for restart in (False, True):
                        for peer_refused in (0, 1):
                            reset_dnpl_alert_monitor_fallback_state()
                            r2store: dict[str, str] = {}
                            r2cli = _EscRedis(r2store, backend=backend)
                            _seed_refusal_two_polls(r2store, r2cli, warn_src)
                            prev_st = json.loads(r2store[MONITOR_STATE_REDIS_KEY])
                            if restart:
                                reset_dnpl_alert_monitor_fallback_state()
                                r2cli = _EscRedis(r2store, backend=backend)

                            rt2 = t0 + timedelta(seconds=60)
                            rt3 = t0 + timedelta(seconds=120)
                            rt4 = t0 + timedelta(seconds=180)
                            _seed_stop(r2store, stop_src, rt3, reason=reason)
                            _seed_live(r2store, other, rt3 - timedelta(seconds=1), 300)
                            r2store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{stop_src}"] = json.dumps(
                                _rcpt(stop_src, rt2, rt3, published=20, committed=15, errors=0, refused=0)
                            )
                            r2store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                                _rcpt(other, rt2, rt3, published=20, committed=15, errors=0, refused=peer_refused)
                            )
                            rkey = (backend, warn_src, stop_src, reason, restart, peer_refused)
                            expected_r3 = (
                                "both_sources_stopped"
                                if expected_cat == "explicit_stop" and (warn_src != stop_src or peer_refused == 1)
                                else expected_cat
                            )
                            rp3: list[str] = []
                            rr3 = run_dnpl_alert_check(
                                r2cli,
                                now=rt3,
                                ping_ok=lambda _e, _p=rp3: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=rp3: (_p.append("fail") or True),
                            )
                            assert rr3["status"] == "alert", rkey
                            assert rr3["category"] == expected_r3, (rkey, rr3["category"])
                            assert rr3["fail_ping_attempted"] is True, (rkey, rr3)
                            assert rr3["fail_ping_delivered"] is True, (rkey, rr3)
                            assert rr3["deduplicated"] is False, (rkey, rr3)
                            assert rp3 == ["fail"], (rkey, rp3)
                            rst3 = json.loads(r2store[MONITOR_STATE_REDIS_KEY])
                            assert rst3["active_outage"] is True
                            assert rst3["outage_category"] == expected_r3
                            assert rst3["outage_id"] != prev_st["outage_id"]
                            assert rst3["fail_acknowledged"] is True

                            # Repeat on Poll 4 -> deduplicates (no second page).
                            _seed_stop(r2store, stop_src, rt4, reason=reason)
                            _seed_live(r2store, other, rt4 - timedelta(seconds=1), 320)
                            r2store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{stop_src}"] = json.dumps(
                                _rcpt(stop_src, rt3, rt4, published=20, committed=15, errors=0, refused=0)
                            )
                            r2store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{other}"] = json.dumps(
                                _rcpt(other, rt3, rt4, published=20, committed=15, errors=0, refused=peer_refused)
                            )
                            rp4: list[str] = []
                            rr4 = run_dnpl_alert_check(
                                r2cli,
                                now=rt4,
                                ping_ok=lambda _e, _p=rp4: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=rp4: (_p.append("fail") or True),
                            )
                            assert rr4["status"] == "alert", rkey
                            assert rr4["fail_ping_attempted"] is False and rr4["deduplicated"] is True, (rkey, rr4)
                            assert rp4 == [], (rkey, rp4)
                            refusal_checked += 1

    assert refusal_checked == 64

    # Failed send on stop after acked authority_refused retries on Poll 4, then dedups on Poll 5.
    reset_dnpl_alert_monitor_fallback_state()
    rfstore: dict[str, str] = {}
    rfcli = _EscRedis(rfstore, backend="python")
    _seed_refusal_two_polls(rfstore, rfcli, "kalshi")
    for idx, send_ok in enumerate((False, True, True)):
        ws = t0 + timedelta(seconds=60 * (idx + 1))
        we = t0 + timedelta(seconds=60 * (idx + 2))
        _seed_stop(rfstore, "polymarket", we, reason="identity_changed")
        _seed_live(rfstore, "kalshi", we - timedelta(seconds=1), 400 + idx * 10)
        rfstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _rcpt("polymarket", ws, we, published=20, committed=15, errors=0, refused=0)
        )
        rfstore[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _rcpt("kalshi", ws, we, published=20, committed=15, errors=0, refused=1)
        )
        prf: list[str] = []
        rfr = run_dnpl_alert_check(
            rfcli,
            now=we,
            ping_ok=lambda _e, _p=prf: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=prf, _ok=send_ok: (_p.append("fail") or _ok),
        )
        assert rfr["status"] == "alert" and rfr["category"] == "failed_reconnect"
        if idx in (0, 1):
            assert rfr["fail_ping_attempted"] is True and prf == ["fail"]
            assert rfr["fail_ping_delivered"] is send_ok
        else:
            assert rfr["fail_ping_attempted"] is False and rfr["deduplicated"] is True and prf == []
        assert json.loads(rfstore[MONITOR_STATE_REDIS_KEY])["outage_category"] == "failed_reconnect"


def test_unseen_committed_only_latch_survives_later_warning_receipt(monkeypatch):
    """Checker 7888434451: a lesser warning receipt must not overwrite an unseen committed-only latch."""
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        _PREVIEW_RECEIPT_ATOMIC_SET_LUA,
        should_replace_preview_receipt_failure,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    # 1. Pure Python predicate and Lua contract both enforce symmetric committed_only priority.
    co = _mk("kalshi", t_60, t_120, pub=0, com=1, fid="co-1")
    t_120_21 = t0 + timedelta(seconds=120, milliseconds=210)
    err_next = _mk("kalshi", t_120, t_120_21, pub=1, com=1, err=1, partial=True, fid="err-2")
    ref_next = _mk("kalshi", t_120, t_120_21, pub=1, com=1, ref=1, partial=True, fid="ref-2")
    co_next = _mk("kalshi", t_120, t_121, pub=0, com=2, partial=True, fid="co-2")
    assert should_replace_preview_receipt_failure(json.dumps(co), err_next) is False
    assert should_replace_preview_receipt_failure(json.dumps(co), ref_next) is False
    assert should_replace_preview_receipt_failure(json.dumps(co), co_next) is True
    assert should_replace_preview_receipt_failure(json.dumps(err_next), co_next) is True
    # Symmetric: older committed_only beats newer lesser warnings (preview_errors / authority_refused).
    assert should_replace_preview_receipt_failure(json.dumps(err_next), co) is True
    assert should_replace_preview_receipt_failure(json.dumps(ref_next), co) is True
    assert "if ef_committed_only and not new_committed_only then" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "if new_committed_only and not ef_committed_only then" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA

    class _LatchRedis(_FakeRedis):
        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

    # 2. End-to-end monitor escalation: acked preview_errors or authority_refused at +61,
    # unseen committed_only latch from [+60, +120], newer warning receipt at [+120, +121] ->
    # Poll at +121 MUST escalate immediately as committed_only_fallback across both sources & restarts.
    for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for restart in (False, True):
                reset_dnpl_alert_monitor_fallback_state()
                store: dict[str, str] = {}
                cli = _LatchRedis()
                cli.data = store

                def _live(s, ts, cnt):
                    store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                        "bound": True,
                        "authority_state": "ready",
                        "incarnation": 4,
                        "frames_published_total": cnt,
                        "last_frame_published_at": ts.isoformat(),
                        "dyno": "worker-ws.1",
                    })

                _live(src, t_60, 100)
                _live(peer, t_60, 200)
                store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                    _mk(src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref)
                )
                store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                    _mk(peer, t0, t_60, pub=10, com=5)
                )
                p1: list[str] = []
                r1 = run_dnpl_alert_check(
                    cli,
                    now=t_60 + timedelta(seconds=1),
                    ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                )
                assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]

                if restart:
                    reset_dnpl_alert_monitor_fallback_state()
                    cli = _LatchRedis()
                    cli.data = store

                # Unseen committed_only latch preserved alongside newer lesser warning receipt.
                co_snap = _mk(src, t_60, t_120, pub=0, com=1, fid=f"co-{src}")
                later_warn = _mk(src, t_120, t_121, pub=1, com=1, err=w_err, ref=w_ref, partial=True)
                assert should_replace_preview_receipt_failure(json.dumps(co_snap), later_warn) is False
                store[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}"] = json.dumps(co_snap)
                store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(later_warn)
                store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                    _mk(peer, t_60, t_120, pub=10, com=5)
                )
                _live(src, t_121 - timedelta(milliseconds=500), 101)
                _live(peer, t_121 - timedelta(milliseconds=500), 210)
                p2: list[str] = []
                r2 = run_dnpl_alert_check(
                    cli,
                    now=t_121,
                    ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                    ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                )
                key = (warn_cat, src, restart)
                assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (key, r2)
                assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (key, r2, p2)
                assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

    # 3. Checker 7888585871: symmetric priority when older committed_only arrives SECOND
    # (timeout/restash behind newer lesser warning OR late Redis write behind newer warning),
    # plus replay control verifying an already-seen committed_only failure_id is suppressed.
    import asyncio
    from app.utils import preview_receipt as pr_mod
    from app.utils.preview_receipt import PreviewReceipt, should_replace_preview_receipt

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        if should_replace_preview_receipt_failure(store_map.get(fail_key), snap):
            store_map[fail_key] = json.dumps(snap)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for restart in (False, True):
                for mode in ("restash_timeout", "late_redis_write"):
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    cli = _LatchRedis()
                    cli.data = store

                    def _live3(s, ts, cnt):
                        store[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                            "bound": True,
                            "authority_state": "ready",
                            "incarnation": 4,
                            "frames_published_total": cnt,
                            "last_frame_published_at": ts.isoformat(),
                            "dyno": "worker-ws.1",
                        })

                    _live3(src, t_60, 100)
                    _live3(peer, t_60, 200)
                    store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                        _mk(src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref)
                    )
                    store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk(peer, t0, t_60, pub=10, com=5)
                    )
                    p1: list[str] = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t_60 + timedelta(seconds=1),
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis()
                        cli.data = store

                    co_snap = _mk(src, t_60, t_120, pub=0, com=1, fid=f"co-sym-{mode}-{src}")
                    warn_snap = _mk(
                        src,
                        t_120,
                        t_120_21,
                        pub=1,
                        com=1,
                        err=w_err,
                        ref=w_ref,
                        partial=True,
                        fid=f"warn-sym-{mode}-{src}",
                    )
                    if mode == "restash_timeout":
                        async def _run_restash() -> None:
                            rec = PreviewReceipt(src, lambda: {})
                            # Newer lesser warning already landed in _pending_failure_snapshot AND Redis.
                            rec._restash_pending_failure(warn_snap)
                            _apply_atomic_write(store, warn_snap)
                            # Older committed_only times out -> _restash_pending_failure MUST retain it.
                            monkeypatch.setattr(
                                pr_mod,
                                "_write_preview_receipt_snapshot",
                                lambda _s, **_kw: asyncio.sleep(0, result=False),
                            )
                            assert await rec._write_tracked_snapshot(co_snap) is False
                            assert rec._pending_failure_snapshot is co_snap

                            # Flush succeeds against Redis mirror -> committed_only replaces warning latch.
                            async def _flush_write(snap, **_kw):
                                _apply_atomic_write(store, snap)
                                return True

                            monkeypatch.setattr(pr_mod, "_write_preview_receipt_snapshot", _flush_write)
                            assert await rec.flush_pending_failure() is True

                        asyncio.run(_run_restash())
                    else:
                        # Newer lesser warning landed in Redis first; older committed_only arrives second.
                        _apply_atomic_write(store, warn_snap)
                        _apply_atomic_write(store, co_snap)

                    store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                        _mk(peer, t_60, t_120, pub=10, com=5)
                    )
                    _live3(src, t_121 - timedelta(milliseconds=500), 101)
                    _live3(peer, t_121 - timedelta(milliseconds=500), 210)
                    p2: list[str] = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_121,
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    case_key = (warn_cat, src, restart, mode)
                    assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (
                        case_key,
                        r2,
                    )
                    assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (case_key, r2, p2)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, case_key

                    # Replay control (once per mode/src): late replay of already-seen failure_id
                    # behind a clean receipt must be suppressed and must not resurrect the outage.
                    if warn_cat == "preview_errors" and not restart and mode == "late_redis_write":
                        st_after = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        t_rec = datetime.fromisoformat(st_after["recovery_after"]) + timedelta(seconds=70)
                        _live3(src, t_rec - timedelta(seconds=1), 150)
                        _live3(peer, t_rec - timedelta(seconds=1), 250)
                        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}"] = json.dumps(
                            _mk(src, t_rec - timedelta(seconds=60), t_rec, pub=10, com=5)
                        )
                        store[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                            _mk(peer, t_rec - timedelta(seconds=60), t_rec, pub=10, com=5)
                        )
                        # Late replay writes the same already-seen committed_only failure_id to fail_key.
                        _apply_atomic_write(store, co_snap)
                        p3: list[str] = []
                        r3 = run_dnpl_alert_check(
                            cli,
                            now=t_rec,
                            ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                        )
                        assert r3["status"] == "ok" and p3 == ["ok"], (case_key, r3, p3)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, case_key


def test_coordinator_7889033780_zero_pub_refusal_and_shorter_severe_partial(monkeypatch):
    """Coordinator 7889033780: consistent zero-pub refusal priority and shorter severe partials."""
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        _PREVIEW_RECEIPT_ATOMIC_SET_LUA,
        _is_committed_only_snapshot,
        should_replace_preview_receipt,
        should_replace_preview_receipt_failure,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_59_8 = t0 + timedelta(seconds=59, milliseconds=800)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_120_21 = t0 + timedelta(seconds=120, milliseconds=210)
    t_121 = t0 + timedelta(seconds=121)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _LatchRedis(_FakeRedis):
        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        if should_replace_preview_receipt_failure(store_map.get(fail_key), snap):
            store_map[fail_key] = json.dumps(snap)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    # 1. Pure predicate + Lua contract for zero-publication refusal (pub=0, com=0, ref=1).
    zref = _mk("kalshi", t_60, t_120, pub=0, com=0, ref=1, fid="zref-1")
    err_next = _mk("kalshi", t_120, t_120_21, pub=5, com=2, err=1, partial=True, fid="err-2")
    ref_next = _mk("kalshi", t_120, t_120_21, pub=5, com=2, ref=1, partial=True, fid="ref-2")
    assert _is_committed_only_snapshot(zref) is True
    assert _is_committed_only_snapshot(err_next) is False
    assert _is_committed_only_snapshot(ref_next) is False
    assert should_replace_preview_receipt_failure(json.dumps(zref), err_next) is False
    assert should_replace_preview_receipt_failure(json.dumps(zref), ref_next) is False
    assert should_replace_preview_receipt_failure(json.dumps(err_next), zref) is True
    assert should_replace_preview_receipt_failure(json.dumps(ref_next), zref) is True
    assert "ef_committed_only = (ef_pub == 0 and (ef_com > 0 or ef_ref > 0))" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "new_committed_only = (new_pub == 0 and (new_com > 0 or new_ref > 0))" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "old_committed_only = (old_pub == 0 and (old_com > 0 or old_ref > 0))" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    # 2. Finding 1: ack publishing warning at +61, then zero-pub refusal [+60, +120] plus
    # later publishing warning [+120, +120.21] in EITHER arrival order -> must escalate to
    # committed_only_fallback at +121, and repeat poll is deduplicated.
    for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for restart in (False, True):
                for order in ("refusal_first", "warning_first"):
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    cli = _LatchRedis()
                    cli.data = store
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)
                    _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref, fid="w1"))
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    p1: list[str] = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t_60 + timedelta(seconds=1),
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis()
                        cli.data = store

                    zref_snap = _mk(src, t_60, t_120, pub=0, com=0, ref=1, fid=f"zref-{src}-{order}")
                    warn_snap = _mk(
                        src, t_120, t_120_21, pub=5, com=2, err=w_err, ref=w_ref,
                        partial=True, fid=f"warn-{src}-{order}",
                    )
                    if order == "refusal_first":
                        _apply_atomic_write(store, zref_snap)
                        _apply_atomic_write(store, warn_snap)
                    else:
                        _apply_atomic_write(store, warn_snap)
                        _apply_atomic_write(store, zref_snap)
                    _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                    _set_live(store, src, t_121 - timedelta(milliseconds=500), 105)
                    _set_live(store, peer, t_121 - timedelta(milliseconds=500), 210)

                    p2: list[str] = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_121,
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    key = (warn_cat, src, restart, order)
                    assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (key, r2)
                    assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (key, r2, p2)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

                    # Repeat poll stays deduplicated.
                    p3: list[str] = []
                    r3 = run_dnpl_alert_check(
                        cli,
                        now=t_121 + timedelta(seconds=1),
                        ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                    )
                    assert r3["status"] == "alert" and r3["deduplicated"] is True and p3 == [], (key, r3, p3)

    # 3. Finding 2: ack publishing warning covering [0, 60] (recorded in observed_failure_windows),
    # then a DIFFERENT delayed partial [0, 59.8] with pub=0, com=1 (or pub=0, com=0, ref=1) ->
    # must escalate immediately as committed_only_fallback across all 8 combinations.
    for sev_label, s_com, s_ref in (("committed_only", 1, 0), ("zero_pub_refusal", 0, 1)):
        for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
            for src in ("kalshi", "polymarket"):
                peer = "polymarket" if src == "kalshi" else "kalshi"
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store = {}
                    cli = _LatchRedis()
                    cli.data = store
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)
                    _apply_atomic_write(
                        store, _mk(src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref, fid=f"w0-{src}")
                    )
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    p1 = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t_60 + timedelta(seconds=1),
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]
                    obs = json.loads(store[MONITOR_STATE_REDIS_KEY])["sources"][src]["observed_failure_windows"]
                    assert obs, obs

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis()
                        cli.data = store

                    shorter_sev = _mk(
                        src, t0, t_59_8, pub=0, com=s_com, ref=s_ref,
                        partial=True, fid=f"sev-598-{sev_label}-{src}",
                    )
                    _apply_atomic_write(store, shorter_sev)
                    _set_live(store, src, t_60 + timedelta(seconds=2), 101)
                    _set_live(store, peer, t_60 + timedelta(seconds=2), 201)

                    p2 = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_60 + timedelta(seconds=2),
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    key = (sev_label, warn_cat, src, restart)
                    assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (key, r2)
                    assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (key, r2, p2)

                    # Already-handled stop control: shorter [0, 59.8] partial after committed_only_fallback
                    # was already handled must stay suppressed.
                    if sev_label == "committed_only" and warn_cat == "preview_errors" and not restart:
                        shorter_dup_stop = _mk(
                            src, t0, t_59_8, pub=0, com=1, partial=True, fid=f"dup-stop-{src}",
                        )
                        store[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}"] = json.dumps(shorter_dup_stop)
                        p3 = []
                        r3 = run_dnpl_alert_check(
                            cli,
                            now=t_60 + timedelta(seconds=3),
                            ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                        )
                        assert r3["status"] == "alert" and r3["deduplicated"] is True and p3 == [], (key, r3, p3)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

    # 4. Suppression control: genuine duplicate warning [0, 59.8] (distinct failure_id,
    # still publishing) during an acked [0, 60] warning stays suppressed.
    for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
        reset_dnpl_alert_monitor_fallback_state()
        store = {}
        cli = _LatchRedis()
        cli.data = store
        _set_live(store, "kalshi", t_60, 100)
        _set_live(store, "polymarket", t_60, 200)
        _apply_atomic_write(store, _mk("kalshi", t0, t_60, pub=10, com=5, err=w_err, ref=w_ref, fid="w-orig"))
        _apply_atomic_write(store, _mk("polymarket", t0, t_60, pub=10, com=5))
        p1 = []
        r1 = run_dnpl_alert_check(
            cli,
            now=t_60 + timedelta(seconds=1),
            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
        )
        assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]

        dup_warn = _mk(
            "kalshi", t0, t_59_8, pub=5, com=2, err=w_err, ref=w_ref, partial=True, fid="w-dup-598",
        )
        store[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi"] = json.dumps(dup_warn)
        p2 = []
        r2 = run_dnpl_alert_check(
            cli,
            now=t_60 + timedelta(seconds=2),
            ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
        )
        assert r2["status"] == "alert" and r2["deduplicated"] is True and p2 == [], (warn_cat, r2, p2)
        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi" not in store, warn_cat


def test_coordinator_7889242283_missing_and_stale_receipt_escalate_to_confirmed_stop(monkeypatch):
    """Coordinator 7889242283: acked missing_receipt/stale_receipt never hides a later confirmed stop."""
    from app.utils.dnpl_alert_monitor import (
        _MONITOR_STATE_ATOMIC_SET_LUA,
        _NON_STOP_WARNING_CATEGORIES,
        _is_state_superseded,
    )
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        should_replace_preview_receipt,
        should_replace_preview_receipt_failure,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Both state writers (Lua contract + Python _is_state_superseded) treat missing_receipt
    # and stale_receipt identically to preview_errors/authority_refused for same-ms escalation.
    for cat in ("missing_receipt", "stale_receipt"):
        assert cat in _NON_STOP_WARNING_CATEGORIES
        assert f"cat == '{cat}'" in _MONITOR_STATE_ATOMIC_SET_LUA
        existing = {
            "active_outage": True,
            "fail_acknowledged": True,
            "outage_category": cat,
            "outage_opened_at": T0.isoformat(),
            "recovery_after": T0.isoformat(),
            "write_token": "tok-old",
        }
        for stop_cat in ("explicit_stop", "failed_reconnect", "committed_only_fallback"):
            assert _is_state_superseded(
                existing,
                new_ms=int(round(T0.timestamp() * 1000)),
                new_active=True,
                new_acked=False,
                expected_token="tok-stale",
                new_category=stop_cat,
            ) is False, (cat, stop_cat)

    t0 = T0.replace(microsecond=0)
    t_59_8 = t0 + timedelta(seconds=59, milliseconds=800)
    t_60 = t0 + timedelta(seconds=60)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _LatchRedis(_FakeRedis):
        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        if should_replace_preview_receipt_failure(store_map.get(fail_key), snap):
            store_map[fail_key] = json.dumps(snap)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _set_stop(store_map: dict[str, str], s: str, ts: datetime, reason: str) -> None:
        store_map[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{s}"] = json.dumps({
            "source": s,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": ts.isoformat(),
            "reason": reason,
            "dyno": "worker-ws.1",
        })
        store_map.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}", None)

    # 2. Exact Coordinator 7889242283 matrix: 32 missing_receipt + 32 stale_receipt cases.
    for peer_cat in ("missing_receipt", "stale_receipt"):
        for warn_src in ("kalshi", "polymarket"):
            peer = "polymarket" if warn_src == "kalshi" else "kalshi"
            for stop_src in ("kalshi", "polymarket"):
                live_src = "polymarket" if stop_src == "kalshi" else "kalshi"
                for stop_reason, expected_cat in (
                    ("authority_stopped", "explicit_stop"),
                    ("identity_changed", "failed_reconnect"),
                ):
                    for with_refusal in (False, True):
                        for restart in (False, True):
                            reset_dnpl_alert_monitor_fallback_state()
                            store: dict[str, str] = {}
                            cli = _LatchRedis()
                            cli.data = store

                            # Poll 1: warn_src publishing with preview_errors; peer bound with missing/stale receipt.
                            _set_live(store, warn_src, t_60, 100)
                            _set_live(store, peer, t_60, 200)
                            _apply_atomic_write(
                                store,
                                _mk(warn_src, t0, t_60, pub=10, com=5, err=3, fid=f"pe1-{warn_src}"),
                            )
                            if peer_cat == "stale_receipt":
                                _apply_atomic_write(
                                    store,
                                    _mk(peer, t0 - timedelta(seconds=300), t0 - timedelta(seconds=240), pub=10, com=5),
                                )
                            p1: list[str] = []
                            r1 = run_dnpl_alert_check(
                                cli,
                                now=t_60 + timedelta(seconds=1),
                                ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                            )
                            key = (peer_cat, warn_src, stop_src, stop_reason, with_refusal, restart)
                            assert r1["status"] == "alert" and r1["category"] == peer_cat and p1 == ["fail"], (key, r1, p1)

                            # Poll 2: one minute later, peer receipt still missing/stale.
                            _set_live(store, warn_src, t_120, 110)
                            _set_live(store, peer, t_120, 210)
                            _apply_atomic_write(
                                store,
                                _mk(warn_src, t_60, t_120, pub=10, com=5, err=2, fid=f"pe2-{warn_src}"),
                            )
                            p2: list[str] = []
                            r2 = run_dnpl_alert_check(
                                cli,
                                now=t_120 + timedelta(seconds=1),
                                ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                            )
                            assert r2["status"] == "alert" and r2["deduplicated"] is True and p2 == [], (key, r2, p2)
                            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["outage_category"] == peer_cat

                            if restart:
                                reset_dnpl_alert_monitor_fallback_state()
                                cli = _LatchRedis()
                                cli.data = store

                            # Poll 3: both receipts available; fresh stop marker on stop_src, live marker removed.
                            _apply_atomic_write(
                                store,
                                _mk(
                                    stop_src,
                                    t_120,
                                    t_180,
                                    pub=10,
                                    com=5,
                                    ref=1 if with_refusal else 0,
                                    fid=f"ref-{stop_src}" if with_refusal else "",
                                ),
                            )
                            _apply_atomic_write(
                                store, _mk(live_src, t_120, t_180, pub=10, com=5)
                            )
                            _set_live(store, live_src, t_180, 300)
                            _set_stop(store, stop_src, t_180 + timedelta(seconds=1), stop_reason)

                            p3: list[str] = []
                            r3 = run_dnpl_alert_check(
                                cli,
                                now=t_180 + timedelta(seconds=1),
                                ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                            )
                            assert r3["status"] == "alert" and r3["immediate_page"] is True, (key, r3)
                            assert r3["fail_ping_attempted"] is True and p3 == ["fail"], (key, r3, p3)
                            expected_cats = (
                                ("explicit_stop", "both_sources_stopped")
                                if expected_cat == "explicit_stop"
                                else (expected_cat,)
                            )
                            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["outage_category"] in expected_cats, (
                                key,
                                store[MONITOR_STATE_REDIS_KEY],
                            )

                            # Poll 4: unchanged stop is deduplicated (0/32 repeat sends).
                            p4: list[str] = []
                            r4 = run_dnpl_alert_check(
                                cli,
                                now=t_180 + timedelta(seconds=2),
                                ping_ok=lambda _e, _p=p4: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p4: (_p.append("fail") or True),
                            )
                            assert r4["status"] == "alert" and r4["deduplicated"] is True and p4 == [], (key, r4, p4)

    # 3. Shorter severe partial when peer receipt was missing: ack missing_receipt covering [0, 60]
    # (preview_errors recorded in observed_failure_windows), then store a distinct delayed partial [0, 59.8]
    # with pub=0, com=1 -> escalates immediately; genuine duplicate warning [0, 59.8] stays suppressed.
    for is_severe, expected_ping in ((False, []), (True, ["fail"])):
        reset_dnpl_alert_monitor_fallback_state()
        store = {}
        cli = _LatchRedis()
        cli.data = store
        _set_live(store, "kalshi", t_60, 100)
        _set_live(store, "polymarket", t_60, 200)
        _apply_atomic_write(store, _mk("kalshi", t0, t_60, pub=10, com=5, err=2, fid="mr-w0"))
        p1 = []
        r1 = run_dnpl_alert_check(
            cli,
            now=t_60 + timedelta(seconds=1),
            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
        )
        assert r1["status"] == "alert" and r1["category"] == "missing_receipt" and p1 == ["fail"]

        delayed = (
            _mk("kalshi", t0, t_59_8, pub=0, com=1, partial=True, fid="mr-sev-598")
            if is_severe
            else _mk("kalshi", t0, t_59_8, pub=5, com=2, err=2, partial=True, fid="mr-dup-598")
        )
        _apply_atomic_write(store, delayed)
        _apply_atomic_write(store, _mk("polymarket", t0, t_60, pub=10, com=5))
        _set_live(store, "kalshi", t_60 + timedelta(seconds=2), 101)
        _set_live(store, "polymarket", t_60 + timedelta(seconds=2), 201)
        p2 = []
        r2 = run_dnpl_alert_check(
            cli,
            now=t_60 + timedelta(seconds=2),
            ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
        )
        assert p2 == expected_ping, (is_severe, r2, p2)
        if is_severe:
            assert r2["category"] == "committed_only_fallback"
            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["outage_category"] == "committed_only_fallback"
        else:
            assert r2["deduplicated"] is True
            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["outage_category"] == "missing_receipt"


def test_checker_7889379552_failed_clear_preserves_warning_and_post_recovery_shorter_stop(monkeypatch):
    """Checker 7889379552 (failed clear hides newer warning) and 7889324392 (post-recovery shorter stop)."""
    from app.utils.dnpl_alert_monitor import _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        _PREVIEW_RECEIPT_ATOMIC_SET_LUA,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Lua contracts + pure merge_preview_receipt_failure checks.
    assert "ef.later_warning = cand_lw" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "fdoc.later_warning = best_lw" in _PREVIEW_RECEIPT_ATOMIC_SET_LUA
    assert "expected_lw_id = ARGV[2] or ''" in _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA
    assert "cur.later_warning" in _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA

    t0 = T0.replace(microsecond=0)
    t_0_2 = t0 + timedelta(milliseconds=200)
    t_59_5 = t0 + timedelta(seconds=59, milliseconds=500)
    t_59_8 = t0 + timedelta(seconds=59, milliseconds=800)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_119_5 = t0 + timedelta(seconds=119, milliseconds=500)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    t_180 = t0 + timedelta(seconds=180)
    t_180_6 = t0 + timedelta(seconds=180, milliseconds=600)
    t_181 = t0 + timedelta(seconds=181)
    t_240 = t0 + timedelta(seconds=240)
    t_240_6 = t0 + timedelta(seconds=240, milliseconds=600)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    co_a = _mk("kalshi", t0, t_60, pub=0, com=1, fid="A")
    warn_b = _mk("kalshi", t_60, t_120, pub=5, com=2, err=1, fid="B")
    merged_ab = merge_preview_receipt_failure(json.dumps(co_a), warn_b)
    assert merged_ab is not None and merged_ab["failure_id"] == "A"
    assert merged_ab["later_warning"]["failure_id"] == "B"
    merged_ba = merge_preview_receipt_failure(json.dumps(warn_b), co_a)
    assert merged_ba is not None and merged_ba["failure_id"] == "A"
    assert merged_ba["later_warning"]["failure_id"] == "B"
    co_c = _mk("kalshi", t_60, t_120 - timedelta(seconds=1), pub=0, com=2, fid="C")
    merged_abc = merge_preview_receipt_failure(json.dumps(merged_ab), co_c)
    assert merged_abc is not None and merged_abc["failure_id"] == "C"
    assert merged_abc["later_warning"]["failure_id"] == "B"

    class _LatchRedis(_FakeRedis):
        def __init__(self):
            super().__init__()
            self.fail_clear_once = False

        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            if self.fail_clear_once and any(k.startswith(PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX) for k in keys):
                self.fail_clear_once = False
                raise OSError("simulated clear I/O error")
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    # 2. Checker 7889379552: failed clear on acked stop must NOT drop a newer warning
    # or send an early OK on the first clean minute; second clean minute sends OK.
    for init_kind, i_com, i_ref in (("co", 1, 0), ("zref", 0, 1)):
        for warn_kind, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
            for src in ("kalshi", "polymarket"):
                peer = "polymarket" if src == "kalshi" else "kalshi"
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    cli = _LatchRedis()
                    cli.data = store

                    # Warm through t0 (clears missing_monitor_state baseline), then healthy poll at +59.5.
                    for w_idx, w_off in enumerate((-120, -60, 0)):
                        w_ts = t0 + timedelta(seconds=w_off)
                        _set_live(store, src, w_ts, 70 + w_idx * 10)
                        _set_live(store, peer, w_ts, 170 + w_idx * 10)
                        _apply_atomic_write(
                            store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5)
                        )
                        _apply_atomic_write(
                            store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5)
                        )
                        run_dnpl_alert_check(
                            cli,
                            now=w_ts,
                            ping_ok=lambda _e: True,
                            ping_fail=lambda _e: True,
                        )
                    pw: list[str] = []
                    rw = run_dnpl_alert_check(
                        cli,
                        now=t_59_5,
                        ping_ok=lambda _e, _p=pw: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=pw: (_p.append("fail") or True),
                    )
                    assert rw["status"] == "ok", (init_kind, warn_kind, src, restart, rw)

                    # Full minute ending +60: zero pub, 1 commit or 1 refusal (fid="A").
                    _apply_atomic_write(
                        store, _mk(src, t0, t_60, pub=0, com=i_com, ref=i_ref, fid=f"A-{src}")
                    )
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 210)
                    # Fail just the matching failure-record clear with an I/O error.
                    cli.fail_clear_once = True
                    p1: list[str] = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t_119_5,
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    key = (init_kind, warn_kind, src, restart)
                    assert r1["status"] == "alert" and r1["category"] == "committed_only_fallback", (key, r1)
                    assert p1 == ["fail"], (key, p1)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" in store, key

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis()
                        cli.data = store

                    # Newer warning arrives in minute ending +120 while A is still in fail_key.
                    _apply_atomic_write(
                        store,
                        _mk(src, t_60, t_120, pub=5, com=2, err=w_err, ref=w_ref, fid=f"B-{src}"),
                    )
                    # Both feeds publish cleanly in minute ending +180 (replaces main receipt).
                    _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                    _set_live(store, src, t_180, 120)
                    _set_live(store, peer, t_180, 230)

                    # Poll +180.6: MUST withhold OK, MUST NOT resend acknowledged stop A, clears fail_key.
                    p2: list[str] = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_180_6,
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    assert r2["status"] == "alert" and r2["ok_ping_sent"] is False, (key, r2)
                    assert r2["fail_ping_attempted"] is False and p2 == [], (key, r2, p2)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

                    # Next clean minute ending +240 -> poll +240.6 sends OK.
                    _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
                    _set_live(store, src, t_240, 130)
                    _set_live(store, peer, t_240, 240)
                    p3: list[str] = []
                    r3 = run_dnpl_alert_check(
                        cli,
                        now=t_240_6,
                        ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                    )
                    assert r3["status"] == "ok" and r3["ok_ping_sent"] is True and p3 == ["ok"], (key, r3, p3)

    # 3. Checker 7889324392: after clean +181 recovery from an acked [0, 60] warning,
    # a distinct shorter severe partial [0.2, 59.8] MUST escalate (16/16), while a
    # shorter duplicate warning and a shorter partial after an already-handled stop stay OK.
    for warn_cat, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
        for sev_kind, s_com, s_ref in (("co", 1, 0), ("zref", 0, 1)):
            for src in ("kalshi", "polymarket"):
                peer = "polymarket" if src == "kalshi" else "kalshi"
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store = {}
                    cli = _LatchRedis()
                    cli.data = store
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)
                    _apply_atomic_write(
                        store, _mk(src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref, fid=f"w-{src}")
                    )
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    p1 = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t_61,
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    assert r1["status"] == "alert" and r1["category"] == warn_cat and p1 == ["fail"]

                    # Clean minutes ending +120 and +180 -> recover cleanly at +181.
                    _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                    _set_live(store, src, t_120, 110)
                    _set_live(store, peer, t_120, 210)
                    run_dnpl_alert_check(
                        cli,
                        now=t_121,
                        ping_ok=lambda _e: True,
                        ping_fail=lambda _e: True,
                    )
                    _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                    _set_live(store, src, t_180, 120)
                    _set_live(store, peer, t_180, 220)
                    r_rec = run_dnpl_alert_check(
                        cli,
                        now=t_181,
                        ping_ok=lambda _e: True,
                        ping_fail=lambda _e: True,
                    )
                    key = (warn_cat, sev_kind, src, restart)
                    assert r_rec["status"] == "ok", (key, r_rec)

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _LatchRedis()
                        cli.data = store

                    _apply_atomic_write(
                        store,
                        _mk(src, t_0_2, t_59_8, pub=0, com=s_com, ref=s_ref, partial=True, fid=f"sev-{src}"),
                    )
                    p2 = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_181 + timedelta(milliseconds=100),
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (key, r2)
                    assert p2 == ["fail"], (key, r2, p2)

    # Controls after +181 recovery: duplicate shorter warning AND shorter partial after handled stop stay OK.
    for is_severe_init in (False, True):
        reset_dnpl_alert_monitor_fallback_state()
        store = {}
        cli = _LatchRedis()
        cli.data = store
        _set_live(store, "kalshi", t_60, 100)
        _set_live(store, "polymarket", t_60, 200)
        init_doc = (
            _mk("kalshi", t0, t_60, pub=0, com=1, fid="init-sev")
            if is_severe_init
            else _mk("kalshi", t0, t_60, pub=10, com=5, err=1, fid="init-warn")
        )
        _apply_atomic_write(store, init_doc)
        _apply_atomic_write(store, _mk("polymarket", t0, t_60, pub=10, com=5))
        run_dnpl_alert_check(cli, now=t_61, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        for we, poll_t, cnt in ((t_120, t_121, 110), (t_180, t_181, 120)):
            _apply_atomic_write(store, _mk("kalshi", we - timedelta(seconds=60), we, pub=10, com=5))
            _apply_atomic_write(store, _mk("polymarket", we - timedelta(seconds=60), we, pub=10, com=5))
            _set_live(store, "kalshi", we, cnt)
            _set_live(store, "polymarket", we, cnt + 100)
            run_dnpl_alert_check(cli, now=poll_t, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        dup_doc = (
            _mk("kalshi", t_0_2, t_59_8, pub=0, com=1, partial=True, fid="dup-sev")
            if is_severe_init
            else _mk("kalshi", t_0_2, t_59_8, pub=5, com=2, err=1, partial=True, fid="dup-warn")
        )
        _apply_atomic_write(store, dup_doc)
        pc: list[str] = []
        rc = run_dnpl_alert_check(
            cli,
            now=t_181 + timedelta(milliseconds=100),
            ping_ok=lambda _e, _p=pc: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=pc: (_p.append("fail") or True),
        )
        assert rc["status"] == "ok" and pc == ["ok"], (is_severe_init, rc, pc)


def test_checker_7889749646_marker_read_fault_preserves_unseen_severe_receipt(monkeypatch):
    """Checker 7889749646: unavailable_evidence from a marker MGET fault must never consume fail_key."""
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)
    t_240 = t0 + timedelta(seconds=240)
    t_241 = t0 + timedelta(seconds=241)
    t_300 = t0 + timedelta(seconds=300)
    t_301 = t0 + timedelta(seconds=301)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _FaultyMarkerRedis(_FakeRedis):
        def __init__(self):
            super().__init__()
            self.fail_marker_mget_once = False

        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

        def mget(self, keys):
            if (
                self.fail_marker_mget_once
                and len(keys) == 4
                and any(k.startswith(PREVIEW_AUTHORITY_LIVE_KEY_PREFIX) for k in keys)
            ):
                self.fail_marker_mget_once = False
                raise OSError("simulated 4-key marker MGET fault")
            return super().mget(keys)

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    # Exact 32-case matrix: warn_src x stop_src x warn_kind x stop_kind x restart.
    for warn_src in ("kalshi", "polymarket"):
        warn_peer = "polymarket" if warn_src == "kalshi" else "kalshi"
        for stop_src in ("kalshi", "polymarket"):
            stop_peer = "polymarket" if stop_src == "kalshi" else "kalshi"
            for warn_kind, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
                for stop_kind, s_com, s_ref in (("co", 1, 0), ("zref", 0, 1)):
                    for restart in (False, True):
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        cli = _FaultyMarkerRedis()
                        cli.data = store

                        # 1. Warm both feeds with clean receipts through t0.
                        for w_idx, w_off in enumerate((-120, -60, 0)):
                            w_ts = t0 + timedelta(seconds=w_off)
                            _set_live(store, warn_src, w_ts, 70 + w_idx * 10)
                            _set_live(store, warn_peer, w_ts, 170 + w_idx * 10)
                            _apply_atomic_write(
                                store, _mk(warn_src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5)
                            )
                            _apply_atomic_write(
                                store, _mk(warn_peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5)
                            )
                            run_dnpl_alert_check(
                                cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True
                            )

                        # 2. Warn while publishing at +60, acknowledge at +61.
                        _apply_atomic_write(
                            store, _mk(warn_src, t0, t_60, pub=10, com=5, err=w_err, ref=w_ref, fid=f"w-{warn_src}")
                        )
                        _apply_atomic_write(store, _mk(warn_peer, t0, t_60, pub=10, com=5))
                        _set_live(store, warn_src, t_60, 100)
                        _set_live(store, warn_peer, t_60, 200)
                        p1: list[str] = []
                        r1 = run_dnpl_alert_check(
                            cli,
                            now=t_61,
                            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                        )
                        key = (warn_src, stop_src, warn_kind, stop_kind, restart)
                        assert r1["status"] == "alert" and r1["category"] == warn_kind and p1 == ["fail"], (key, r1)

                        # 3. At +120 store full minute with zero pub and 1 commit or 1 refusal on stop_src.
                        sev_fid = f"S-{stop_src}-{stop_kind}"
                        _apply_atomic_write(
                            store, _mk(stop_src, t_60, t_120, pub=0, com=s_com, ref=s_ref, fid=sev_fid)
                        )
                        _apply_atomic_write(store, _mk(stop_peer, t_60, t_120, pub=10, com=5))
                        _set_live(store, stop_src, t_120, 110)
                        _set_live(store, stop_peer, t_120, 210)

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                            cli = _FaultyMarkerRedis()
                            cli.data = store

                        # 4. Poll +121 with I/O error ONLY on first 4-key marker MGET.
                        cli.fail_marker_mget_once = True
                        pf: list[str] = []
                        rf = run_dnpl_alert_check(
                            cli,
                            now=t_121,
                            ping_ok=lambda _e, _p=pf: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pf: (_p.append("fail") or True),
                        )
                        assert rf["category"] == "unavailable_evidence", (key, rf)
                        # Must preserve fail_key AND must NOT record sev_fid in seen_failure_ids.
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{stop_src}" in store, key
                        st_fault = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert sev_fid not in (st_fault.get("seen_failure_ids") or []), (key, st_fault)

                        # 5. Clean minute ending +180 -> poll +181 MUST escalate immediately as committed_only_fallback.
                        _apply_atomic_write(store, _mk(stop_src, t_120, t_180, pub=10, com=5))
                        _apply_atomic_write(store, _mk(stop_peer, t_120, t_180, pub=10, com=5))
                        _set_live(store, stop_src, t_180, 120)
                        _set_live(store, stop_peer, t_180, 220)
                        p2: list[str] = []
                        r2 = run_dnpl_alert_check(
                            cli,
                            now=t_181,
                            ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                        )
                        assert r2["status"] == "alert" and r2["category"] == "committed_only_fallback", (key, r2)
                        assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (key, r2, p2)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{stop_src}" not in store, key
                        st_esc = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert sev_fid in (st_esc.get("seen_failure_ids") or []), (key, st_esc)

                        # 6. Clean minutes ending +240, +300 -> polls +241, +301 send zero extra fail pings and recover OK.
                        saw_ok = False
                        for we, poll_t, cnt in ((t_240, t_241, 130), (t_300, t_301, 140)):
                            _apply_atomic_write(store, _mk(stop_src, we - timedelta(seconds=60), we, pub=10, com=5))
                            _apply_atomic_write(store, _mk(stop_peer, we - timedelta(seconds=60), we, pub=10, com=5))
                            _set_live(store, stop_src, we, cnt)
                            _set_live(store, stop_peer, we, cnt + 100)
                            pn: list[str] = []
                            rn = run_dnpl_alert_check(
                                cli,
                                now=poll_t,
                                ping_ok=lambda _e, _p=pn: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=pn: (_p.append("fail") or True),
                            )
                            assert "fail" not in pn, (key, poll_t, rn, pn)
                            if rn["status"] == "ok" and pn == ["ok"]:
                                saw_ok = True
                        assert saw_ok, key


def test_checker_7889852194_concurrent_clear_promotion_and_replacement_never_send_early_ok(monkeypatch):
    """Checker 7889794077 & 7889852194: concurrent clear promotion or replacement never sends early OK."""
    from app.utils.dnpl_alert_monitor import (
        _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA,
        _clear_preview_receipt_failure,
    )
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Lua contract checks for return 3 (replaced) and return 2 (promoted).
    assert "if tostring(cur.failure_id or '') ~= expected_id then\n  return 3\nend" in (
        _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA
    )
    assert "return 2" in _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA

    t0 = T0.replace(microsecond=0)
    t_59_5 = t0 + timedelta(seconds=59, milliseconds=500)
    t_60 = t0 + timedelta(seconds=60)
    t_119_5 = t0 + timedelta(seconds=119, milliseconds=500)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_180_21 = t0 + timedelta(seconds=180, milliseconds=210)
    t_180_30 = t0 + timedelta(seconds=180, milliseconds=300)
    t_240 = t0 + timedelta(seconds=240)
    t_240_30 = t0 + timedelta(seconds=240, milliseconds=300)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    class _FallbackRaceRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str]):
            super().__init__()
            self.data = store_map
            self.fail_clear_once = False
            self.inject_before_clear = None

        def get(self, key):
            if self.inject_before_clear is not None and key.startswith(PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX):
                fn = self.inject_before_clear
                self.inject_before_clear = None
                fn()
            return self.data.get(key)

        def delete(self, *keys):
            if self.fail_clear_once and any(k.startswith(PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX) for k in keys):
                self.fail_clear_once = False
                raise OSError("simulated clear I/O error")
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

    class _EvalRaceRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str]):
            super().__init__()
            self.data = store_map
            self.fail_clear_once = False
            self.inject_before_clear = None

        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                if self.fail_clear_once:
                    self.fail_clear_once = False
                    raise OSError("simulated Lua clear I/O error")
                if self.inject_before_clear is not None:
                    fn = self.inject_before_clear
                    self.inject_before_clear = None
                    fn()
                cur_raw = self.data.get(key)
                expected_id = str(args[0] or "")
                expected_lw_id = str(args[1] or "") if len(args) > 1 else ""
                if not cur_raw or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if not isinstance(cur, dict):
                    return 0
                if str(cur.get("failure_id") or "") != expected_id:
                    return 3
                lw = cur.get("later_warning")
                if isinstance(lw, dict):
                    lw_id = str(lw.get("failure_id") or "")
                    if lw_id and lw_id != expected_lw_id:
                        self.data[key] = json.dumps(lw)
                        return 2
                self.data.pop(key, None)
                return 1
            # Single-writer state persistence preserving the caller's exact state_token.
            self.data[key] = args[0]
            return 1

    # Also test unit return values of _clear_preview_receipt_failure for both paths.
    for use_eval in (False, True):
        s_map = {
            f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi": json.dumps(
                _mk("kalshi", t0, t_60, pub=0, com=1, fid="other")
            )
        }
        c_obj = _EvalRaceRedis(s_map) if use_eval else _FallbackRaceRedis(s_map)
        assert _clear_preview_receipt_failure(c_obj, "kalshi", "expected") == "replaced"
        s_map[f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            {**_mk("kalshi", t0, t_60, pub=0, com=1, fid="exp"), "later_warning": _mk("kalshi", t_60, t_120, pub=5, com=2, err=1, fid="lw")}
        )
        assert _clear_preview_receipt_failure(c_obj, "kalshi", "exp") == "promoted"
        assert _clear_preview_receipt_failure(c_obj, "kalshi", "lw") == "deleted"
        assert _clear_preview_receipt_failure(c_obj, "kalshi", "lw") == "missing"

    # Full matrix across both implementations (fallback & Lua eval), both feeds, both init stops,
    # both warning promotions and both replacement stops, warm & restarted.
    for use_eval in (False, True):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for init_kind, i_com, i_ref in (("co", 1, 0), ("zref", 0, 1)):
                for race_kind, r_pub, r_com, r_err, r_ref in (
                    ("promote_err", 5, 2, 1, 0),
                    ("promote_ref", 5, 2, 0, 1),
                    ("replace_co", 0, 1, 0, 0),
                    ("replace_zref", 0, 0, 0, 1),
                ):
                    for restart in (False, True):
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        cli = _EvalRaceRedis(store) if use_eval else _FallbackRaceRedis(store)

                        # Warm both feeds through t0, healthy poll at +59.5.
                        for w_idx, w_off in enumerate((-120, -60, 0)):
                            w_ts = t0 + timedelta(seconds=w_off)
                            _set_live(store, src, w_ts, 70 + w_idx * 10)
                            _set_live(store, peer, w_ts, 170 + w_idx * 10)
                            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                        run_dnpl_alert_check(cli, now=t_59_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                        # [0, +60] severe stop A; ack at +119.5 while clear fails so A stays in fail_key.
                        _apply_atomic_write(
                            store, _mk(src, t0, t_60, pub=0, com=i_com, ref=i_ref, fid=f"A-{src}")
                        )
                        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                        _set_live(store, src, t_60, 100)
                        _set_live(store, peer, t_60, 200)
                        cli.fail_clear_once = True
                        p1: list[str] = []
                        r1 = run_dnpl_alert_check(
                            cli,
                            now=t_119_5,
                            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                        )
                        key = (use_eval, src, init_kind, race_kind, restart)
                        assert r1["status"] == "alert" and r1["category"] == "committed_only_fallback", (key, r1)
                        assert p1 == ["fail"], (key, p1)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" in store, key

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                            cli = _EvalRaceRedis(store) if use_eval else _FallbackRaceRedis(store)

                        # Clean minutes ending +120 and +180.
                        _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                        _set_live(store, src, t_180, 120)
                        _set_live(store, peer, t_180, 220)

                        # Inject 210ms partial BETWEEN monitor read of fail_key and clear call.
                        partial_doc = _mk(
                            src,
                            t_180,
                            t_180_21,
                            pub=r_pub,
                            com=r_com,
                            err=r_err,
                            ref=r_ref,
                            partial=True,
                            fid=f"R-{race_kind}-{src}",
                        )
                        cli.inject_before_clear = lambda _s=store, _d=partial_doc: _apply_atomic_write(_s, _d)

                        p2: list[str] = []
                        r2 = run_dnpl_alert_check(
                            cli,
                            now=t_180_30,
                            ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                        )
                        # MUST withhold OK on BOTH promotion and replacement, without resending acked stop A.
                        assert r2["status"] == "alert" and r2["ok_ping_sent"] is False, (key, r2)
                        assert "ok" not in p2, (key, r2, p2)
                        assert r2["fail_ping_attempted"] is False and p2 == [], (key, r2, p2)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

                        # Minute [+180, +240] started before the +180.21 partial ended, so +240.30 holds;
                        # full post-partial clean minute [+240, +300] polled at +300.30 recovers OK.
                        _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
                        _set_live(store, src, t_240, 130)
                        _set_live(store, peer, t_240, 230)
                        p3: list[str] = []
                        r3 = run_dnpl_alert_check(
                            cli,
                            now=t_240_30,
                            ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                        )
                        assert "fail" not in p3, (key, r3, p3)
                        assert r3["status"] == "alert" and r3["ok_ping_sent"] is False, (key, r3)

                        t_300 = t0 + timedelta(seconds=300)
                        t_300_30 = t0 + timedelta(seconds=300, milliseconds=300)
                        _apply_atomic_write(store, _mk(src, t_240, t_300, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_240, t_300, pub=10, com=5))
                        _set_live(store, src, t_300, 140)
                        _set_live(store, peer, t_300, 240)
                        p4: list[str] = []
                        r4 = run_dnpl_alert_check(
                            cli,
                            now=t_300_30,
                            ping_ok=lambda _e, _p=p4: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p4: (_p.append("fail") or True),
                        )
                        assert r4["status"] == "ok" and r4["ok_ping_sent"] is True and p4 == ["ok"], (key, r4, p4)


def test_checker_7889985008_lost_clear_reply_and_late_duplicate_nested_warning(monkeypatch):
    """Checker 7889985008 & Coordinator 7889991867: lost clear reply and late duplicate nested warning."""
    from app.utils.dnpl_alert_monitor import _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")
    t0 = T0.replace(microsecond=0)
    t_59_5 = t0 + timedelta(seconds=59, milliseconds=500)
    t_60 = t0 + timedelta(seconds=60)
    t_119_5 = t0 + timedelta(seconds=119, milliseconds=500)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_180_21 = t0 + timedelta(seconds=180, milliseconds=210)
    t_180_30 = t0 + timedelta(seconds=180, milliseconds=300)
    t_240 = t0 + timedelta(seconds=240)
    t_240_30 = t0 + timedelta(seconds=240, milliseconds=300)
    t_300 = t0 + timedelta(seconds=300)
    t_300_30 = t0 + timedelta(seconds=300, milliseconds=300)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    class _EvalLostReplyRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str]):
            super().__init__()
            self.data = store_map
            self.fail_clear_once = False
            self.inject_before_clear = None
            self.post_exec_raise = False
            self.after_promote_before_get = None

        def get(self, key):
            if self.after_promote_before_get is not None and key.startswith(PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX):
                fn = self.after_promote_before_get
                self.after_promote_before_get = None
                fn()
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

        def eval(self, script, numkeys, key, *args):
            if script == _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA:
                assert numkeys == 1
                if self.inject_before_clear is not None:
                    fn = self.inject_before_clear
                    self.inject_before_clear = None
                    fn()
                if self.fail_clear_once:
                    self.fail_clear_once = False
                    raise OSError("simulated pre-exec clear I/O error")
                cur_raw = self.data.get(key)
                expected_id = str(args[0] or "")
                expected_lw_id = str(args[1] or "") if len(args) > 1 else ""
                if not cur_raw or not expected_id:
                    return 0
                cur = json.loads(cur_raw)
                if not isinstance(cur, dict):
                    return 0
                if str(cur.get("failure_id") or "") != expected_id:
                    rc = 3
                else:
                    lw = cur.get("later_warning")
                    if isinstance(lw, dict):
                        lw_id = str(lw.get("failure_id") or "")
                        if lw_id and lw_id != expected_lw_id:
                            self.data[key] = json.dumps(lw)
                            rc = 2
                        else:
                            self.data.pop(key, None)
                            rc = 1
                    else:
                        self.data.pop(key, None)
                        rc = 1
                if self.post_exec_raise and rc in (2, 3):
                    self.post_exec_raise = False
                    raise OSError("simulated lost clear reply after exec")
                return rc
            self.data[key] = args[0]
            return 1

    # 1. Lost clear reply (32 cases: post_exec_error & pre_exec_error x 4 partial kinds x 2 feeds x restart).
    for err_mode in ("post_exec_error", "pre_exec_error"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for race_kind, r_pub, r_com, r_err, r_ref in (
                ("promote_err", 5, 2, 1, 0),
                ("promote_ref", 5, 2, 0, 1),
                ("replace_co", 0, 1, 0, 0),
                ("replace_zref", 0, 0, 0, 1),
            ):
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    cli = _EvalLostReplyRedis(store)
                    for w_idx, w_off in enumerate((-120, -60, 0)):
                        w_ts = t0 + timedelta(seconds=w_off)
                        _set_live(store, src, w_ts, 70 + w_idx * 10)
                        _set_live(store, peer, w_ts, 170 + w_idx * 10)
                        _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    run_dnpl_alert_check(cli, now=t_59_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    _apply_atomic_write(store, _mk(src, t0, t_60, pub=0, com=1, fid=f"A-{src}"))
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)
                    cli.fail_clear_once = True
                    r1 = run_dnpl_alert_check(cli, now=t_119_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    key = (err_mode, src, race_kind, restart)
                    assert r1["status"] == "alert" and r1["category"] == "committed_only_fallback", (key, r1)

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _EvalLostReplyRedis(store)

                    _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                    _set_live(store, src, t_180, 120)
                    _set_live(store, peer, t_180, 220)

                    partial_doc = _mk(
                        src, t_180, t_180_21, pub=r_pub, com=r_com, err=r_err, ref=r_ref,
                        partial=True, fid=f"R-{err_mode}-{race_kind}-{src}",
                    )
                    cli.inject_before_clear = lambda _s=store, _d=partial_doc: _apply_atomic_write(_s, _d)
                    if err_mode == "post_exec_error":
                        cli.post_exec_raise = True
                    else:
                        cli.fail_clear_once = True

                    p2: list[str] = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_180_30,
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    assert r2["status"] == "alert" and r2["ok_ping_sent"] is False, (key, r2)
                    assert "ok" not in p2 and p2 == [], (key, r2, p2)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

                    # Minute [+180, +240] started before +180.21; full post-partial clean minute at +300.30 sends OK.
                    _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
                    _set_live(store, src, t_240, 130)
                    _set_live(store, peer, t_240, 230)
                    p3: list[str] = []
                    r3 = run_dnpl_alert_check(
                        cli,
                        now=t_240_30,
                        ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                    )
                    assert r3["status"] == "alert" and r3["ok_ping_sent"] is False and "fail" not in p3, (key, r3, p3)
                    _apply_atomic_write(store, _mk(src, t_240, t_300, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_240, t_300, pub=10, com=5))
                    _set_live(store, src, t_300, 140)
                    _set_live(store, peer, t_300, 240)
                    p4: list[str] = []
                    r4 = run_dnpl_alert_check(
                        cli,
                        now=t_300_30,
                        ping_ok=lambda _e, _p=p4: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p4: (_p.append("fail") or True),
                    )
                    assert r4["status"] == "ok" and r4["ok_ping_sent"] is True and p4 == ["ok"], (key, r4, p4)

    # 2. Successful promotion (return 2) + late duplicate of original +60 stop A before fresh GET (16 cases).
    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        for init_kind, i_com, i_ref in (("co", 1, 0), ("zref", 0, 1)):
            for warn_kind, w_err, w_ref in (("preview_errors", 1, 0), ("authority_refused", 0, 1)):
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store = {}
                    cli = _EvalLostReplyRedis(store)
                    for w_idx, w_off in enumerate((-120, -60, 0)):
                        w_ts = t0 + timedelta(seconds=w_off)
                        _set_live(store, src, w_ts, 70 + w_idx * 10)
                        _set_live(store, peer, w_ts, 170 + w_idx * 10)
                        _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    run_dnpl_alert_check(cli, now=t_59_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    orig_a = _mk(src, t0, t_60, pub=0, com=i_com, ref=i_ref, fid=f"A-dup-{src}")
                    _apply_atomic_write(store, orig_a)
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)
                    cli.fail_clear_once = True
                    r1 = run_dnpl_alert_check(cli, now=t_119_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    key = (src, init_kind, warn_kind, restart)
                    assert r1["status"] == "alert" and r1["category"] == "committed_only_fallback", (key, r1)

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _EvalLostReplyRedis(store)

                    _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                    _set_live(store, src, t_180, 120)
                    _set_live(store, peer, t_180, 220)

                    new_w = _mk(
                        src, t_180, t_180_21, pub=5, com=2, err=w_err, ref=w_ref,
                        partial=True, fid=f"W-nested-{warn_kind}-{src}",
                    )
                    cli.inject_before_clear = lambda _s=store, _d=new_w: _apply_atomic_write(_s, _d)
                    # Between promotion returning 2 and the fresh GET, replay original stop A with same ID.
                    cli.after_promote_before_get = lambda _s=store, _a=orig_a: _apply_atomic_write(_s, _a)

                    p2 = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=t_180_30,
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    assert r2["status"] == "alert" and r2["ok_ping_sent"] is False, (key, r2)
                    assert "ok" not in p2 and p2 == [], (key, r2, p2)
                    assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key

    # 3. Quiet duplicate control: already-acknowledged warning nested inside replayed stop A stays OK.
    reset_dnpl_alert_monitor_fallback_state()
    store = {}
    cli = _EvalLostReplyRedis(store)
    for w_idx, w_off in enumerate((-120, -60, 0)):
        w_ts = t0 + timedelta(seconds=w_off)
        _set_live(store, "kalshi", w_ts, 70 + w_idx * 10)
        _set_live(store, "polymarket", w_ts, 170 + w_idx * 10)
        _apply_atomic_write(store, _mk("kalshi", w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
        _apply_atomic_write(store, _mk("polymarket", w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
        run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    # Ack warning W0 at +61 so W0 is already in seen_failure_ids.
    acked_w = _mk("kalshi", t0, t_60, pub=5, com=2, err=1, fid="W0-acked")
    _apply_atomic_write(store, acked_w)
    _apply_atomic_write(store, _mk("polymarket", t0, t_60, pub=10, com=5))
    _set_live(store, "kalshi", t_60, 100)
    _set_live(store, "polymarket", t_60, 200)
    run_dnpl_alert_check(cli, now=t0 + timedelta(seconds=61), ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    # Ack stop A0 at +119.5 with failed clear, then clean minutes +120, +180.
    orig_a0 = _mk("kalshi", t0, t_60, pub=0, com=1, fid="A0-acked")
    _apply_atomic_write(store, orig_a0)
    cli.fail_clear_once = True
    run_dnpl_alert_check(cli, now=t_119_5, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
    _apply_atomic_write(store, _mk("kalshi", t_60, t_120, pub=10, com=5))
    _apply_atomic_write(store, _mk("polymarket", t_60, t_120, pub=10, com=5))
    _apply_atomic_write(store, _mk("kalshi", t_120, t_180, pub=10, com=5))
    _apply_atomic_write(store, _mk("polymarket", t_120, t_180, pub=10, com=5))
    _set_live(store, "kalshi", t_180, 120)
    _set_live(store, "polymarket", t_180, 220)
    # Nested already-acked W0 replayed inside already-acked A0 on lost reply -> MUST stay quiet and send OK.
    nested_acked = {**orig_a0, "later_warning": acked_w}
    cli.inject_before_clear = lambda _s=store, _d=nested_acked: _s.__setitem__(
        f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}kalshi", json.dumps(_d)
    )
    cli.post_exec_raise = True
    pq: list[str] = []
    rq = run_dnpl_alert_check(
        cli,
        now=t_180_30,
        ping_ok=lambda _e, _p=pq: (_p.append("ok") or True),
        ping_fail=lambda _e, _p=pq: (_p.append("fail") or True),
    )
    assert rq["status"] == "ok" and rq["ok_ping_sent"] is True and pq == ["ok"], (rq, pq)


def test_checker_7890232348_unavailable_evidence_escalates_to_confirmed_stop(monkeypatch):
    """Checker 7890232348 & Coordinator 7890249140: acked unavailable_evidence escalates on confirmed stop."""
    from app.utils.dnpl_alert_monitor import (
        _MONITOR_STATE_ATOMIC_SET_LUA,
        _NON_STOP_WARNING_CATEGORIES,
        _is_state_superseded,
    )
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Both state writers (Lua contract + Python _is_state_superseded) treat unavailable_evidence
    # as escalatable to confirmed stops at equal state_updated_at_ms.
    assert "unavailable_evidence" in _NON_STOP_WARNING_CATEGORIES
    assert "cat == 'unavailable_evidence'" in _MONITOR_STATE_ATOMIC_SET_LUA
    existing = {
        "active_outage": True,
        "fail_acknowledged": True,
        "outage_category": "unavailable_evidence",
        "outage_opened_at": T0.isoformat(),
        "recovery_after": T0.isoformat(),
        "write_token": "tok-old",
    }
    for stop_cat in ("explicit_stop", "failed_reconnect", "committed_only_fallback"):
        assert _is_state_superseded(
            existing,
            new_ms=int(round(T0.timestamp() * 1000)),
            new_active=True,
            new_acked=False,
            expected_token="tok-stale",
            new_category=stop_cat,
        ) is False, stop_cat

    t0 = T0.replace(microsecond=0)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _FaultyMarkerRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str]):
            super().__init__()
            self.data = store_map
            self.fail_marker_mget_once = False

        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

        def mget(self, keys):
            if (
                self.fail_marker_mget_once
                and len(keys) == 4
                and any(k.startswith(PREVIEW_AUTHORITY_LIVE_KEY_PREFIX) for k in keys)
            ):
                self.fail_marker_mget_once = False
                raise OSError("simulated 4-key marker MGET fault")
            return super().mget(keys)

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _set_stop(store_map: dict[str, str], s: str, ts: datetime, reason: str) -> None:
        store_map[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{s}"] = json.dumps({
            "source": s,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": ts.isoformat(),
            "reason": reason,
            "dyno": "worker-ws.1",
        })
        store_map.pop(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}", None)

    # 2. Exact 32-case matrix: 4 stop kinds x 2 feeds x second_fault x restart.
    for stop_kind in ("explicit_stop", "failed_reconnect", "committed_only", "zero_pub_refusal"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for second_fault in (False, True):
                for restart in (False, True):
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    cli = _FaultyMarkerRedis(store)

                    # Warm both feeds through +1s, clean full minutes ending +60.
                    for w_idx, w_off in enumerate((-120, -60, 0)):
                        w_ts = t0 + timedelta(seconds=w_off)
                        _set_live(store, src, w_ts, 70 + w_idx * 10)
                        _set_live(store, peer, w_ts, 170 + w_idx * 10)
                        _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    run_dnpl_alert_check(cli, now=t0 + timedelta(seconds=1), ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    t_60 = t0 + timedelta(seconds=60)
                    _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                    _set_live(store, src, t_60, 100)
                    _set_live(store, peer, t_60, 200)

                    # At +61 fail only the first 4-key health marker MGET; ack unavailable_evidence.
                    cli.fail_marker_mget_once = True
                    p1: list[str] = []
                    r1 = run_dnpl_alert_check(
                        cli,
                        now=t0 + timedelta(seconds=61),
                        ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                    )
                    key = (stop_kind, src, second_fault, restart)
                    assert r1["status"] == "alert" and r1["category"] == "unavailable_evidence" and p1 == ["fail"], (key, r1)
                    st1 = json.loads(store[MONITOR_STATE_REDIS_KEY])
                    oid1 = st1["outage_id"]

                    stop_end = t0 + timedelta(seconds=120)
                    if second_fault:
                        _apply_atomic_write(store, _mk(src, t_60, stop_end, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_60, stop_end, pub=10, com=5))
                        _set_live(store, src, stop_end, 110)
                        _set_live(store, peer, stop_end, 210)
                        cli.fail_marker_mget_once = True
                        p1b: list[str] = []
                        r1b = run_dnpl_alert_check(
                            cli,
                            now=t0 + timedelta(seconds=121),
                            ping_ok=lambda _e, _p=p1b: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p1b: (_p.append("fail") or True),
                        )
                        assert r1b["category"] == "unavailable_evidence" and p1b == [], (key, r1b, p1b)
                        prev_end = stop_end
                        stop_end = t0 + timedelta(seconds=180)
                    else:
                        prev_end = t_60

                    if restart:
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _FaultyMarkerRedis(store)

                    # Introduce confirmed stop at stop_end.
                    if stop_kind == "explicit_stop":
                        _apply_atomic_write(store, _mk(src, prev_end, stop_end, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, prev_end, stop_end, pub=10, com=5))
                        _set_live(store, peer, stop_end, 220)
                        _set_stop(store, src, stop_end + timedelta(seconds=1), "authority_stopped")
                        expected_cat = "explicit_stop"
                    elif stop_kind == "failed_reconnect":
                        _apply_atomic_write(store, _mk(src, prev_end, stop_end, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, prev_end, stop_end, pub=10, com=5))
                        _set_live(store, peer, stop_end, 220)
                        _set_stop(store, src, stop_end + timedelta(seconds=1), "identity_changed")
                        expected_cat = "failed_reconnect"
                    elif stop_kind == "committed_only":
                        _apply_atomic_write(
                            store, _mk(src, prev_end, stop_end, pub=0, com=1, fid=f"co-{src}")
                        )
                        _apply_atomic_write(store, _mk(peer, prev_end, stop_end, pub=10, com=5))
                        _set_live(store, src, stop_end, 120)
                        _set_live(store, peer, stop_end, 220)
                        expected_cat = "committed_only_fallback"
                    else:
                        _apply_atomic_write(
                            store, _mk(src, prev_end, stop_end, pub=0, com=0, ref=1, fid=f"zr-{src}")
                        )
                        _apply_atomic_write(store, _mk(peer, prev_end, stop_end, pub=10, com=5))
                        _set_live(store, src, stop_end, 120)
                        _set_live(store, peer, stop_end, 220)
                        expected_cat = "committed_only_fallback"

                    p2: list[str] = []
                    r2 = run_dnpl_alert_check(
                        cli,
                        now=stop_end + timedelta(seconds=1),
                        ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                    )
                    expected_cats = (
                        ("explicit_stop", "both_sources_stopped")
                        if expected_cat == "explicit_stop"
                        else (expected_cat,)
                    )
                    assert r2["status"] == "alert" and r2["category"] in expected_cats, (key, r2)
                    assert r2["fail_ping_attempted"] is True and p2 == ["fail"], (key, r2, p2)
                    st2 = json.loads(store[MONITOR_STATE_REDIS_KEY])
                    assert st2["outage_category"] in expected_cats and st2["outage_id"] != oid1, (key, st2)

                    # Repeat poll 1s later stays deduplicated (0/32 duplicate stops).
                    p3: list[str] = []
                    r3 = run_dnpl_alert_check(
                        cli,
                        now=stop_end + timedelta(seconds=2),
                        ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                        ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                    )
                    assert r3["status"] == "alert" and r3["deduplicated"] is True and p3 == [], (key, r3, p3)


def test_checker_7890715615_overlapping_worker_superseded_escalation_preserves_unseen_stop(monkeypatch):
    """Checker 7890715615: superseded Worker A never burns an unsent stop into Worker B's newer state."""
    from app.utils.dnpl_alert_monitor import _MONITOR_STATE_ATOMIC_SET_LUA
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Lua lexical order & guard contract check (must be in scope before preserve_on_superseded).
    pos_old_acked = _MONITOR_STATE_ATOMIC_SET_LUA.index("local old_acked = (cur.fail_acknowledged == true) and 1 or 0")
    pos_esc_fn = _MONITOR_STATE_ATOMIC_SET_LUA.index("local function is_escalation_over_warning(old_cat, new_cat)")
    pos_preserve = _MONITOR_STATE_ATOMIC_SET_LUA.index("local function preserve_on_superseded()")
    assert pos_old_acked < pos_preserve
    assert pos_esc_fn < pos_preserve
    assert (
        "if new_acked == 0 and is_escalation_over_warning(cur.outage_category, nxt.outage_category) then"
        in _MONITOR_STATE_ATOMIC_SET_LUA[pos_preserve:]
    )

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)
    t_240 = t0 + timedelta(seconds=240)
    t_241 = t0 + timedelta(seconds=241)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _InterleavingRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str]):
            super().__init__()
            self.data = store_map
            self.fail_marker_mget_once = False
            self.after_state_mget_hook = None

        def get(self, key):
            return self.data.get(key)

        def delete(self, *keys):
            removed = 0
            for k in keys:
                if self.data.pop(k, None) is not None:
                    removed += 1
            return removed

        def mget(self, keys):
            if (
                self.fail_marker_mget_once
                and len(keys) == 4
                and any(k.startswith(PREVIEW_AUTHORITY_LIVE_KEY_PREFIX) for k in keys)
            ):
                self.fail_marker_mget_once = False
                raise OSError("simulated Worker B marker MGET fault")
            vals = super().mget(keys)
            if self.after_state_mget_hook is not None and MONITOR_STATE_REDIS_KEY in keys:
                fn = self.after_state_mget_hook
                self.after_state_mget_hook = None
                fn()
            return vals

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    # 2. Exact 32-case matrix: init_kind x src x stop_kind x b_offset_ms x restart.
    for init_kind in ("preview_errors", "unavailable_evidence"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for stop_kind, s_com, s_ref in (("co", 1, 0), ("zref", 0, 1)):
                for b_offset_ms in (1, 250):
                    for restart in (False, True):
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        cli_a = _InterleavingRedis(store)
                        cli_b = _InterleavingRedis(store)

                        # Warm both feeds through t0.
                        for w_idx, w_off in enumerate((-120, -60, 0)):
                            w_ts = t0 + timedelta(seconds=w_off)
                            _set_live(store, src, w_ts, 70 + w_idx * 10)
                            _set_live(store, peer, w_ts, 170 + w_idx * 10)
                            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            run_dnpl_alert_check(cli_a, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                        # Ack initial preview_errors or unavailable_evidence at +61.
                        _set_live(store, src, t_60, 100)
                        _set_live(store, peer, t_60, 200)
                        if init_kind == "preview_errors":
                            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, err=1, fid=f"w-{src}"))
                        else:
                            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5))
                            cli_a.fail_marker_mget_once = True
                        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                        p1: list[str] = []
                        r1 = run_dnpl_alert_check(
                            cli_a,
                            now=t_61,
                            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
                        )
                        key = (init_kind, src, stop_kind, b_offset_ms, restart)
                        assert r1["status"] == "alert" and r1["category"] == init_kind and p1 == ["fail"], (key, r1)

                        # At +120 store full severe minute S on src.
                        sev_fid = f"S-{src}-{stop_kind}-{b_offset_ms}"
                        _apply_atomic_write(
                            store, _mk(src, t_60, t_120, pub=0, com=s_com, ref=s_ref, fid=sev_fid)
                        )
                        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                        _set_live(store, src, t_120, 110)
                        _set_live(store, peer, t_120, 210)

                        # Interleave: right after Worker A reads state/receipts at +121.000,
                        # Worker B runs at +121.001 / +121.250 with a faulted 4-key marker MGET.
                        def _run_worker_b(_cb=cli_b, _off=b_offset_ms) -> None:
                            _cb.fail_marker_mget_once = True
                            run_dnpl_alert_check(
                                _cb,
                                now=t_121 + timedelta(milliseconds=_off),
                                ping_ok=lambda _e: True,
                                ping_fail=lambda _e: True,
                            )

                        cli_a.after_state_mget_hook = _run_worker_b
                        pa: list[str] = []
                        ra = run_dnpl_alert_check(
                            cli_a,
                            now=t_121,
                            ping_ok=lambda _e, _p=pa: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pa: (_p.append("fail") or True),
                        )
                        assert pa == ["fail"] and ra["superseded"] is False, (key, ra, pa)
                        assert ra["status"] == "alert" and ra["category"] == "committed_only_fallback", (key, ra)
                        assert f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" not in store, key
                        st_after_a = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert st_after_a["outage_category"] == "committed_only_fallback", (key, st_after_a)

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                        cli_next = _InterleavingRedis(store)

                        # Clean minutes at +180 and +240 -> +181 and +241 send zero duplicate fail pings.
                        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                        _set_live(store, src, t_180, 120)
                        _set_live(store, peer, t_180, 220)
                        p2: list[str] = []
                        r2 = run_dnpl_alert_check(
                            cli_next,
                            now=t_181,
                            ping_ok=lambda _e, _p=p2: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p2: (_p.append("fail") or True),
                        )
                        assert "fail" not in p2, (key, r2, p2)

                        _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
                        _set_live(store, src, t_240, 130)
                        _set_live(store, peer, t_240, 230)
                        p3: list[str] = []
                        r3 = run_dnpl_alert_check(
                            cli_next,
                            now=t_241,
                            ping_ok=lambda _e, _p=p3: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p3: (_p.append("fail") or True),
                        )
                        assert "fail" not in p3, (key, r3, p3)


def test_checker_7890854584_ack_in_flight_and_short_stop_marker_escalation(monkeypatch):
    """Checker 7891177772 / 7890854584: real two-thread interleaving for in-flight B & short stops."""
    import threading

    from app.utils.dnpl_alert_monitor import _MONITOR_STATE_ATOMIC_SET_LUA
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Lua parity checks: evidence_unavailable flag on preserve_on_superseded and same_ms_escalation;
    #    new_ms < old_ms escalates confirmed stops over any non-stop warning regardless of old_acked.
    pos_preserve = _MONITOR_STATE_ATOMIC_SET_LUA.index("local function preserve_on_superseded()")
    pos_new_ms_lt = _MONITOR_STATE_ATOMIC_SET_LUA.index("if new_ms < old_ms then")
    pos_new_ms_eq = _MONITOR_STATE_ATOMIC_SET_LUA.index("if new_ms == old_ms then")
    assert (
        "if new_acked == 0 and is_escalation_over_warning(cur.outage_category, nxt.outage_category) then"
        in _MONITOR_STATE_ATOMIC_SET_LUA[pos_preserve:pos_new_ms_lt]
    )
    assert (
        "if old_active == 1 and new_active == 1 and new_acked == 0 then"
        in _MONITOR_STATE_ATOMIC_SET_LUA[pos_new_ms_lt:pos_new_ms_eq]
    )
    assert (
        "is_escalation_over_warning(cur.outage_category, nxt.outage_category)"
        in _MONITOR_STATE_ATOMIC_SET_LUA[pos_new_ms_lt:pos_new_ms_eq]
    )
    assert (
        "old_acked == 1 or cur.outage_category == 'unavailable_evidence'"
        not in _MONITOR_STATE_ATOMIC_SET_LUA[pos_new_ms_lt:pos_new_ms_eq]
    )
    assert (
        "if old_active == 1 and new_active == 1 and new_acked == 0 then"
        in _MONITOR_STATE_ATOMIC_SET_LUA[pos_new_ms_eq:]
    )

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_119_94 = t0 + timedelta(seconds=119, milliseconds=940)
    t_119_98 = t0 + timedelta(seconds=119, milliseconds=980)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)
    t_240 = t0 + timedelta(seconds=240)
    t_241 = t0 + timedelta(seconds=241)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, partial=False, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": partial,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _InterleavingRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str], lock: threading.Lock):
            super().__init__()
            self.data = store_map
            self._lock = lock
            self.fail_marker_mget_once = False
            self.after_state_mget_hook = None

        def get(self, key):
            with self._lock:
                return self.data.get(key)

        def set(self, key, val, ex=None, **kwargs):
            with self._lock:
                self.data[key] = val
                return True

        def delete(self, *keys):
            with self._lock:
                removed = 0
                for k in keys:
                    if self.data.pop(k, None) is not None:
                        removed += 1
                return removed

        def mget(self, keys):
            with self._lock:
                if (
                    self.fail_marker_mget_once
                    and len(keys) == 4
                    and any(k.startswith(PREVIEW_AUTHORITY_LIVE_KEY_PREFIX) for k in keys)
                ):
                    self.fail_marker_mget_once = False
                    raise OSError("simulated Worker B marker MGET fault")
                vals = [self.data.get(k) for k in keys]
                hook = self.after_state_mget_hook if MONITOR_STATE_REDIS_KEY in keys else None
                if hook is not None:
                    self.after_state_mget_hook = None
            if hook is not None:
                hook()
            return vals

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _warm_and_init(cli_a, store, src, peer, init_kind):
        for w_idx, w_off in enumerate((-120, -60, 0)):
            w_ts = t0 + timedelta(seconds=w_off)
            _set_live(store, src, w_ts, 70 + w_idx * 10)
            _set_live(store, peer, w_ts, 170 + w_idx * 10)
            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            run_dnpl_alert_check(cli_a, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _set_live(store, src, t_60, 100)
        _set_live(store, peer, t_60, 200)
        if init_kind == "clean":
            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5))
            _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
            p1: list[str] = []
            r1 = run_dnpl_alert_check(
                cli_a,
                now=t_61,
                ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
                ping_fail=lambda _e, _p=p1: (_p.append("fail") or True),
            )
            assert r1["status"] == "ok" and p1 == ["ok"]
            return
        send_ok = not init_kind.startswith("refused_")
        base_kind = init_kind.removeprefix("refused_")
        if base_kind == "preview_errors":
            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, err=1, fid=f"w-{src}"))
        elif base_kind == "authority_refused":
            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, ref=1, fid=f"w-{src}"))
        elif base_kind == "missing_receipt":
            store.pop(f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}", None)
            store.pop(f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}", None)
        else:
            _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5))
            cli_a.fail_marker_mget_once = True
        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
        p1 = []
        r1 = run_dnpl_alert_check(
            cli_a,
            now=t_61,
            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p1: (_p.append("fail") or send_ok),
        )
        assert r1["status"] == "alert" and r1["category"] == base_kind and p1 == ["fail"]
        assert r1["fail_ping_delivered"] is send_ok

    def _run_interleaved_ab(cli_a, cli_b, b_offset_ms, *, a_ping_ok_val=True):
        """Run two real run_dnpl_alert_check calls: A reads, pauses; B faults marker MGET and pauses in ping_fail."""
        a_read_done = threading.Event()
        release_a = threading.Event()
        b_in_fail = threading.Event()
        release_b = threading.Event()
        a_pings: list[str] = []
        b_pings: list[str] = []
        a_out: dict = {}
        b_out: dict = {}

        def _pause_a() -> None:
            a_read_done.set()
            release_a.wait(timeout=5.0)

        def _b_fail(_e) -> bool:
            b_pings.append("fail")
            b_in_fail.set()
            release_b.wait(timeout=5.0)
            return True

        cli_a.after_state_mget_hook = _pause_a
        cli_b.fail_marker_mget_once = True

        t_a = threading.Thread(
            target=lambda: a_out.update(
                run_dnpl_alert_check(
                    cli_a,
                    now=t_121,
                    ping_ok=lambda _e: (a_pings.append("ok") or True),
                    ping_fail=lambda _e: (a_pings.append("fail") or a_ping_ok_val),
                )
            )
        )
        t_b = threading.Thread(
            target=lambda: b_out.update(
                run_dnpl_alert_check(
                    cli_b,
                    now=t_121 + timedelta(milliseconds=b_offset_ms),
                    ping_ok=lambda _e: (b_pings.append("ok") or True),
                    ping_fail=_b_fail,
                )
            )
        )
        t_a.start()
        assert a_read_done.wait(timeout=5.0)
        t_b.start()
        assert b_in_fail.wait(timeout=5.0)
        release_a.set()
        t_a.join(timeout=5.0)
        release_b.set()
        t_b.join(timeout=5.0)
        assert not t_a.is_alive() and not t_b.is_alive()
        return a_out, b_out, a_pings, b_pings

    # 2. Case 1 (32/32 + refused authority_refused / missing_receipt controls): two real interleaved calls.
    case1_configs = [
        (init_kind, src, stop_kind, s_com, s_ref, b_offset_ms, restart)
        for init_kind in ("clean", "refused_preview_errors")
        for src in ("kalshi", "polymarket")
        for stop_kind, s_com, s_ref in (("co", 1, 0), ("zref", 0, 1))
        for b_offset_ms in (1, 250)
        for restart in (False, True)
    ] + [
        (init_kind, src, "co", 1, 0, b_offset_ms, False)
        for init_kind in ("refused_authority_refused", "refused_missing_receipt")
        for src in ("kalshi", "polymarket")
        for b_offset_ms in (1, 250)
    ]
    for init_kind, src, stop_kind, s_com, s_ref, b_offset_ms, restart in case1_configs:
        peer = "polymarket" if src == "kalshi" else "kalshi"
        key = ("ack_in_flight", init_kind, src, stop_kind, b_offset_ms, restart)
        reset_dnpl_alert_monitor_fallback_state()
        store: dict[str, str] = {}
        lock = threading.Lock()
        cli_a = _InterleavingRedis(store, lock)
        cli_b = _InterleavingRedis(store, lock)
        _warm_and_init(cli_a, store, src, peer, init_kind)

        sev_fid = f"S-{init_kind}-{src}-{stop_kind}-{b_offset_ms}"
        _apply_atomic_write(store, _mk(src, t_60, t_120, pub=0, com=s_com, ref=s_ref, fid=sev_fid))
        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
        _set_live(store, src, t_120, 110)
        _set_live(store, peer, t_120, 210)

        ra, rb, a_pings, b_pings = _run_interleaved_ab(cli_a, cli_b, b_offset_ms)
        assert ra["status"] == "alert" and ra["category"] == "committed_only_fallback", (key, ra, rb)
        assert ra["superseded"] is False and a_pings == ["fail"], (key, ra, a_pings, b_pings)
        st_after = json.loads(store[MONITOR_STATE_REDIS_KEY])
        assert st_after["outage_category"] == "committed_only_fallback", (key, st_after)
        assert st_after["fail_acknowledged"] is True, (key, st_after)

        if restart:
            reset_dnpl_alert_monitor_fallback_state()
        cli_next = _InterleavingRedis(store, lock)
        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
        _set_live(store, src, t_180, 120)
        _set_live(store, peer, t_180, 220)
        p2: list[str] = []
        run_dnpl_alert_check(
            cli_next,
            now=t_181,
            ping_ok=lambda _x: (p2.append("ok") or True),
            ping_fail=lambda _x: (p2.append("fail") or True),
        )
        assert "fail" not in p2, (key, p2)

        _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
        _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
        _set_live(store, src, t_240, 130)
        _set_live(store, peer, t_240, 230)
        p3: list[str] = []
        run_dnpl_alert_check(
            cli_next,
            now=t_241,
            ping_ok=lambda _x: (p3.append("ok") or True),
            ping_fail=lambda _x: (p3.append("fail") or True),
        )
        assert "fail" not in p3, (key, p3)

    # 3. Case 2 (32/32 acked + 16/16 refused preview_errors with B in flight): short stop markers at +119.98.
    case2_configs = [
        (init_kind, src, reason, exp_cat, b_offset_ms, restart)
        for init_kind in ("preview_errors", "unavailable_evidence", "refused_preview_errors")
        for src in ("kalshi", "polymarket")
        for reason, exp_cat in (
            ("authority_stopped", "explicit_stop"),
            ("identity_changed", "failed_reconnect"),
        )
        for b_offset_ms in (1, 250)
        for restart in (False, True)
    ]
    for init_kind, src, reason, expected_cat, b_offset_ms, restart in case2_configs:
        peer = "polymarket" if src == "kalshi" else "kalshi"
        key = ("short_stop", init_kind, src, reason, b_offset_ms, restart)
        reset_dnpl_alert_monitor_fallback_state()
        store = {}
        lock = threading.Lock()
        cli_a = _InterleavingRedis(store, lock)
        cli_b = _InterleavingRedis(store, lock)
        _warm_and_init(cli_a, store, src, peer, init_kind)

        _set_live(store, src, t_119_94, 110)
        _set_live(store, peer, t_119_94, 210)
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
            "source": src,
            "bound": False,
            "authority_state": "stopped",
            "reported_at": t_119_98.isoformat(),
            "reason": reason,
            "dyno": "worker-ws.1",
        })
        _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))

        if init_kind == "refused_preview_errors":
            ra, rb, pa, _pb = _run_interleaved_ab(cli_a, cli_b, b_offset_ms)
        else:
            def _run_worker_b_short(_cb=cli_b, _off=b_offset_ms) -> None:
                _cb.fail_marker_mget_once = True
                run_dnpl_alert_check(
                    _cb,
                    now=t_121 + timedelta(milliseconds=_off),
                    ping_ok=lambda _e: True,
                    ping_fail=lambda _e: True,
                )

            cli_a.after_state_mget_hook = _run_worker_b_short
            pa = []
            ra = run_dnpl_alert_check(
                cli_a,
                now=t_121,
                ping_ok=lambda _x: (pa.append("ok") or True),
                ping_fail=lambda _x: (pa.append("fail") or True),
            )
        expected_cats = (
            ("explicit_stop", "both_sources_stopped")
            if expected_cat == "explicit_stop"
            else (expected_cat,)
        )
        assert ra["status"] == "alert" and ra["category"] in expected_cats, (key, ra)
        assert ra["superseded"] is False and pa == ["fail"], (key, ra, pa)

        if restart:
            reset_dnpl_alert_monitor_fallback_state()
        cli_next = _InterleavingRedis(store, lock)

        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
        _set_live(store, src, t_180, 120)
        _set_live(store, peer, t_180, 220)
        p2 = []
        run_dnpl_alert_check(
            cli_next,
            now=t_181,
            ping_ok=lambda _x: (p2.append("ok") or True),
            ping_fail=lambda _x: (p2.append("fail") or True),
        )
        assert "fail" not in p2, (key, p2)

        _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
        _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
        _set_live(store, src, t_240, 130)
        _set_live(store, peer, t_240, 230)
        p3 = []
        run_dnpl_alert_check(
            cli_next,
            now=t_241,
            ping_ok=lambda _x: (p3.append("ok") or True),
            ping_fail=lambda _x: (p3.append("fail") or True),
        )
        assert "fail" not in p3, (key, p3)

    # 4. Retry-on-rejection control using real two-thread interleaving.
    for case_kind in ("ack_in_flight", "short_stop"):
        reset_dnpl_alert_monitor_fallback_state()
        store = {}
        lock = threading.Lock()
        cli_a = _InterleavingRedis(store, lock)
        cli_b = _InterleavingRedis(store, lock)
        _warm_and_init(cli_a, store, "kalshi", "polymarket", "refused_preview_errors")
        if case_kind == "ack_in_flight":
            _apply_atomic_write(store, _mk("kalshi", t_60, t_120, pub=0, com=1, fid="S-retry"))
            _apply_atomic_write(store, _mk("polymarket", t_60, t_120, pub=10, com=5))
            _set_live(store, "kalshi", t_120, 110)
            _set_live(store, "polymarket", t_120, 210)
            exp_cat = "committed_only_fallback"
        else:
            _set_live(store, "kalshi", t_119_94, 110)
            _set_live(store, "polymarket", t_119_94, 210)
            store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
                "source": "kalshi",
                "bound": False,
                "authority_state": "stopped",
                "reported_at": t_119_98.isoformat(),
                "reason": "identity_changed",
                "dyno": "worker-ws.1",
            })
            _apply_atomic_write(store, _mk("kalshi", t_60, t_120, pub=10, com=5))
            _apply_atomic_write(store, _mk("polymarket", t_60, t_120, pub=10, com=5))
            exp_cat = "failed_reconnect"

        r_rej, _rb, p_rej, _bp = _run_interleaved_ab(cli_a, cli_b, 10, a_ping_ok_val=False)
        assert r_rej["category"] == exp_cat and r_rej["fail_ping_delivered"] is False and p_rej == ["fail"]
        st_rej = json.loads(store[MONITOR_STATE_REDIS_KEY])
        assert st_rej["outage_category"] == exp_cat and st_rej["fail_acknowledged"] is False

        p_retry: list[str] = []
        r_retry = run_dnpl_alert_check(
            _InterleavingRedis(store, lock),
            now=t_121 + timedelta(seconds=1),
            ping_ok=lambda _x: (p_retry.append("ok") or True),
            ping_fail=lambda _x: (p_retry.append("fail") or True),
        )
        assert r_retry["status"] == "alert" and r_retry["fail_ping_delivered"] is True and p_retry == ["fail"]


def test_checker_7891339997_same_rounded_ms_working_reads_short_stop_during_warning_retry(monkeypatch):
    """Checker 7891339997: short stop between two working reads in the same rounded ms escalates over in-flight B."""
    import threading

    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_119_94 = t0 + timedelta(seconds=119, milliseconds=940)
    t_a = t0 + timedelta(seconds=119, microseconds=980400)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)
    t_182 = t0 + timedelta(seconds=182)
    t_240 = t0 + timedelta(seconds=240)
    t_241 = t0 + timedelta(seconds=241)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _LockedRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str], lock: threading.Lock):
            super().__init__()
            self.data = store_map
            self._lock = lock
            self.after_state_mget_hook = None

        def get(self, key):
            with self._lock:
                return self.data.get(key)

        def set(self, key, val, ex=None, **kwargs):
            with self._lock:
                self.data[key] = val
                return True

        def delete(self, *keys):
            with self._lock:
                removed = 0
                for k in keys:
                    if self.data.pop(k, None) is not None:
                        removed += 1
                return removed

        def mget(self, keys):
            with self._lock:
                vals = [self.data.get(k) for k in keys]
                hook = self.after_state_mget_hook if MONITOR_STATE_REDIS_KEY in keys else None
                if hook is not None:
                    self.after_state_mget_hook = None
            if hook is not None:
                hook()
            return vals

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _warm_refused(cli, store, src, peer, init_kind):
        for w_idx, w_off in enumerate((-120, -60, 0)):
            w_ts = t0 + timedelta(seconds=w_off)
            _set_live(store, src, w_ts, 70 + w_idx * 10)
            _set_live(store, peer, w_ts, 170 + w_idx * 10)
            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _set_live(store, src, t_60, 100)
        _set_live(store, peer, t_60, 200)
        kw = {"err": 1} if init_kind == "preview_errors" else {"ref": 1}
        _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, fid=f"w-{src}", **kw))
        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
        p1: list[str] = []
        r1 = run_dnpl_alert_check(
            cli,
            now=t_61,
            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p1: (_p.append("fail") or False),
        )
        assert r1["status"] == "alert" and r1["category"] == init_kind and p1 == ["fail"]
        assert r1["fail_ping_delivered"] is False

    # Full 48-case matrix: src x init_kind x reason x b_us x restart.
    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        for init_kind in ("preview_errors", "authority_refused"):
            for reason, expected_cat in (
                ("authority_stopped", "explicit_stop"),
                ("identity_changed", "failed_reconnect"),
            ):
                for b_us in (979600, 980000, 980300):
                    for restart in (False, True):
                        key = (src, init_kind, reason, b_us, restart)
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        lock = threading.Lock()
                        cli_b = _LockedRedis(store, lock)
                        cli_a = _LockedRedis(store, lock)
                        _warm_refused(cli_b, store, src, peer, init_kind)

                        _set_live(store, src, t_119_94, 110)
                        _set_live(store, peer, t_119_94, 210)
                        t_b = t0 + timedelta(seconds=119, microseconds=b_us)
                        t_stop = t_b + (t_a - t_b) / 2

                        b_read_done = threading.Event()
                        release_b_read = threading.Event()
                        b_in_fail = threading.Event()
                        release_b_fail = threading.Event()
                        a_read_done = threading.Event()
                        release_a = threading.Event()
                        a_pings: list[str] = []
                        b_pings: list[str] = []
                        a_out: dict = {}
                        b_out: dict = {}

                        def _b_after_read() -> None:
                            b_read_done.set()
                            release_b_read.wait(timeout=5.0)

                        def _b_fail(_e) -> bool:
                            b_pings.append("fail")
                            b_in_fail.set()
                            release_b_fail.wait(timeout=5.0)
                            return True

                        def _a_after_read() -> None:
                            a_read_done.set()
                            release_a.wait(timeout=5.0)

                        cli_b.after_state_mget_hook = _b_after_read
                        cli_a.after_state_mget_hook = _a_after_read

                        t_b_thread = threading.Thread(
                            target=lambda: b_out.update(
                                run_dnpl_alert_check(
                                    cli_b,
                                    now=t_b,
                                    ping_ok=lambda _e: (b_pings.append("ok") or True),
                                    ping_fail=_b_fail,
                                )
                            )
                        )
                        t_b_thread.start()
                        assert b_read_done.wait(timeout=5.0)

                        # Record stop marker halfway from B's time to A's time (+119.9804).
                        with lock:
                            store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                                "source": src,
                                "bound": False,
                                "authority_state": "stopped",
                                "reported_at": t_stop.isoformat(),
                                "reason": reason,
                                "dyno": "worker-ws.1",
                            })

                        t_a_thread = threading.Thread(
                            target=lambda: a_out.update(
                                run_dnpl_alert_check(
                                    cli_a,
                                    now=t_a,
                                    ping_ok=lambda _e: (a_pings.append("ok") or True),
                                    ping_fail=lambda _e: (a_pings.append("fail") or True),
                                )
                            )
                        )
                        t_a_thread.start()
                        assert a_read_done.wait(timeout=5.0)

                        # B enters its warning retry callback first and pauses; A finishes and wins the stop.
                        release_b_read.set()
                        assert b_in_fail.wait(timeout=5.0)
                        release_a.set()
                        t_a_thread.join(timeout=5.0)
                        release_b_fail.set()
                        t_b_thread.join(timeout=5.0)
                        assert not t_a_thread.is_alive() and not t_b_thread.is_alive()

                        expected_cats = (
                            ("explicit_stop", "both_sources_stopped")
                            if expected_cat == "explicit_stop"
                            else (expected_cat,)
                        )
                        assert a_out["status"] == "alert" and a_out["category"] in expected_cats, (key, a_out, b_out)
                        assert a_out["superseded"] is False and a_pings == ["fail"], (key, a_out, a_pings)
                        assert b_out["superseded"] is True, (key, b_out)
                        st = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert st["outage_category"] in expected_cats and st["fail_acknowledged"] is True, (key, st)

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                        cli_next = _LockedRedis(store, lock)
                        _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                        _set_live(store, src, t_180, 120)
                        _set_live(store, peer, t_180, 220)
                        for t_chk in (t_181, t_182):
                            px: list[str] = []
                            run_dnpl_alert_check(
                                cli_next,
                                now=t_chk,
                                ping_ok=lambda _e, _p=px: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=px: (_p.append("fail") or True),
                            )
                            assert "fail" not in px, (key, t_chk, px)
                        _set_live(store, src, t_240, 130)
                        _set_live(store, peer, t_240, 230)
                        p241: list[str] = []
                        run_dnpl_alert_check(
                            cli_next,
                            now=t_241,
                            ping_ok=lambda _e, _p=p241: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p241: (_p.append("fail") or True),
                        )
                        assert "fail" not in p241, (key, p241)

    # Retry-on-rejection control: if A's escalated stop send returns False, next poll retries.
    reset_dnpl_alert_monitor_fallback_state()
    store = {}
    lock = threading.Lock()
    cli_b = _LockedRedis(store, lock)
    cli_a = _LockedRedis(store, lock)
    _warm_refused(cli_b, store, "kalshi", "polymarket", "preview_errors")
    _set_live(store, "kalshi", t_119_94, 110)
    _set_live(store, "polymarket", t_119_94, 210)
    t_b = t0 + timedelta(seconds=119, microseconds=980000)
    b_rd = threading.Event()
    rel_br = threading.Event()
    b_if = threading.Event()
    rel_bf = threading.Event()
    a_rd = threading.Event()
    rel_a = threading.Event()
    a_out = {}
    a_pings = []
    cli_b.after_state_mget_hook = lambda: (b_rd.set(), rel_br.wait(timeout=5.0))
    cli_a.after_state_mget_hook = lambda: (a_rd.set(), rel_a.wait(timeout=5.0))
    tb = threading.Thread(
        target=lambda: run_dnpl_alert_check(
            cli_b,
            now=t_b,
            ping_ok=lambda _e: True,
            ping_fail=lambda _e: (b_if.set(), rel_bf.wait(timeout=5.0), True)[2],
        )
    )
    tb.start()
    assert b_rd.wait(timeout=5.0)
    with lock:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
            "source": "kalshi",
            "bound": False,
            "authority_state": "stopped",
            "reported_at": (t_b + (t_a - t_b) / 2).isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })
    ta = threading.Thread(
        target=lambda: a_out.update(
            run_dnpl_alert_check(
                cli_a,
                now=t_a,
                ping_ok=lambda _e: True,
                ping_fail=lambda _e: (a_pings.append("fail") or False),
            )
        )
    )
    ta.start()
    assert a_rd.wait(timeout=5.0)
    rel_br.set()
    assert b_if.wait(timeout=5.0)
    rel_a.set()
    ta.join(timeout=5.0)
    rel_bf.set()
    tb.join(timeout=5.0)
    assert a_out["category"] == "failed_reconnect" and a_out["fail_ping_delivered"] is False and a_pings == ["fail"]
    st_rej = json.loads(store[MONITOR_STATE_REDIS_KEY])
    assert st_rej["outage_category"] == "failed_reconnect" and st_rej["fail_acknowledged"] is False
    p_retry: list[str] = []
    r_retry = run_dnpl_alert_check(
        _LockedRedis(store, lock),
        now=t_a + timedelta(seconds=1),
        ping_ok=lambda _e: True,
        ping_fail=lambda _e: (p_retry.append("fail") or True),
    )
    assert r_retry["status"] == "alert" and r_retry["fail_ping_delivered"] is True and p_retry == ["fail"]

    # Coordinator 7891743466 / Checker 7891476324: full 48-case matrix where B's warning retry finishes
    # and returns FALSE before A is released. A must still escalate (48/48) with zero duplicate fails.
    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        for init_kind in ("preview_errors", "authority_refused"):
            for reason, expected_cat in (
                ("authority_stopped", "explicit_stop"),
                ("identity_changed", "failed_reconnect"),
            ):
                for b_us in (979600, 980000, 980300):
                    for restart in (False, True):
                        key = ("rej_b_first", src, init_kind, reason, b_us, restart)
                        reset_dnpl_alert_monitor_fallback_state()
                        store = {}
                        lock = threading.Lock()
                        cli_b = _LockedRedis(store, lock)
                        cli_a = _LockedRedis(store, lock)
                        _warm_refused(cli_b, store, src, peer, init_kind)

                        _set_live(store, src, t_119_94, 110)
                        _set_live(store, peer, t_119_94, 210)
                        t_b = t0 + timedelta(seconds=119, microseconds=b_us)
                        t_stop = t_b + (t_a - t_b) / 2

                        b_rd = threading.Event()
                        rel_br = threading.Event()
                        a_rd = threading.Event()
                        rel_a = threading.Event()
                        a_out = {}
                        b_out = {}
                        a_pings = []
                        cli_b.after_state_mget_hook = lambda _rd=b_rd, _rl=rel_br: (_rd.set(), _rl.wait(timeout=5.0))
                        cli_a.after_state_mget_hook = lambda _rd=a_rd, _rl=rel_a: (_rd.set(), _rl.wait(timeout=5.0))

                        tb = threading.Thread(
                            target=lambda _cb=cli_b, _tb=t_b, _bo=b_out: _bo.update(
                                run_dnpl_alert_check(
                                    _cb,
                                    now=_tb,
                                    ping_ok=lambda _e: True,
                                    ping_fail=lambda _e: False,
                                )
                            )
                        )
                        tb.start()
                        assert b_rd.wait(timeout=5.0)
                        with lock:
                            store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                                "source": src,
                                "bound": False,
                                "authority_state": "stopped",
                                "reported_at": t_stop.isoformat(),
                                "reason": reason,
                                "dyno": "worker-ws.1",
                            })
                        ta = threading.Thread(
                            target=lambda _ca=cli_a, _ao=a_out, _ap=a_pings: _ao.update(
                                run_dnpl_alert_check(
                                    _ca,
                                    now=t_a,
                                    ping_ok=lambda _e: True,
                                    ping_fail=lambda _e: (_ap.append("fail") or True),
                                )
                            )
                        )
                        ta.start()
                        assert a_rd.wait(timeout=5.0)

                        # Let B complete its rejected warning retry BEFORE releasing A.
                        rel_br.set()
                        tb.join(timeout=5.0)
                        assert b_out["fail_ping_delivered"] is False
                        rel_a.set()
                        ta.join(timeout=5.0)
                        assert not ta.is_alive() and not tb.is_alive()

                        expected_cats = (
                            ("explicit_stop", "both_sources_stopped")
                            if expected_cat == "explicit_stop"
                            else (expected_cat,)
                        )
                        assert a_out["status"] == "alert" and a_out["category"] in expected_cats, (key, a_out, b_out)
                        assert a_out["superseded"] is False and a_pings == ["fail"], (key, a_out, a_pings)
                        st = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert st["outage_category"] in expected_cats and st["fail_acknowledged"] is True, (key, st)

                        if restart:
                            reset_dnpl_alert_monitor_fallback_state()
                        cli_next = _LockedRedis(store, lock)
                        _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                        _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                        _set_live(store, src, t_180, 120)
                        _set_live(store, peer, t_180, 220)
                        for t_chk in (t_181, t_182):
                            px: list[str] = []
                            run_dnpl_alert_check(
                                cli_next,
                                now=t_chk,
                                ping_ok=lambda _e, _p=px: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=px: (_p.append("fail") or True),
                            )
                            assert "fail" not in px, (key, t_chk, px)
                        _set_live(store, src, t_240, 130)
                        _set_live(store, peer, t_240, 230)
                        p241: list[str] = []
                        run_dnpl_alert_check(
                            cli_next,
                            now=t_241,
                            ping_ok=lambda _e, _p=p241: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=p241: (_p.append("fail") or True),
                        )
                        assert "fail" not in p241, (key, p241)

    # Double-rejection control: B returns False before A, AND A's stop send also returns False ->
    # unacked record names the confirmed stop (not the earlier warning), and next poll retries it.
    reset_dnpl_alert_monitor_fallback_state()
    store = {}
    lock = threading.Lock()
    cli_b = _LockedRedis(store, lock)
    cli_a = _LockedRedis(store, lock)
    _warm_refused(cli_b, store, "kalshi", "polymarket", "preview_errors")
    _set_live(store, "kalshi", t_119_94, 110)
    _set_live(store, "polymarket", t_119_94, 210)
    t_b = t0 + timedelta(seconds=119, microseconds=980000)
    b_rd = threading.Event()
    rel_br = threading.Event()
    a_rd = threading.Event()
    rel_a = threading.Event()
    a_out = {}
    a_pings = []
    cli_b.after_state_mget_hook = lambda: (b_rd.set(), rel_br.wait(timeout=5.0))
    cli_a.after_state_mget_hook = lambda: (a_rd.set(), rel_a.wait(timeout=5.0))
    tb = threading.Thread(
        target=lambda: run_dnpl_alert_check(cli_b, now=t_b, ping_ok=lambda _e: True, ping_fail=lambda _e: False)
    )
    tb.start()
    assert b_rd.wait(timeout=5.0)
    with lock:
        store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
            "source": "kalshi",
            "bound": False,
            "authority_state": "stopped",
            "reported_at": (t_b + (t_a - t_b) / 2).isoformat(),
            "reason": "identity_changed",
            "dyno": "worker-ws.1",
        })
    ta = threading.Thread(
        target=lambda: a_out.update(
            run_dnpl_alert_check(
                cli_a,
                now=t_a,
                ping_ok=lambda _e: True,
                ping_fail=lambda _e: (a_pings.append("fail") or False),
            )
        )
    )
    ta.start()
    assert a_rd.wait(timeout=5.0)
    rel_br.set()
    tb.join(timeout=5.0)
    rel_a.set()
    ta.join(timeout=5.0)
    assert a_out["category"] == "failed_reconnect" and a_out["fail_ping_delivered"] is False and a_pings == ["fail"]
    # Clean recovery records unacked outage as failed_reconnect (not preview_errors).
    _apply_atomic_write(store, _mk("kalshi", t_60, t_120, pub=10, com=5))
    _apply_atomic_write(store, _mk("polymarket", t_60, t_120, pub=10, com=5))
    _apply_atomic_write(store, _mk("kalshi", t_120, t_180, pub=10, com=5))
    _apply_atomic_write(store, _mk("polymarket", t_120, t_180, pub=10, com=5))
    _set_live(store, "kalshi", t_180, 120)
    _set_live(store, "polymarket", t_180, 220)
    r_rec = run_dnpl_alert_check(
        _LockedRedis(store, lock),
        now=t_181,
        ping_ok=lambda _e: True,
        ping_fail=lambda _e: True,
    )
    assert r_rec["unacked_fail_delivery"]["category"] == "failed_reconnect"
    assert json.loads(store[MONITOR_STATE_REDIS_KEY])["last_unacked_outage"]["category"] == "failed_reconnect"


def test_checker_7891940648_cached_warning_client_never_overrides_shared_confirmed_stop(monkeypatch):
    """Checker 7891940648: B's cached local warning never beats shared Redis's confirmed stop."""
    import threading

    from app.utils.dnpl_alert_monitor import _select_newer_monitor_state
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_119_94 = t0 + timedelta(seconds=119, milliseconds=940)
    t_a = t0 + timedelta(seconds=119, microseconds=980300)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)

    # 1. Direct unit check on _select_newer_monitor_state.
    shared_stop = {
        "active_outage": True,
        "outage_category": "explicit_stop",
        "outage_opened_at": t_61.isoformat(),
        "state_updated_at": t_a.isoformat(),
        "fail_acknowledged": True,
    }
    cached_warning = {
        "active_outage": True,
        "outage_category": "preview_errors",
        "outage_opened_at": t_61.isoformat(),
        "state_updated_at": (t_a + timedelta(microseconds=100)).isoformat(),
        "fail_acknowledged": False,
    }
    assert _select_newer_monitor_state(shared_stop, cached_warning) is shared_stop
    # An ancient fallback stop does NOT beat a brand-new warning opened strictly after fallback's update.
    ancient_stop = {
        "active_outage": True,
        "outage_category": "explicit_stop",
        "outage_opened_at": t0.isoformat(),
        "state_updated_at": t_60.isoformat(),
        "fail_acknowledged": True,
    }
    fresh_warning = {
        "active_outage": True,
        "outage_category": "preview_errors",
        "outage_opened_at": t_120.isoformat(),
        "state_updated_at": t_120.isoformat(),
        "fail_acknowledged": False,
    }
    assert _select_newer_monitor_state(fresh_warning, ancient_stop) is fresh_warning

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _LockedRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str], lock: threading.Lock):
            super().__init__()
            self.data = store_map
            self._lock = lock
            self.after_state_mget_hook = None

        def get(self, key):
            with self._lock:
                return self.data.get(key)

        def set(self, key, val, ex=None, **kwargs):
            with self._lock:
                self.data[key] = val
                return True

        def delete(self, *keys):
            with self._lock:
                removed = 0
                for k in keys:
                    if self.data.pop(k, None) is not None:
                        removed += 1
                return removed

        def mget(self, keys):
            with self._lock:
                vals = [self.data.get(k) for k in keys]
                hook = self.after_state_mget_hook if MONITOR_STATE_REDIS_KEY in keys else None
                if hook is not None:
                    self.after_state_mget_hook = None
            if hook is not None:
                hook()
            return vals

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _warm_refused(cli, store, src, peer, init_kind):
        for w_idx, w_off in enumerate((-120, -60, 0)):
            w_ts = t0 + timedelta(seconds=w_off)
            _set_live(store, src, w_ts, 70 + w_idx * 10)
            _set_live(store, peer, w_ts, 170 + w_idx * 10)
            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
            run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _set_live(store, src, t_60, 100)
        _set_live(store, peer, t_60, 200)
        kw = {"err": 1} if init_kind == "preview_errors" else {"ref": 1}
        _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, fid=f"w-{src}", **kw))
        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
        p1: list[str] = []
        r1 = run_dnpl_alert_check(
            cli,
            now=t_61,
            ping_ok=lambda _e, _p=p1: (_p.append("ok") or True),
            ping_fail=lambda _e, _p=p1: (_p.append("fail") or False),
        )
        assert r1["status"] == "alert" and r1["category"] == init_kind and p1 == ["fail"]

    # 2. Both 32-case matrices: A_succeeds (no duplicate fail on B's cached client)
    #    and A_rejected (correct stop attribution on B's cached client at +181).
    for mode in ("a_succeeds", "a_rejected"):
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for init_kind in ("preview_errors", "authority_refused"):
                for reason, expected_cat in (
                    ("authority_stopped", "explicit_stop"),
                    ("identity_changed", "failed_reconnect"),
                ):
                    for delta_us in (0, 1, 50, 100):
                        key = (mode, src, init_kind, reason, delta_us)
                        reset_dnpl_alert_monitor_fallback_state()
                        store: dict[str, str] = {}
                        lock = threading.Lock()
                        cli_b = _LockedRedis(store, lock)
                        cli_a = _LockedRedis(store, lock)
                        _warm_refused(cli_b, store, src, peer, init_kind)

                        _set_live(store, src, t_119_94, 110)
                        _set_live(store, peer, t_119_94, 210)
                        t_b = t_a + timedelta(microseconds=delta_us)

                        b_rd = threading.Event()
                        rel_br = threading.Event()
                        a_rd = threading.Event()
                        rel_a = threading.Event()
                        a_out: dict = {}
                        b_out: dict = {}
                        a_pings: list[str] = []
                        cli_b.after_state_mget_hook = lambda _rd=b_rd, _rl=rel_br: (_rd.set(), _rl.wait(timeout=5.0))
                        cli_a.after_state_mget_hook = lambda _rd=a_rd, _rl=rel_a: (_rd.set(), _rl.wait(timeout=5.0))

                        tb = threading.Thread(
                            target=lambda _cb=cli_b, _tb=t_b, _bo=b_out: _bo.update(
                                run_dnpl_alert_check(
                                    _cb,
                                    now=_tb,
                                    ping_ok=lambda _e: True,
                                    ping_fail=lambda _e: False,
                                )
                            )
                        )
                        tb.start()
                        assert b_rd.wait(timeout=5.0)
                        with lock:
                            store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                                "source": src,
                                "bound": False,
                                "authority_state": "stopped",
                                "reported_at": t_a.isoformat(),
                                "reason": reason,
                                "dyno": "worker-ws.1",
                            })
                        a_ok = mode == "a_succeeds"
                        ta = threading.Thread(
                            target=lambda _ca=cli_a, _ao=a_out, _ap=a_pings, _aok=a_ok: _ao.update(
                                run_dnpl_alert_check(
                                    _ca,
                                    now=t_a,
                                    ping_ok=lambda _e: True,
                                    ping_fail=lambda _e: (_ap.append("fail") or _aok),
                                )
                            )
                        )
                        ta.start()
                        assert a_rd.wait(timeout=5.0)

                        # Finish B's warning rejection first, then release A.
                        rel_br.set()
                        tb.join(timeout=5.0)
                        assert b_out["fail_ping_delivered"] is False
                        rel_a.set()
                        ta.join(timeout=5.0)
                        assert not ta.is_alive() and not tb.is_alive()

                        expected_cats = (
                            ("explicit_stop", "both_sources_stopped")
                            if expected_cat == "explicit_stop"
                            else (expected_cat,)
                        )
                        assert a_out["category"] in expected_cats and a_pings == ["fail"], (key, a_out, a_pings)

                        if mode == "a_succeeds":
                            # Keep stop marker, supply advancing live counters + clean receipts ending +120.
                            _set_live(store, src, t_b + timedelta(seconds=59), 120)
                            _set_live(store, peer, t_b + timedelta(seconds=59), 220)
                            _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                            p_next: list[str] = []
                            r_next = run_dnpl_alert_check(
                                cli_b,
                                now=t_b + timedelta(seconds=60),
                                ping_ok=lambda _e, _p=p_next: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p_next: (_p.append("fail") or True),
                            )
                            assert r_next["status"] == "alert", (key, r_next)
                            assert p_next == [], (key, r_next, p_next)
                        else:
                            # Remove stop marker, supply clean full minute ending +180, poll +181 on B's client.
                            store.pop(f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}", None)
                            _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                            _set_live(store, src, t_180, 120)
                            _set_live(store, peer, t_180, 220)
                            r_rec = run_dnpl_alert_check(
                                cli_b,
                                now=t_181,
                                ping_ok=lambda _e: True,
                                ping_fail=lambda _e: True,
                            )
                            assert r_rec["unacked_fail_delivery"]["category"] in expected_cats, (key, r_rec)
                            st_rec = json.loads(store[MONITOR_STATE_REDIS_KEY])
                            assert st_rec["last_unacked_outage"]["category"] in expected_cats, (key, st_rec)


def test_checker_7892122693_post_recovery_delayed_warning_and_cross_ms_stale_downgrade(monkeypatch):
    """Checker 7892122693: post-recovery backdated warning & cross-ms stale warning downgrade."""
    import threading

    from app.utils.dnpl_alert_monitor import _MONITOR_STATE_ATOMIC_SET_LUA
    from app.utils.preview_receipt import (
        PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
        merge_preview_receipt_failure,
        should_replace_preview_receipt,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Lua parity assertion for the stale-token downgrade guard across rounded ms.
    assert "and is_confirmed_stop_category(cur.outage_category)" in _MONITOR_STATE_ATOMIC_SET_LUA
    assert "and is_non_stop_warning_category(nxt_d.outage_category) then" in _MONITOR_STATE_ATOMIC_SET_LUA

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_119_80 = t0 + timedelta(seconds=119, milliseconds=800)
    t_119_94 = t0 + timedelta(seconds=119, milliseconds=940)
    t_119_98 = t0 + timedelta(seconds=119, milliseconds=980)
    t_a = t0 + timedelta(seconds=119, microseconds=980300)
    t_120 = t0 + timedelta(seconds=120)
    t_180 = t0 + timedelta(seconds=180)
    t_181 = t0 + timedelta(seconds=181)
    t_182 = t0 + timedelta(seconds=182)
    t_183 = t0 + timedelta(seconds=183)
    t_240 = t0 + timedelta(seconds=240)
    t_241 = t0 + timedelta(seconds=241)

    def _mk(src, ws, we, *, pub, com, err=0, ref=0, fid=""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": pub,
            "committed": com,
            "preview_errors": err,
            "authority_refused": ref,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }
        if fid:
            d["failure_id"] = fid
        return d

    class _LockedRedis(_FakeRedis):
        def __init__(self, store_map: dict[str, str], lock: threading.Lock):
            super().__init__()
            self.data = store_map
            self._lock = lock
            self.before_first_mget_hook = None
            self.after_state_mget_hook = None

        def get(self, key):
            with self._lock:
                return self.data.get(key)

        def set(self, key, val, ex=None, **kwargs):
            with self._lock:
                self.data[key] = val
                return True

        def delete(self, *keys):
            with self._lock:
                removed = 0
                for k in keys:
                    if self.data.pop(k, None) is not None:
                        removed += 1
                return removed

        def mget(self, keys):
            pre_hook = None
            with self._lock:
                if self.before_first_mget_hook is not None:
                    pre_hook = self.before_first_mget_hook
                    self.before_first_mget_hook = None
            if pre_hook is not None:
                pre_hook()
            with self._lock:
                vals = [self.data.get(k) for k in keys]
                hook = self.after_state_mget_hook if MONITOR_STATE_REDIS_KEY in keys else None
                if hook is not None:
                    self.after_state_mget_hook = None
            if hook is not None:
                hook()
            return vals

    def _apply_atomic_write(store_map: dict[str, str], snap: dict) -> None:
        s = snap["source"]
        main_key = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
        fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{s}"
        merged_f = merge_preview_receipt_failure(store_map.get(fail_key), snap)
        if merged_f is not None:
            store_map[fail_key] = json.dumps(merged_f)
        if store_map.get(main_key) is None or should_replace_preview_receipt(
            json.loads(store_map[main_key]), snap
        ):
            store_map[main_key] = json.dumps(snap)

    def _set_live(store_map: dict[str, str], s: str, ts: datetime, cnt: int) -> None:
        store_map[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": cnt,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    # 2. Bug 1: Post-recovery delayed warning with backdated outage_opened_at (+60.001)
    #    must never be overridden by A's stale cached pre-recovery stop (+119.980).
    for src in ("kalshi", "polymarket"):
        peer = "polymarket" if src == "kalshi" else "kalshi"
        for warn_kind in ("preview_errors", "authority_refused"):
            for c_ok in (False, True):
                for reuse_at in (t_183, t_241):
                    key = ("bug1", src, warn_kind, c_ok, reuse_at)
                    reset_dnpl_alert_monitor_fallback_state()
                    store: dict[str, str] = {}
                    lock = threading.Lock()
                    cli_a = _LockedRedis(store, lock)
                    cli_b = _LockedRedis(store, lock)
                    cli_c = _LockedRedis(store, lock)

                    # Warm clean through +60.
                    for w_idx, w_off in enumerate((-60, 0, 60)):
                        w_ts = t0 + timedelta(seconds=w_off)
                        _set_live(store, src, w_ts, 70 + w_idx * 10)
                        _set_live(store, peer, w_ts, 170 + w_idx * 10)
                        _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                        run_dnpl_alert_check(cli_a, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                    # A acknowledges a stop at +119.980 reported at +119.800.
                    store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                        "source": src,
                        "bound": False,
                        "authority_state": "stopped",
                        "reported_at": t_119_80.isoformat(),
                        "reason": "authority_stopped",
                        "dyno": "worker-ws.1",
                    })
                    r_a = run_dnpl_alert_check(
                        cli_a, now=t_119_98, ping_ok=lambda _e: True, ping_fail=lambda _e: True
                    )
                    assert r_a["status"] == "alert" and r_a["fail_ping_delivered"] is True, (key, r_a)

                    # Advance both feeds through +120 and +180; B recovers at +181.
                    _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                    _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                    _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                    _set_live(store, src, t_180, 120)
                    _set_live(store, peer, t_180, 220)
                    r_b = run_dnpl_alert_check(cli_b, now=t_181, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                    assert r_b["status"] == "ok", (key, r_b)

                    # Merge an unseen delayed warning ending +60 on peer; C attempts it at +182.
                    kw = {"err": 1} if warn_kind == "preview_errors" else {"ref": 1}
                    _apply_atomic_write(
                        store,
                        _mk(peer, t0, t_60, pub=10, com=5, fid=f"delayed-{src}-{warn_kind}", **kw),
                    )
                    r_c = run_dnpl_alert_check(cli_c, now=t_182, ping_ok=lambda _e: True, ping_fail=lambda _e: c_ok)
                    assert r_c["status"] == "alert" and r_c["category"] == warn_kind, (key, r_c)

                    # Advance both through +240 before reusing A at +241; or reuse A directly at +183.
                    if reuse_at == t_241:
                        _apply_atomic_write(store, _mk(src, t_180, t_240, pub=10, com=5))
                        _apply_atomic_write(store, _mk(peer, t_180, t_240, pub=10, com=5))
                        _set_live(store, src, t_240, 130)
                        _set_live(store, peer, t_240, 230)
                        pa: list[str] = []
                        r_reuse = run_dnpl_alert_check(
                            cli_a,
                            now=t_241,
                            ping_ok=lambda _e, _p=pa: (_p.append("ok") or True),
                            ping_fail=lambda _e, _p=pa: (_p.append("fail") or True),
                        )
                        assert r_reuse["status"] == "ok" and pa == ["ok"], (key, r_reuse, pa)
                        if not c_ok:
                            assert r_reuse["unacked_fail_delivery"]["category"] == warn_kind, (key, r_reuse)
                    else:
                        r_reuse = run_dnpl_alert_check(
                            cli_a, now=t_183, ping_ok=lambda _e: True, ping_fail=lambda _e: True
                        )
                        assert r_reuse["status"] == "ok", (key, r_reuse)
                        if not c_ok:
                            assert r_reuse["unacked_fail_delivery"]["category"] == warn_kind, (key, r_reuse)
                            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["last_unacked_outage"]["category"] == warn_kind, key

    # 3. Bug 2: Cross-ms stale warning downgrade (+250 / +1000 / +7500 us after A's stop read).
    for mode in ("a_ok_b_rej", "a_rej_b_ok", "a_rej_b_rej"):
        a_ok = mode == "a_ok_b_rej"
        b_ok = mode == "a_rej_b_ok"
        for src in ("kalshi", "polymarket"):
            peer = "polymarket" if src == "kalshi" else "kalshi"
            for warn_kind in ("preview_errors", "authority_refused"):
                for reason, expected_cat in (
                    ("authority_stopped", "explicit_stop"),
                    ("identity_changed", "failed_reconnect"),
                ):
                    for delta_us in (250, 1000, 7500):
                        key = (mode, src, warn_kind, reason, delta_us)
                        reset_dnpl_alert_monitor_fallback_state()
                        store = {}
                        lock = threading.Lock()
                        cli_a = _LockedRedis(store, lock)
                        cli_b = _LockedRedis(store, lock)
                        for w_idx, w_off in enumerate((-120, -60, 0)):
                            w_ts = t0 + timedelta(seconds=w_off)
                            _set_live(store, src, w_ts, 70 + w_idx * 10)
                            _set_live(store, peer, w_ts, 170 + w_idx * 10)
                            _apply_atomic_write(store, _mk(src, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, w_ts - timedelta(seconds=60), w_ts, pub=10, com=5))
                            run_dnpl_alert_check(cli_a, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
                        _set_live(store, src, t_60, 100)
                        _set_live(store, peer, t_60, 200)
                        kw = {"err": 1} if warn_kind == "preview_errors" else {"ref": 1}
                        _apply_atomic_write(store, _mk(src, t0, t_60, pub=10, com=5, fid=f"w-{src}", **kw))
                        _apply_atomic_write(store, _mk(peer, t0, t_60, pub=10, com=5))
                        r_w = run_dnpl_alert_check(cli_a, now=t_61, ping_ok=lambda _e: True, ping_fail=lambda _e: False)
                        assert r_w["status"] == "alert" and r_w["category"] == warn_kind

                        _set_live(store, src, t_119_94, 110)
                        _set_live(store, peer, t_119_94, 210)
                        t_b = t_a + timedelta(microseconds=delta_us)

                        a_pre = threading.Event()
                        rel_a_pre = threading.Event()
                        b_after = threading.Event()
                        rel_b = threading.Event()
                        a_out: dict = {}
                        b_out: dict = {}
                        cli_a.before_first_mget_hook = lambda _e=a_pre, _r=rel_a_pre: (_e.set(), _r.wait(timeout=5.0))
                        cli_b.after_state_mget_hook = lambda _e=b_after, _r=rel_b: (_e.set(), _r.wait(timeout=5.0))

                        ta = threading.Thread(
                            target=lambda _ca=cli_a, _ao=a_out, _aok=a_ok: _ao.update(
                                run_dnpl_alert_check(
                                    _ca, now=t_a, ping_ok=lambda _e: True, ping_fail=lambda _e: _aok
                                )
                            )
                        )
                        ta.start()
                        assert a_pre.wait(timeout=5.0)

                        # B starts later, reads the warning, and pauses after state read.
                        tb = threading.Thread(
                            target=lambda _cb=cli_b, _tb=t_b, _bo=b_out, _bok=b_ok: _bo.update(
                                run_dnpl_alert_check(
                                    _cb, now=_tb, ping_ok=lambda _e: True, ping_fail=lambda _e: _bok
                                )
                            )
                        )
                        tb.start()
                        assert b_after.wait(timeout=5.0)

                        # Insert stop reported at A's time; let A read and finish; then release B.
                        with lock:
                            store[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}"] = json.dumps({
                                "source": src,
                                "bound": False,
                                "authority_state": "stopped",
                                "reported_at": t_a.isoformat(),
                                "reason": reason,
                                "dyno": "worker-ws.1",
                            })
                        rel_a_pre.set()
                        ta.join(timeout=5.0)
                        rel_b.set()
                        tb.join(timeout=5.0)
                        assert not ta.is_alive() and not tb.is_alive()

                        expected_cats = (
                            ("explicit_stop", "both_sources_stopped")
                            if expected_cat == "explicit_stop"
                            else (expected_cat,)
                        )
                        assert a_out["category"] in expected_cats, (key, a_out)
                        assert b_out["superseded"] is True, (key, b_out)
                        st_after = json.loads(store[MONITOR_STATE_REDIS_KEY])
                        assert st_after["outage_category"] in expected_cats, (key, st_after)

                        if a_ok:
                            # Fresh poll at B+60 with clean window ending +120 must NOT repeat /fail.
                            _set_live(store, src, t_b + timedelta(seconds=59), 120)
                            _set_live(store, peer, t_b + timedelta(seconds=59), 220)
                            _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                            p_next: list[str] = []
                            r_next = run_dnpl_alert_check(
                                _LockedRedis(store, lock),
                                now=t_b + timedelta(seconds=60),
                                ping_ok=lambda _e, _p=p_next: (_p.append("ok") or True),
                                ping_fail=lambda _e, _p=p_next: (_p.append("fail") or True),
                            )
                            assert r_next["status"] == "alert" and p_next == [], (key, r_next, p_next)
                        else:
                            store.pop(f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{src}", None)
                            _apply_atomic_write(store, _mk(src, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_60, t_120, pub=10, com=5))
                            _apply_atomic_write(store, _mk(src, t_120, t_180, pub=10, com=5))
                            _apply_atomic_write(store, _mk(peer, t_120, t_180, pub=10, com=5))
                            _set_live(store, src, t_180, 120)
                            _set_live(store, peer, t_180, 220)
                            r_rec = run_dnpl_alert_check(
                                _LockedRedis(store, lock),
                                now=t_181,
                                ping_ok=lambda _e: True,
                                ping_fail=lambda _e: True,
                            )
                            assert r_rec["unacked_fail_delivery"]["category"] in expected_cats, (key, r_rec)
                            assert json.loads(store[MONITOR_STATE_REDIS_KEY])["last_unacked_outage"]["category"] in expected_cats, key


def test_coordinator_7892863014_heartbeat_fail_suffix_before_query_and_fragment(monkeypatch, caplog):
    """Coordinator 7892863014: /fail suffix goes on path before ?query/#fragment on both channels."""
    import logging
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlsplit

    from app.utils.heartbeat import ping_heartbeat

    hits: list[tuple[str, str]] = []
    fail_status = {"code": 503}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            sp = urlsplit(self.path)
            hits.append((sp.path, sp.query))
            if sp.path.endswith("/fail"):
                self.send_response(fail_status["code"])
            else:
                self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _mk(src, ws, we):
        return {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": 10,
            "committed": 5,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _FailingWriteRedis(_FakeRedis):
        def __init__(self, initial: dict[str, str]):
            super().__init__()
            self.data = dict(initial)

        def eval(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

        def set(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    url_cases = (
        (f"http://127.0.0.1:{port}/poll", "/poll", ""),
        (f"http://127.0.0.1:{port}/poll/", "/poll", ""),
        (f"http://127.0.0.1:{port}/poll?k=1&m=2", "/poll", "k=1&m=2"),
        (f"http://127.0.0.1:{port}/poll#frag", "/poll", ""),
        (f"http://127.0.0.1:{port}/poll?k=1#frag", "/poll", "k=1"),
        (f"http://127.0.0.1:{port}/poll/?k=1#frag", "/poll", "k=1"),
    )

    try:
        caplog.set_level(logging.WARNING)
        for channel in ("primary", "error"):
            for url, expected_base_path, expected_query in url_cases:
                # Normal check-in stays unchanged (never adds /fail).
                hits.clear()
                monkeypatch.setenv(HEARTBEAT_ENV_VAR, url)
                monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, url)
                assert ping_heartbeat(HEARTBEAT_ENV_VAR) is True
                assert hits[0][0].rstrip("/") == expected_base_path
                assert hits[0][1] == expected_query

                reset_dnpl_alert_monitor_fallback_state()
                cli = _FakeRedis()
                for w_idx, w_off in enumerate((-120, -60, 0)):
                    w_ts = t0 + timedelta(seconds=w_off)
                    for s_idx, s in enumerate(("kalshi", "polymarket")):
                        cli.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                            "bound": True,
                            "authority_state": "ready",
                            "incarnation": 4,
                            "frames_published_total": 70 + w_idx * 10 + s_idx * 100,
                            "last_frame_published_at": w_ts.isoformat(),
                            "dyno": "worker-ws.1",
                        })
                        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                            _mk(s, w_ts - timedelta(seconds=60), w_ts)
                        )
                    run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                # Failed reconnect marker on kalshi.
                cli.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
                    "source": "kalshi",
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": (t_60 - timedelta(milliseconds=100)).isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
                for s in ("kalshi", "polymarket"):
                    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t0, t_60))

                # 1. /fail returns 503 while ordinary /poll returns 200 -> must NOT falsely ack, must retry at +60.
                fail_status["code"] = 503
                hits.clear()
                caplog.clear()
                target_cli = cli if channel == "primary" else _FailingWriteRedis(cli.data)
                r1 = run_dnpl_alert_check(target_cli, now=t_61)
                assert r1["status"] == "alert" and r1["category"] == "failed_reconnect"
                assert r1["alert_channel"] == (
                    HEARTBEAT_ENV_VAR if channel == "primary" else UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR
                )
                assert r1["fail_ping_delivered"] is False and r1["confirmed_delivery"] is False
                assert hits == [(f"{expected_base_path}/fail", expected_query)], (channel, url, hits)
                for rec in caplog.records:
                    msg = rec.getMessage()
                    assert f"127.0.0.1:{port}" not in msg and "k=1" not in msg and "#frag" not in msg

                # Retry at +60 hits /poll/fail again; returning 200 confirms delivery.
                fail_status["code"] = 200
                hits.clear()
                for s in ("kalshi", "polymarket"):
                    target_cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t_60, t_120))
                r2 = run_dnpl_alert_check(target_cli, now=t_121)
                assert r2["fail_ping_delivered"] is True and r2["confirmed_delivery"] is True
                assert hits == [(f"{expected_base_path}/fail", expected_query)], (channel, url, hits)

                # Primary channel deduplicates after 200 confirmation.
                if channel == "primary":
                    hits.clear()
                    r3 = run_dnpl_alert_check(target_cli, now=t_121 + timedelta(seconds=1))
                    assert r3["deduplicated"] is True and hits == [], (url, r3, hits)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_checker_7892984999_heartbeat_fail_redirect_never_acknowledges_failure(monkeypatch, caplog):
    """Checker 7892984999: 301/302/303/307/308 redirects from /fail to ordinary /poll never ack."""
    import logging
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlsplit

    hits: list[tuple[str, str]] = []
    mode = {"code": 302}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            sp = urlsplit(self.path)
            hits.append((sp.path, sp.query))
            if sp.path.endswith("/fail"):
                if mode["code"] in (301, 302, 303, 307, 308):
                    self.send_response(mode["code"])
                    self.send_header("Location", "/poll")
                    self.end_headers()
                    return
                self.send_response(204)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _mk(src, ws, we):
        return {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": 10,
            "committed": 5,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    class _FailingWriteRedis(_FakeRedis):
        def __init__(self, initial: dict[str, str]):
            super().__init__()
            self.data = dict(initial)

        def eval(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

        def set(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    urls = (
        (f"http://127.0.0.1:{port}/poll", ""),
        (f"http://127.0.0.1:{port}/poll?k=1#frag", "k=1"),
    )

    from app.utils.heartbeat import ping_heartbeat

    orig_urlopen = hb_mod.urllib.request.urlopen

    try:
        caplog.set_level(logging.WARNING)
        for wrapped_urlopen in (False, True):
            if wrapped_urlopen:
                monkeypatch.setattr(
                    hb_mod.urllib.request,
                    "urlopen",
                    lambda *args, _orig=orig_urlopen, **kwargs: _orig(*args, **kwargs),
                )
            else:
                monkeypatch.setattr(hb_mod.urllib.request, "urlopen", orig_urlopen)

            # Ordinary check-in still reaches /poll 200 unchanged under both direct and wrapped urlopen.
            monkeypatch.setenv(HEARTBEAT_ENV_VAR, urls[0][0])
            hits.clear()
            assert ping_heartbeat(HEARTBEAT_ENV_VAR) is True
            assert hits == [("/poll", "")], (wrapped_urlopen, hits)

            for channel in ("primary", "error"):
                for redirect_code in (301, 302, 303, 307, 308):
                    for url, expected_query in urls:
                        monkeypatch.setenv(HEARTBEAT_ENV_VAR, url)
                        monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, url)
                        reset_dnpl_alert_monitor_fallback_state()
                        cli = _FakeRedis()
                        for w_idx, w_off in enumerate((-120, -60, 0)):
                            w_ts = t0 + timedelta(seconds=w_off)
                            for s_idx, s in enumerate(("kalshi", "polymarket")):
                                cli.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                                    "bound": True,
                                    "authority_state": "ready",
                                    "incarnation": 4,
                                    "frames_published_total": 70 + w_idx * 10 + s_idx * 100,
                                    "last_frame_published_at": w_ts.isoformat(),
                                    "dyno": "worker-ws.1",
                                })
                                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                    _mk(s, w_ts - timedelta(seconds=60), w_ts)
                                )
                            run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                        cli.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
                            "source": "kalshi",
                            "bound": False,
                            "authority_state": "stopped",
                            "reported_at": (t_60 - timedelta(milliseconds=100)).isoformat(),
                            "reason": "identity_changed",
                            "dyno": "worker-ws.1",
                        })
                        for s in ("kalshi", "polymarket"):
                            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t0, t_60))

                        # 1. Redirect from /poll/fail -> /poll must NOT be followed and must NOT ack.
                        mode["code"] = redirect_code
                        hits.clear()
                        caplog.clear()
                        target_cli = cli if channel == "primary" else _FailingWriteRedis(cli.data)
                        r1 = run_dnpl_alert_check(target_cli, now=t_61)
                        assert r1["status"] == "alert" and r1["category"] == "failed_reconnect"
                        assert r1["fail_ping_delivered"] is False and r1["confirmed_delivery"] is False
                        assert hits == [("/poll/fail", expected_query)], (
                            wrapped_urlopen,
                            channel,
                            redirect_code,
                            url,
                            hits,
                        )
                        for rec in caplog.records:
                            msg = rec.getMessage()
                            assert f"127.0.0.1:{port}" not in msg and "k=1" not in msg and "#frag" not in msg

                        # 2. Next poll at +60s retries /poll/fail; direct 204 confirms delivery.
                        mode["code"] = 204
                        hits.clear()
                        for s in ("kalshi", "polymarket"):
                            target_cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t_60, t_120))
                        r2 = run_dnpl_alert_check(target_cli, now=t_121)
                        assert r2["fail_ping_delivered"] is True and r2["confirmed_delivery"] is True
                        assert hits == [("/poll/fail", expected_query)], (
                            wrapped_urlopen,
                            channel,
                            redirect_code,
                            url,
                            hits,
                        )

                        if channel == "primary":
                            hits.clear()
                            r3 = run_dnpl_alert_check(target_cli, now=t_121 + timedelta(seconds=1))
                            assert r3["deduplicated"] is True and hits == [], (wrapped_urlopen, redirect_code, url, r3, hits)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_checker_7893475206_malformed_ipv6_url_never_raises_or_logs_address(monkeypatch, caplog):
    """Checker 7893475206: malformed IPv6 / port URLs stay unconfirmed without raising or logging."""
    import logging
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlsplit

    from app.utils.heartbeat import ping_heartbeat, ping_heartbeat_fail

    bad_urls = (
        "http://[::1:8080/poll?tok=secret-ipv6#frag",
        "https://[::1/poll?tok=secret-unclosed",
        "http://127.0.0.1:99999/poll?tok=secret-port",
    )
    caplog.set_level(logging.WARNING)
    for bad in bad_urls:
        monkeypatch.setenv("HEARTBEAT_BAD_URL_UNIT", bad)
        caplog.clear()
        assert ping_heartbeat("HEARTBEAT_BAD_URL_UNIT") is False
        assert ping_heartbeat_fail("HEARTBEAT_BAD_URL_UNIT") is False
        for rec in caplog.records:
            msg = rec.getMessage()
            assert "secret-ipv6" not in msg and "secret-unclosed" not in msg and "secret-port" not in msg
            assert "[::1" not in msg and "99999" not in msg

    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(urlsplit(self.path).path)
            self.send_response(204 if urlsplit(self.path).path.endswith("/fail") else 200)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    class _FailingWriteRedis(_FakeRedis):
        def __init__(self, initial: dict[str, str]):
            super().__init__()
            self.data = dict(initial)

        def eval(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

        def set(self, *args, **kwargs):
            raise OSError("simulated write failure for error channel")

    def _mk(src, ws, we):
        return {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": 10,
            "committed": 5,
            "preview_errors": 0,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }

    t0 = T0.replace(microsecond=0)
    t_60 = t0 + timedelta(seconds=60)
    t_61 = t0 + timedelta(seconds=61)
    t_120 = t0 + timedelta(seconds=120)
    t_121 = t0 + timedelta(seconds=121)
    good_url = f"http://127.0.0.1:{port}/poll"

    try:
        for channel in ("primary", "error"):
            for bad in bad_urls:
                monkeypatch.setenv(HEARTBEAT_ENV_VAR, bad)
                monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, bad)
                reset_dnpl_alert_monitor_fallback_state()
                cli = _FakeRedis()
                for w_idx, w_off in enumerate((-120, -60, 0)):
                    w_ts = t0 + timedelta(seconds=w_off)
                    for s_idx, s in enumerate(("kalshi", "polymarket")):
                        cli.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"] = json.dumps({
                            "bound": True,
                            "authority_state": "ready",
                            "incarnation": 4,
                            "frames_published_total": 70 + w_idx * 10 + s_idx * 100,
                            "last_frame_published_at": w_ts.isoformat(),
                            "dyno": "worker-ws.1",
                        })
                        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                            _mk(s, w_ts - timedelta(seconds=60), w_ts)
                        )
                    run_dnpl_alert_check(cli, now=w_ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)

                cli.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
                    "source": "kalshi",
                    "bound": False,
                    "authority_state": "stopped",
                    "reported_at": (t_60 - timedelta(milliseconds=100)).isoformat(),
                    "reason": "identity_changed",
                    "dyno": "worker-ws.1",
                })
                for s in ("kalshi", "polymarket"):
                    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t0, t_60))

                hits.clear()
                caplog.clear()
                target_cli = cli if channel == "primary" else _FailingWriteRedis(cli.data)
                r1 = run_dnpl_alert_check(target_cli, now=t_61)
                assert r1["status"] == "alert" and r1["category"] == "failed_reconnect"
                assert r1["fail_ping_delivered"] is False and r1["confirmed_delivery"] is False
                assert hits == [], (channel, bad, hits)
                for rec in caplog.records:
                    msg = rec.getMessage()
                    assert "secret-ipv6" not in msg and "secret-unclosed" not in msg and "secret-port" not in msg
                    assert "[::1" not in msg and "99999" not in msg

                # After correcting the setting, the next poll sends /poll/fail and confirms 204.
                monkeypatch.setenv(HEARTBEAT_ENV_VAR, good_url)
                monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, good_url)
                for s in ("kalshi", "polymarket"):
                    target_cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(_mk(s, t_60, t_120))
                r2 = run_dnpl_alert_check(target_cli, now=t_121)
                assert r2["fail_ping_delivered"] is True and r2["confirmed_delivery"] is True
                assert hits == ["/poll/fail"], (channel, bad, hits)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_coordinator_7894590263_silent_stop_after_acked_warning_escalates(monkeypatch):
    """Coordinator 7894590263: silent stop or frozen counter after acked warning escalates once."""
    from app.utils.dnpl_alert_monitor import (
        _ESCALATION_OVER_PREVIEW_ERRORS,
        _MONITOR_STATE_ATOMIC_SET_LUA,
        _NON_STOP_WARNING_CATEGORIES,
        _is_state_superseded,
        _max_iso_str,
        _ratchet_active_outage_evidence,
    )

    monkeypatch.setenv(HEARTBEAT_ENV_VAR, "https://hb.example/poll")
    monkeypatch.setenv(UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR, "https://hb.example/err")

    # 1. Both persistence contracts list silent_worker, single_source_stopped, and frozen_counter.
    for cat in ("silent_worker", "single_source_stopped", "frozen_counter"):
        assert cat in _ESCALATION_OVER_PREVIEW_ERRORS
        assert f"cat == '{cat}'" in _MONITOR_STATE_ATOMIC_SET_LUA
        existing_warn = {
            "active_outage": True,
            "fail_acknowledged": True,
            "outage_category": "preview_errors",
            "state_updated_at_ms": 1000,
            "state_token": "tok-old",
            "fail_retry_epoch": 0,
        }
        assert _is_state_superseded(
            existing_warn,
            1000,
            True,
            expected_token="tok-stale",
            new_epoch=0,
            new_acked=False,
            new_category=cat,
        ) is False
        existing_stop = {
            "active_outage": True,
            "fail_acknowledged": True,
            "outage_category": cat,
            "state_updated_at_ms": 1000,
            "state_token": "tok-stop",
            "fail_retry_epoch": 0,
        }
        # Stale non-stop warning cannot downgrade persisted silent/frozen stop even at newer ms.
        assert _is_state_superseded(
            existing_stop,
            2000,
            True,
            expected_token="tok-stale",
            new_epoch=0,
            new_acked=False,
            new_category="preview_errors",
        ) is True

    class _LuaParityRedis(_FakeRedis):
        def eval(self, _script, _numkeys, key, payload, ex, new_ms, new_active, expected_tok, new_epoch, *_rest):
            raw_cur = self.data.get(key)
            nxt = json.loads(payload)
            if raw_cur is None:
                self.data[key] = payload
                return 1
            cur = json.loads(raw_cur)
            old_active = 1 if cur.get("active_outage") is True else 0
            old_ms = int(cur.get("state_updated_at_ms") or 0)
            old_tok = str(cur.get("state_token") or "")
            old_epoch = int(cur.get("fail_retry_epoch") or 0)
            new_active_i = int(new_active)
            new_ms_i = int(new_ms)
            new_epoch_i = int(new_epoch)
            new_acked = nxt.get("fail_acknowledged") is True
            cur_cat = cur.get("outage_category")
            nxt_cat = nxt.get("outage_category")
            is_esc = cur_cat in _NON_STOP_WARNING_CATEGORIES and nxt_cat in _ESCALATION_OVER_PREVIEW_ERRORS
            if new_epoch_i < old_epoch:
                return 0
            if new_epoch_i == old_epoch and new_ms_i < old_ms:
                if not (old_active == 1 and new_active_i == 1 and not new_acked and is_esc):
                    return 0
            if (
                old_active == 1
                and new_active_i == 1
                and str(expected_tok) != "__UNOBSERVED__"
                and old_tok != str(expected_tok)
                and cur_cat in _ESCALATION_OVER_PREVIEW_ERRORS
                and nxt_cat in _NON_STOP_WARNING_CATEGORIES
            ):
                return 0
            if new_ms_i == old_ms and new_epoch_i == old_epoch:
                same_ms_esc = old_active == 1 and new_active_i == 1 and not new_acked and is_esc
                if not (old_active == 0 and new_active_i == 1 and not new_acked) and not same_ms_esc:
                    if str(expected_tok) != "__UNOBSERVED__" and old_tok != str(expected_tok):
                        return 0
            if old_active == 1 and new_active_i == 1:
                rat = _ratchet_active_outage_evidence(nxt, cur, cur_is_donor=True)
                rat["state_updated_at_ms"] = max(old_ms, new_ms_i)
                best_ts = _max_iso_str(cur.get("state_updated_at"), rat.get("state_updated_at"))
                if best_ts is not None:
                    rat["state_updated_at"] = best_ts
                self.data[key] = json.dumps(rat)
                return 1
            self.data[key] = payload
            return 1

    def _mk_cli(mode: str):
        return _LuaParityRedis() if mode == "lua" else _FakeRedis()

    def _mk_rcpt(src: str, ws: datetime, we: datetime, *, err: int = 0, fid: str = ""):
        d = {
            "source": src,
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_end_ms": int(round(we.timestamp() * 1000)),
            "window_s": round((we - ws).total_seconds(), 3),
            "published": 10,
            "committed": 5,
            "preview_errors": err,
            "authority_refused": 0,
            "revoked": 0,
            "unpreviewed": 0,
            "emitted_at": we.isoformat(),
            "emitted_at_ms": int(round(we.timestamp() * 1000)),
            "dyno": "worker-ws.1",
            "partial": False,
        }
        if fid:
            d["failure_id"] = fid
        return d

    def _set_live(cli, src: str, ts: datetime, count: int) -> None:
        cli.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}"] = json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": 4,
            "frames_published_total": count,
            "last_frame_published_at": ts.isoformat(),
            "dyno": "worker-ws.1",
        })

    def _clear_expired(cli, now_dt: datetime, ttl_expire_receipts: bool) -> None:
        for s in ("kalshi", "polymarket"):
            lk = f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{s}"
            if lk in cli.data:
                p_dt = datetime.fromisoformat(json.loads(cli.data[lk])["last_frame_published_at"])
                if (now_dt - p_dt).total_seconds() >= 180:
                    cli.data.pop(lk, None)
            if ttl_expire_receipts:
                rk = f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"
                if rk in cli.data:
                    e_dt = datetime.fromisoformat(json.loads(cli.data[rk])["emitted_at"])
                    if (now_dt - e_dt).total_seconds() >= 300:
                        cli.data.pop(rk, None)

    t0 = T0.replace(microsecond=0)

    # 2. Exact Coordinator replay: warn at 0, cease updates, live expires +180, receipt expires/stales +300.
    for mode in ("python", "lua"):
        for warn_src in ("kalshi", "polymarket"):
            for stop_target in ("kalshi", "polymarket", "both"):
                for ttl_expire in (True, False):
                    reset_dnpl_alert_monitor_fallback_state()
                    cli = _mk_cli(mode)
                    sent: list[tuple[int, str]] = []
                    counts = {"kalshi": 100, "polymarket": 200}

                    # -120, -60: clean baseline
                    for off in (-120, -60):
                        ts = t0 + timedelta(seconds=off)
                        for s in ("kalshi", "polymarket"):
                            counts[s] += 10
                            _set_live(cli, s, ts, counts[s])
                            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                            )
                        r = run_dnpl_alert_check(
                            cli,
                            now=ts,
                            ping_ok=lambda _e, _o=off, _s=sent: (_s.append((_o, "ok")) or True),
                            ping_fail=lambda _e, _o=off, _s=sent: (_s.append((_o, "fail")) or True),
                        )
                        assert r["status"] == ("baseline_pending" if off == -120 else "ok")

                    # 0: acknowledge one preview warning on warn_src
                    for s in ("kalshi", "polymarket"):
                        counts[s] += 10
                        _set_live(cli, s, t0, counts[s])
                        is_warn = s == warn_src
                        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                            _mk_rcpt(
                                s,
                                t0 - timedelta(seconds=60),
                                t0,
                                err=1 if is_warn else 0,
                                fid=f"w-{warn_src}" if is_warn else "",
                            )
                        )
                    r0 = run_dnpl_alert_check(
                        cli,
                        now=t0,
                        ping_ok=lambda _e, _s=sent: (_s.append((0, "ok")) or True),
                        ping_fail=lambda _e, _s=sent: (_s.append((0, "fail")) or True),
                    )
                    assert r0["status"] == "alert" and r0["category"] == "preview_errors"
                    assert r0["confirmed_delivery"] is True
                    assert [x for x in sent if x[1] == "fail"] == [(0, "fail")]

                    stopped_srcs = ("kalshi", "polymarket") if stop_target == "both" else (stop_target,)
                    expected_cat = "silent_worker" if stop_target == "both" else "single_source_stopped"

                    for off in (60, 120, 180, 240, 300, 360):
                        ts = t0 + timedelta(seconds=off)
                        for s in ("kalshi", "polymarket"):
                            if s not in stopped_srcs:
                                counts[s] += 10
                                _set_live(cli, s, ts, counts[s])
                                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                                    _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                                )
                        _clear_expired(cli, ts, ttl_expire)
                        res = run_dnpl_alert_check(
                            cli,
                            now=ts,
                            ping_ok=lambda _e, _o=off, _s=sent: (_s.append((_o, "ok")) or True),
                            ping_fail=lambda _e, _o=off, _s=sent: (_s.append((_o, "fail")) or True),
                        )
                        ctx = (mode, warn_src, stop_target, ttl_expire, off, res, sent)
                        if off < 240:
                            assert res["status"] == "alert" and res["deduplicated"] is True, ctx
                            assert [x for x in sent if x[1] == "fail"] == [(0, "fail")], ctx
                        elif off == 240:
                            assert res["status"] == "alert" and res["category"] == expected_cat, ctx
                            assert res["immediate_page"] is True and res["deduplicated"] is False, ctx
                            assert res["confirmed_delivery"] is True, ctx
                            assert [x for x in sent if x[1] == "fail"] == [(0, "fail"), (240, "fail")], ctx
                        else:
                            assert res["status"] == "alert" and res["category"] == expected_cat, ctx
                            assert res["deduplicated"] is True and res["confirmed_delivery"] is True, ctx
                            assert [x for x in sent if x[1] == "fail"] == [(0, "fail"), (240, "fail")], ctx

    # 3. Retry until confirmed on silent-stop escalation (both persistence paths & both feeds).
    for mode in ("python", "lua"):
        for warn_src in ("kalshi", "polymarket"):
            peer = "polymarket" if warn_src == "kalshi" else "kalshi"
            reset_dnpl_alert_monitor_fallback_state()
            cli = _mk_cli(mode)
            counts = {"kalshi": 100, "polymarket": 200}
            for off in (-120, -60):
                ts = t0 + timedelta(seconds=off)
                for s in ("kalshi", "polymarket"):
                    counts[s] += 10
                    _set_live(cli, s, ts, counts[s])
                    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                        _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                    )
                run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
            for s in ("kalshi", "polymarket"):
                counts[s] += 10
                _set_live(cli, s, t0, counts[s])
                is_warn = s == warn_src
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _mk_rcpt(s, t0 - timedelta(seconds=60), t0, err=1 if is_warn else 0, fid="rw" if is_warn else "")
                )
            assert run_dnpl_alert_check(cli, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["confirmed_delivery"] is True

            fail_attempts: list[int] = []
            for off, allow_ok in ((60, True), (120, True), (180, True), (240, False), (300, True), (360, True), (420, True)):
                ts = t0 + timedelta(seconds=off)
                counts[peer] += 10
                _set_live(cli, peer, ts, counts[peer])
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{peer}"] = json.dumps(
                    _mk_rcpt(peer, ts - timedelta(seconds=60), ts)
                )
                _clear_expired(cli, ts, True)
                r = run_dnpl_alert_check(
                    cli,
                    now=ts,
                    ping_ok=lambda _e: True,
                    ping_fail=lambda _e, _o=off, _ok=allow_ok, _fa=fail_attempts: (_fa.append(_o) or _ok),
                )
                if off == 240:
                    assert r["category"] == "single_source_stopped" and r["confirmed_delivery"] is False
                    assert r["deduplicated"] is False
                elif off == 300:
                    assert r["category"] == "single_source_stopped" and r["confirmed_delivery"] is True
                    assert r["deduplicated"] is False
                elif off in (360, 420):
                    assert r["category"] == "single_source_stopped" and r["confirmed_delivery"] is True
                    assert r["deduplicated"] is True
            assert fail_attempts == [240, 300], (mode, warn_src, fail_attempts)

    # 4. Frozen counter after acked warning escalates once and does not repeat.
    for mode in ("python", "lua"):
        reset_dnpl_alert_monitor_fallback_state()
        cli = _mk_cli(mode)
        for off in (-120, -60):
            ts = t0 + timedelta(seconds=off)
            for s, base in (("kalshi", 100), ("polymarket", 200)):
                _set_live(cli, s, ts, base + (off + 180))
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                )
            run_dnpl_alert_check(cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e: True)
        _set_live(cli, "kalshi", t0, 290)
        _set_live(cli, "polymarket", t0, 390)
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
            _mk_rcpt("kalshi", t0 - timedelta(seconds=60), t0, err=1, fid="fw")
        )
        cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
            _mk_rcpt("polymarket", t0 - timedelta(seconds=60), t0)
        )
        assert run_dnpl_alert_check(cli, now=t0, ping_ok=lambda _e: True, ping_fail=lambda _e: True)["category"] == "preview_errors"
        sent_fc: list[int] = []
        for off in (60, 120, 180, 240, 300, 360):
            ts = t0 + timedelta(seconds=off)
            # Keep kalshi live marker fresh at frozen count=290; keep polymarket advancing.
            _set_live(cli, "kalshi", ts, 290)
            _set_live(cli, "polymarket", ts, 390 + off)
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(
                _mk_rcpt("kalshi", ts - timedelta(seconds=60), ts)
            )
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(
                _mk_rcpt("polymarket", ts - timedelta(seconds=60), ts)
            )
            r = run_dnpl_alert_check(
                cli,
                now=ts,
                ping_ok=lambda _e: True,
                ping_fail=lambda _e, _o=off, _sf=sent_fc: (_sf.append(_o) or True),
            )
            if off >= 300:
                assert r["category"] == "frozen_counter", (mode, off, r)
        assert len(sent_fc) == 1, (mode, sent_fc)

    # 5. Control without initial warning sends once at +180 and does not repeat.
    for stop_target in ("kalshi", "polymarket", "both"):
        reset_dnpl_alert_monitor_fallback_state()
        cli = _FakeRedis()
        counts = {"kalshi": 100, "polymarket": 200}
        sent_ctrl: list[int] = []
        for off in (-120, -60, 0):
            ts = t0 + timedelta(seconds=off)
            for s in ("kalshi", "polymarket"):
                counts[s] += 10
                _set_live(cli, s, ts, counts[s])
                cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                    _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                )
            assert run_dnpl_alert_check(
                cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e, _o=off, _sc=sent_ctrl: (_sc.append(_o) or True)
            )["status"] == ("baseline_pending" if off == -120 else "ok")
        stopped_srcs = ("kalshi", "polymarket") if stop_target == "both" else (stop_target,)
        for off in (60, 120, 180, 240, 300, 360):
            ts = t0 + timedelta(seconds=off)
            for s in ("kalshi", "polymarket"):
                if s not in stopped_srcs:
                    counts[s] += 10
                    _set_live(cli, s, ts, counts[s])
                    cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                        _mk_rcpt(s, ts - timedelta(seconds=60), ts)
                    )
            _clear_expired(cli, ts, True)
            run_dnpl_alert_check(
                cli, now=ts, ping_ok=lambda _e: True, ping_fail=lambda _e, _o=off, _sc=sent_ctrl: (_sc.append(_o) or True)
            )
        assert sent_ctrl == [180], (stop_target, sent_ctrl)

    # 6. Continuing preview_errors with fresh advancing live markers never repeats after t=0.
    reset_dnpl_alert_monitor_fallback_state()
    cli = _FakeRedis()
    counts = {"kalshi": 100, "polymarket": 200}
    sent_cont: list[int] = []
    for off in (-120, -60, 0, 60, 120, 180, 240, 300, 360):
        ts = t0 + timedelta(seconds=off)
        for s in ("kalshi", "polymarket"):
            counts[s] += 10
            _set_live(cli, s, ts, counts[s])
            is_err = s == "kalshi" and off >= 0
            cli.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{s}"] = json.dumps(
                _mk_rcpt(
                    s,
                    ts - timedelta(seconds=60),
                    ts,
                    err=1 if is_err else 0,
                    fid=f"cw-{off}" if is_err else "",
                )
            )
        r = run_dnpl_alert_check(
            cli,
            now=ts,
            ping_ok=lambda _e: True,
            ping_fail=lambda _e, _o=off, _sc=sent_cont: (_sc.append(_o) or True),
        )
        if off >= 0:
            assert r["status"] == "alert" and r["category"] == "preview_errors", (off, r)
    assert sent_cont == [0], sent_cont
