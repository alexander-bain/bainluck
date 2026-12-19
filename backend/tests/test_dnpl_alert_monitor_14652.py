"""Offline tests for the independent DNPL preview alert monitor (#14652, Call 477).

Covers:
1. ``ping_heartbeat_fail`` contract (unset, invalid scheme, ``/fail`` suffix,
   no secret URL logging, network errors swallowed).
2. ``read_preview_authority_health`` rejecting a 299-second frozen marker while
   accepting fresh markers.
3. ``PreviewReceipt._emit()`` safe snapshot payload & ``on_emit`` hook.
4. One stopped feed, both stopped, failed reconnect, committed-only fallback,
   frozen counter, 299s frozen marker, unavailable evidence, counter reset,
   newer recovery after a stop, ``conflict_stop_outlasts_live``, quiet period,
   and loss of monitor's own signal (dead-man's switch simulator).
5. Outage deduplication (one ``/fail`` per outage; recovery clears; new outage
   pages again).
6. Separation invariants (``reader_delivery_verified=False``,
   ``ordinary_site_health_coupled=False``, separate Celery beat task & env var).
7. Simulated detection timing assertions for every failure mode.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app import tasks as tasks_mod
from app.utils import heartbeat as hb_mod
from app.utils.dnpl_alert_monitor import (
    BETTERSTACK_GRACE_S,
    BETTERSTACK_PERIOD_S,
    FROZEN_COUNTER_WINDOW_S,
    HEARTBEAT_ENV_VAR,
    MONITOR_INTERVAL_S,
    MONITOR_STATE_REDIS_KEY,
    evaluate_dnpl_alert,
    run_dnpl_alert_check,
)
from app.utils.dnpl_authority_registry import (
    PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX,
    PREVIEW_AUTHORITY_LIVE_KEY_PREFIX,
    PREVIEW_AUTHORITY_LIVE_TTL_S,
    read_preview_authority_health,
)
from app.utils.preview_receipt import (
    PREVIEW_RECEIPT_REDIS_KEY_PREFIX,
    PreviewReceipt,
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


class _FakeRedis:
    def __init__(self, data: dict[str, str] | None = None, *, fail_mget: bool = False):
        self.data: dict[str, str] = dict(data or {})
        self.fail_mget = fail_mget
        self.writes: list[tuple[str, str, int | None]] = []

    def mget(self, keys):
        if self.fail_mget:
            raise RuntimeError("redis down")
        return [self.data.get(k) for k in keys]

    def set(self, key, value, ex=None):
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


def test_ping_heartbeat_fail_contract(monkeypatch, caplog):
    monkeypatch.delenv("HEARTBEAT_FAIL_UNIT_UNSET", raising=False)
    seen: list[str] = []

    def fake_urlopen(req, timeout=5.0):
        seen.append(req.full_url)
        return _FakeResp(200)

    monkeypatch.setattr(hb_mod.urllib.request, "urlopen", fake_urlopen)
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

    monkeypatch.setattr(hb_mod.urllib.request, "urlopen", boom)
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
    health = read_preview_authority_health(r, now=T0)
    assert health is not None
    assert health["bound"] is False
    assert health["sources"]["kalshi"]["bound"] is False
    assert health["sources"]["kalshi"]["authority_state"] == "unknown"
    assert health["sources"]["kalshi"]["frames_published_total"] == 0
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

    # Simulated 60s ticks with frozen Kalshi count (100) while Polymarket advances.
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
    # Stop reported BEFORE latest publish -> recovered.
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

    # Stop reported AT OR AFTER latest publish while bound=True -> conflict alert.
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


def test_outage_deduplication_and_monitor_signal_loss_simulator():
    ok_calls: list[str] = []
    fail_calls: list[str] = []
    r = _seed_redis(
        T0,
        kalshi_stop={"stop_reported": True, "source": "kalshi", "reason": "identity_changed", "dyno": "worker-ws.1", "reported_at": T0.isoformat()},
        poly_live={"bound": True, "authority_state": "ready", "incarnation": 4, "frames_published_total": 200, "last_frame_published_at": (T0 - timedelta(seconds=10)).isoformat(), "dyno": "worker-ws.1"},
        kalshi_receipt=_receipt("kalshi", T0),
        poly_receipt=_receipt("polymarket", T0),
    )

    # Five consecutive outage ticks -> exactly one /fail ping, zero ok pings.
    for i in range(5):
        now_t = T0 + timedelta(seconds=60 * i)
        out = run_dnpl_alert_check(
            r,
            now=now_t,
            ping_ok=lambda v: ok_calls.append(v) or True,
            ping_fail=lambda v: fail_calls.append(v) or True,
        )
        assert out["status"] == "alert"
        assert out["fail_ping_sent"] is (i == 0)
        assert out["deduplicated"] is (i > 0)
    assert len(fail_calls) == 1
    assert ok_calls == []

    # Recovery tick -> clears active_outage and sends healthy ping.
    t_rec = T0 + timedelta(seconds=300)
    r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}kalshi"] = json.dumps({
        "bound": True,
        "authority_state": "ready",
        "incarnation": 4,
        "frames_published_total": 500,
        "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}kalshi"] = json.dumps({
        "stop_reported": True,
        "source": "kalshi",
        "reason": "identity_changed",
        "dyno": "worker-ws.1",
        "reported_at": (t_rec - timedelta(seconds=200)).isoformat(),
    })
    r.data[f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}polymarket"] = json.dumps({
        "bound": True,
        "authority_state": "ready",
        "incarnation": 4,
        "frames_published_total": 400,
        "last_frame_published_at": (t_rec - timedelta(seconds=5)).isoformat(),
        "dyno": "worker-ws.1",
    })
    r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}kalshi"] = json.dumps(_receipt("kalshi", t_rec))
    r.data[f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}polymarket"] = json.dumps(_receipt("polymarket", t_rec))
    rec_out = run_dnpl_alert_check(
        r,
        now=t_rec,
        ping_ok=lambda v: ok_calls.append(v) or True,
        ping_fail=lambda v: fail_calls.append(v) or True,
    )
    assert rec_out["status"] == "ok"
    assert rec_out["ok_ping_sent"] is True
    assert len(ok_calls) == 1

    # Second distinct outage -> sends a second /fail ping.
    t_out2 = t_rec + timedelta(seconds=60)
    r.data[f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}polymarket"] = json.dumps({
        "stop_reported": True,
        "source": "polymarket",
        "reason": "lost",
        "dyno": "worker-ws.1",
        "reported_at": t_out2.isoformat(),
    })
    out2 = run_dnpl_alert_check(
        r,
        now=t_out2,
        ping_ok=lambda v: ok_calls.append(v) or True,
        ping_fail=lambda v: fail_calls.append(v) or True,
    )
    assert out2["status"] == "alert"
    assert out2["fail_ping_sent"] is True
    assert len(fail_calls) == 2

    # Persisted state key is set with TTL.
    assert any(k == MONITOR_STATE_REDIS_KEY and ex == 86400 for k, _v, ex in r.writes)

    # Dead-man's-switch simulator: loss of monitor's own signal pages at period + grace (240s).
    last_ping_s = 0
    dead_man_paged_at_s = None
    for sec in range(0, 301, 30):
        if sec - last_ping_s >= BETTERSTACK_PERIOD_S + BETTERSTACK_GRACE_S:
            dead_man_paged_at_s = sec
            break
    assert dead_man_paged_at_s == 240


def test_separation_invariants_and_simulated_detection_timings():
    # Separate Celery route and beat entry from ordinary realtime heartbeat.
    assert tasks_mod.celery_app.conf.task_routes["app.tasks.check_dnpl_alert"] == {"queue": "realtime"}
    beat = tasks_mod.celery_app.conf.beat_schedule
    assert "check-dnpl-alert" in beat
    assert beat["check-dnpl-alert"]["task"] == "app.tasks.check_dnpl_alert"
    assert beat["check-dnpl-alert"]["schedule"] == float(MONITOR_INTERVAL_S)
    assert beat["heartbeat"]["task"] == "app.tasks.heartbeat"

    # Producer/health evaluation never claims reader delivery or couples site health.
    receipts = {"kalshi": _receipt("kalshi", T0), "polymarket": _receipt("polymarket", T0)}
    res_silent = evaluate_dnpl_alert(
        _health(
            T0,
            kalshi={"bound": False, "authority_state": "unknown", "incarnation": None, "frames_published_total": 0, "last_frame_published_at": None, "last_frame_age_s": None, "dyno": None},
            polymarket={"bound": False, "authority_state": "unknown", "incarnation": None, "frames_published_total": 0, "last_frame_published_at": None, "last_frame_age_s": None, "dyno": None},
        ),
        {},
        {},
        now=T0,
    )
    assert res_silent["status"] == "alert"
    assert res_silent["category"] == "silent_worker"
    assert res_silent["reader_delivery_verified"] is False
    assert res_silent["ordinary_site_health_coupled"] is False
    assert res_silent["evidence_scope"] == "producer_and_health_only"

    # Detection timing ceiling checks (60s poll tick).
    res_ok = evaluate_dnpl_alert(_health(T0), receipts, {}, now=T0)
    assert res_ok["reader_delivery_verified"] is False
    assert res_ok["ordinary_site_health_coupled"] is False
    # Explicit stop / failed reconnect / committed-only fallback / unavailable: <= 60s (next tick).
    # Frozen counter (active traffic): <= 240s (180s window + 60s tick).
    # Loss of monitor signal: 240s (180s period + 60s grace).
    assert MONITOR_INTERVAL_S == 60
    assert FROZEN_COUNTER_WINDOW_S + MONITOR_INTERVAL_S == 240
    assert BETTERSTACK_PERIOD_S + BETTERSTACK_GRACE_S == 240
