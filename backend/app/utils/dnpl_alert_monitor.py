"""Independent DNPL live-preview alert monitor (#14652, Ruling 661, Call 477).

Evaluates per-source preview authority health markers plus per-source minute
receipts (`bainluck:preview_receipt:<source>`) independently of ordinary site
health (`/api/health` status/db/redis) and independently of the realtime Celery
heartbeat (`HEARTBEAT_URL_CELERY_REALTIME`).

Alerts via a dedicated Better Stack heartbeat (`HEARTBEAT_URL_DNPL_PREVIEW`):
- Healthy ticks send GET `<url>`.
- Outage ticks send GET `<url>/fail` once per outage (deduplicated until
  recovery), and suppress healthy pings while the outage remains active.
- Loss of the monitor's own signal is caught by Better Stack's dead-man's
  switch after ``BETTERSTACK_PERIOD_S + BETTERSTACK_GRACE_S`` (240s).

Evidence scope is strictly producer and health markers only. Actual reader SSE
delivery verification remains separate (`reader_delivery_verified=False`).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from app.utils.dnpl_authority_registry import (
    PREVIEW_AUTHORITY_HEALTH_SOURCES,
    read_preview_authority_health,
)
from app.utils.heartbeat import ping_heartbeat, ping_heartbeat_fail
from app.utils.preview_receipt import PREVIEW_RECEIPT_REDIS_KEY_PREFIX

logger = logging.getLogger(__name__)

HEARTBEAT_ENV_VAR = "HEARTBEAT_URL_DNPL_PREVIEW"
MONITOR_STATE_REDIS_KEY = "bainluck:dnpl_alert_monitor:state"
MONITOR_STATE_REDIS_TTL_S = 86400
MONITOR_INTERVAL_S = 60
MAX_LIVE_MARKER_AGE_S = 180.0
MAX_RECEIPT_AGE_S = 180.0
FROZEN_COUNTER_WINDOW_S = 180.0
BETTERSTACK_PERIOD_S = 180
BETTERSTACK_GRACE_S = 60

_RECONNECT_FAILURE_REASONS = frozenset(
    {
        "identity_changed",
        "policy_mismatch",
        "guard_refused",
        "guard_lost",
        "dirty_result",
        "lost_admission",
        "lost",
        "rebind_failed",
        "reconnect_failed",
    }
)


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _decode_json_dict(raw: Any) -> Optional[dict[str, Any]]:
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, (str, bytes)):
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _nonneg_int(value: Any) -> Optional[int]:
    if type(value) is int and value >= 0:
        return value
    return None


def _evaluate_source(
    source_name: str,
    src_health: Any,
    receipt: Optional[dict[str, Any]],
    prev_src: dict[str, Any],
    now: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(src_health, dict):
        return (
            {"source": source_name, "ok": False, "category": "unavailable_evidence", "reason": "missing_source_health"},
            dict(prev_src),
        )

    bound = src_health.get("bound") is True
    authority_state = src_health.get("authority_state")
    count = _nonneg_int(src_health.get("frames_published_total"))
    published_at = _parse_iso_dt(src_health.get("last_frame_published_at"))
    reported_at = _parse_iso_dt(src_health.get("reported_at"))
    stop_reason = src_health.get("reason") if isinstance(src_health.get("reason"), str) else None
    raw_age = src_health.get("last_frame_age_s")
    if isinstance(raw_age, (int, float)) and raw_age >= 0:
        live_age_s: Optional[float] = float(raw_age)
    elif published_at is not None:
        live_age_s = max(0.0, (now - published_at).total_seconds())
    else:
        live_age_s = None

    live_fresh = (
        bound
        and authority_state == "ready"
        and count is not None
        and count > 0
        and published_at is not None
        and live_age_s is not None
        and live_age_s <= MAX_LIVE_MARKER_AGE_S
    )

    # Check stop marker vs publication timestamp.
    stop_present = (
        authority_state == "stopped"
        or reported_at is not None
        or stop_reason is not None
    )
    stop_active = False
    stop_superseded_by_recovery = False
    if stop_present:
        if (
            reported_at is not None
            and published_at is not None
            and reported_at < published_at
            and live_fresh
        ):
            stop_superseded_by_recovery = True
        else:
            stop_active = True

    # Check per-source minute receipt freshness and semantics.
    receipt_fresh = False
    receipt_age_s: Optional[float] = None
    r_published: Optional[int] = None
    r_committed: Optional[int] = None
    r_errors: Optional[int] = None
    r_refused: Optional[int] = None
    if isinstance(receipt, dict):
        r_ts = _parse_iso_dt(receipt.get("emitted_at")) or _parse_iso_dt(receipt.get("window_end"))
        if r_ts is not None:
            receipt_age_s = max(0.0, (now - r_ts).total_seconds())
            receipt_fresh = receipt_age_s <= MAX_RECEIPT_AGE_S
        r_published = _nonneg_int(receipt.get("published"))
        r_committed = _nonneg_int(receipt.get("committed"))
        r_errors = _nonneg_int(receipt.get("preview_errors"))
        r_refused = _nonneg_int(receipt.get("authority_refused"))

    quiet_period_ok = (
        receipt_fresh
        and r_committed == 0
        and r_published == 0
        and r_errors == 0
        and r_refused == 0
        and not stop_active
    )
    committed_only_fallback = (
        receipt_fresh
        and r_published == 0
        and (
            (r_committed is not None and r_committed > 0)
            or (r_refused is not None and r_refused > 0)
        )
    )

    # Track baseline for frozen-counter vs counter-reset detection.
    prev_count = _nonneg_int(prev_src.get("last_count"))
    prev_published_at = _parse_iso_dt(prev_src.get("last_published_at"))
    prev_advanced_at = _parse_iso_dt(prev_src.get("last_advanced_at"))

    next_src = dict(prev_src)
    counter_reset = False
    counter_advanced = False
    frozen_counter = False

    if live_fresh and count is not None and published_at is not None:
        if prev_count is None or prev_published_at is None or prev_advanced_at is None:
            next_src = {
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
            counter_advanced = True
        elif count < prev_count and published_at > prev_published_at:
            # Clean worker restart / counter reset with strictly newer publish timestamp.
            counter_reset = True
            next_src = {
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
        elif count > prev_count:
            counter_advanced = True
            next_src = {
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
        else:
            stalled_for_s = max(0.0, (now - prev_advanced_at).total_seconds())
            if stalled_for_s > FROZEN_COUNTER_WINDOW_S and not quiet_period_ok:
                frozen_counter = True
    elif (
        bound
        and authority_state == "ready"
        and count is not None
        and count > 0
        and published_at is not None
        and live_age_s is not None
        and live_age_s > MAX_LIVE_MARKER_AGE_S
        and not quiet_period_ok
    ):
        frozen_counter = True

    base_info = {
        "source": source_name,
        "bound": bound,
        "authority_state": authority_state,
        "live_age_s": round(live_age_s, 3) if live_age_s is not None else None,
        "receipt_fresh": receipt_fresh,
        "receipt_age_s": round(receipt_age_s, 3) if receipt_age_s is not None else None,
        "stop_superseded_by_recovery": stop_superseded_by_recovery,
        "counter_reset": counter_reset,
        "counter_advanced": counter_advanced,
        "preview_errors": r_errors if receipt_fresh else None,
        "published": r_published if receipt_fresh else None,
        "committed": r_committed if receipt_fresh else None,
    }

    if stop_active:
        if bound and authority_state == "ready":
            cat = "conflict_stop_outlasts_live"
        elif stop_reason in _RECONNECT_FAILURE_REASONS:
            cat = "failed_reconnect"
        else:
            cat = "explicit_stop"
        return ({**base_info, "ok": False, "category": cat, "reason": stop_reason or "authority_stopped"}, next_src)

    if committed_only_fallback:
        return ({**base_info, "ok": False, "category": "committed_only_fallback", "reason": "committed_without_preview"}, next_src)

    if frozen_counter:
        return ({**base_info, "ok": False, "category": "frozen_counter", "reason": "counter_or_marker_stale"}, next_src)

    if not live_fresh and not quiet_period_ok:
        return ({**base_info, "ok": False, "category": "silent_source", "reason": "no_fresh_live_marker_or_receipt"}, next_src)

    if quiet_period_ok and not live_fresh:
        return ({**base_info, "ok": True, "category": "quiet_period_ok", "reason": None}, next_src)

    if counter_reset:
        return ({**base_info, "ok": True, "category": "counter_reset_ok", "reason": None}, next_src)

    return ({**base_info, "ok": True, "category": "healthy", "reason": None}, next_src)


def evaluate_dnpl_alert(
    health: Optional[dict[str, Any]],
    receipts: Optional[dict[str, Optional[dict[str, Any]]]],
    previous_state: Optional[dict[str, Any]],
    *,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Pure evaluation of DNPL preview health + per-source minute receipts."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    prev = previous_state if isinstance(previous_state, dict) else {}
    prev_sources = prev.get("sources") if isinstance(prev.get("sources"), dict) else {}
    receipts_map = receipts if isinstance(receipts, dict) else {}

    base = {
        "evaluated_at": now.isoformat(),
        "reader_delivery_verified": False,
        "evidence_scope": "producer_and_health_only",
        "ordinary_site_health_coupled": False,
    }

    if not isinstance(health, dict) or not isinstance(health.get("sources"), dict):
        next_state = {
            "sources": prev_sources,
            "active_outage": prev.get("active_outage") is True,
            "outage_opened_at": prev.get("outage_opened_at"),
            "outage_fingerprint": "unavailable_evidence",
        }
        return {
            **base,
            "status": "alert",
            "category": "unavailable_evidence",
            "immediate_page": True,
            "sources": {},
            "next_state": next_state,
        }

    src_results: dict[str, dict[str, Any]] = {}
    next_sources: dict[str, dict[str, Any]] = {}
    for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
        res, ns = _evaluate_source(
            src,
            health["sources"].get(src),
            _decode_json_dict(receipts_map.get(src)),
            prev_sources.get(src) if isinstance(prev_sources.get(src), dict) else {},
            now,
        )
        src_results[src] = res
        next_sources[src] = ns

    failing = [src for src in PREVIEW_AUTHORITY_HEALTH_SOURCES if not src_results[src]["ok"]]
    if not failing:
        cats = {src_results[src]["category"] for src in PREVIEW_AUTHORITY_HEALTH_SOURCES}
        if "counter_reset_ok" in cats:
            overall = "counter_reset_ok"
        elif cats == {"quiet_period_ok"} or ("quiet_period_ok" in cats and "healthy" in cats):
            overall = "quiet_period_ok" if cats == {"quiet_period_ok"} else "healthy"
        else:
            overall = "healthy"
        next_state = {
            "sources": next_sources,
            "active_outage": False,
            "outage_opened_at": None,
            "outage_fingerprint": None,
        }
        return {
            **base,
            "status": "ok",
            "category": overall,
            "immediate_page": False,
            "sources": src_results,
            "next_state": next_state,
        }

    fail_cats = [src_results[src]["category"] for src in failing]
    if "conflict_stop_outlasts_live" in fail_cats:
        overall = "conflict_stop_outlasts_live"
    elif "committed_only_fallback" in fail_cats:
        overall = "committed_only_fallback"
    elif "failed_reconnect" in fail_cats:
        overall = "failed_reconnect"
    elif "explicit_stop" in fail_cats:
        overall = "explicit_stop" if len(failing) == 1 else "both_sources_stopped"
    elif "frozen_counter" in fail_cats:
        overall = "frozen_counter"
    elif len(failing) == len(PREVIEW_AUTHORITY_HEALTH_SOURCES):
        if all(c == "silent_source" for c in fail_cats):
            overall = "silent_worker"
        else:
            overall = "both_sources_stopped"
    else:
        overall = "single_source_stopped"

    fingerprint = f"{overall}:{','.join(sorted(failing))}"
    next_state = {
        "sources": next_sources,
        "active_outage": prev.get("active_outage") is True,
        "outage_opened_at": prev.get("outage_opened_at"),
        "outage_fingerprint": fingerprint,
    }
    return {
        **base,
        "status": "alert",
        "category": overall,
        "immediate_page": True,
        "sources": src_results,
        "next_state": next_state,
    }


def run_dnpl_alert_check(
    redis_client=None,
    *,
    env_var: str = HEARTBEAT_ENV_VAR,
    now: Optional[datetime] = None,
    ping_ok: Optional[Callable[[str], bool]] = None,
    ping_fail: Optional[Callable[[str], bool]] = None,
) -> dict[str, Any]:
    """Read markers + receipts + monitor state, evaluate, deduplicate, and ping."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    send_ok = ping_ok or ping_heartbeat
    send_fail = ping_fail or ping_heartbeat_fail

    if redis_client is None:
        try:
            from app.tasks.redis_state import get_redis_client

            redis_client = get_redis_client()
        except Exception:
            redis_client = None

    health = read_preview_authority_health(redis_client, now=now) if redis_client is not None else None
    receipts: dict[str, Optional[dict[str, Any]]] = {}
    previous_state: dict[str, Any] = {}
    if redis_client is not None:
        try:
            extra_keys = [
                *(f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}" for src in PREVIEW_AUTHORITY_HEALTH_SOURCES),
                MONITOR_STATE_REDIS_KEY,
            ]
            raw_extras = redis_client.mget(extra_keys)
            n = len(PREVIEW_AUTHORITY_HEALTH_SOURCES)
            for src, raw in zip(PREVIEW_AUTHORITY_HEALTH_SOURCES, raw_extras[:n], strict=True):
                receipts[src] = _decode_json_dict(raw)
            previous_state = _decode_json_dict(raw_extras[n]) or {}
        except Exception:
            receipts = {}
            previous_state = {}

    result = evaluate_dnpl_alert(health, receipts, previous_state, now=now)
    prev_active = previous_state.get("active_outage") is True
    next_state = result["next_state"]

    ok_ping_sent = False
    fail_ping_sent = False
    deduplicated = False

    if result["status"] == "ok":
        next_state["active_outage"] = False
        next_state["outage_opened_at"] = None
        next_state["outage_fingerprint"] = None
        ok_ping_sent = bool(send_ok(env_var))
    else:
        next_state["active_outage"] = True
        if not prev_active:
            next_state["outage_opened_at"] = now.isoformat()
            fail_ping_sent = bool(send_fail(env_var))
        else:
            deduplicated = True

    if redis_client is not None:
        try:
            redis_client.set(
                MONITOR_STATE_REDIS_KEY,
                json.dumps(next_state),
                ex=MONITOR_STATE_REDIS_TTL_S,
            )
        except Exception:
            logger.debug("dnpl_alert_monitor state persist failed", exc_info=True)

    return {
        **result,
        "ok_ping_sent": ok_ping_sent,
        "fail_ping_sent": fail_ping_sent,
        "deduplicated": deduplicated,
    }
