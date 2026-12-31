"""Cached, read-only public live summary builder for /evals and /admin.

Strictly aggregates already-existing production signals with zero secrets, zero
private URLs, zero user identifiers, and per-section fail-closed semantics
(``status: "unavailable"`` — never fabricated zeros) whenever a backing store
read fails or a requested retention window does not exist.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, FuturesMarket, RankingGrade
from app.utils.latency_stats import parse_sample_member, percentile_or_none
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE

logger = logging.getLogger(__name__)

LIVE_SUMMARY_SCHEMA = "evals-live-summary/v1"
LIVE_SUMMARY_CACHE_TTL_S = 300.0
LIVE_SUMMARY_REDIS_KEY = "evals:live_summary:v1"
LATENCY_WINDOW_1H_S = 3600
LATENCY_WINDOW_24H_S = 86400
LATENCY_WINDOW_7D_S = 604800
OVER_2S_THRESHOLD_MS = 2000.0
DAILY_RATINGS_WINDOW_DAYS = 14

#: Exact 12 production site watchers matching frontend/lib/evals/data/watchers-*.json.
SITE_WATCHERS: tuple[tuple[str, str, Optional[str]], ...] = (
    ("data-quality-watchdog", "data_quality_watchdog", None),
    ("matching-reconciliation", "matching_reconciliation", None),
    ("anchor-schedule-sentinel-daily", "anchor_schedule_sentinel", None),
    ("flow-sentinel-daily", "flow_sentinel", "bainluck:flow_sentinel:last"),
    ("grid-sentinel-daily", "grid_sentinel", "bainluck:grid_sentinel:last"),
    ("grid-register-sentinel-daily", "grid_register_sentinel", "bainluck:grid_register_sentinel:last"),
    ("tournament-register-sentinel-daily", "tournament_register_sentinel", "bainluck:tournament_register_sentinel:last"),
    ("horizon-sentinel-daily", "horizon_sentinel", "bainluck:horizon_sentinel:last"),
    ("settled-concept-sentinel-daily", "settled_concept_sentinel", "bainluck:settled_concept_sentinel:last"),
    ("typeahead-index-sentinel", "typeahead_index_sentinel", "bainluck:typeahead_index_sentinel:last"),
    ("board-sentinel-daily", "board_sentinel", "bainluck:board_sentinel:last"),
    ("schedule-sentinel-daily", "schedule_sentinel", "bainluck:schedule_sentinel:last"),
)


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_iso_str(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    clean = value.strip()
    if not clean or clean.startswith(("http://", "https://", "postgres://", "postgresql://", "redis://")):
        return None
    return clean[:64]


def _extract_sentinel_timestamp(raw: Any) -> Optional[str]:
    import json

    if raw is None:
        return None
    parsed: Any = raw
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except Exception:
            return None
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
    if isinstance(parsed, Mapping):
        for key in ("generated_at", "completed_at", "ran_at", "finished_at", "checked_at"):
            ts = _safe_iso_str(parsed.get(key))
            if ts:
                return ts
    return None


def _default_get_task_metrics(task_name: str) -> dict[str, Any]:
    from app.tasks.redis_state import get_task_metrics

    return get_task_metrics(task_name)


def _default_get_redis():
    from app.tasks.redis_state import get_redis_client

    return get_redis_client(socket_timeout=0.5, fast_fail=True)


def build_watchers_section(
    *,
    get_task_metrics_fn: Callable[[str], Mapping[str, Any]] = _default_get_task_metrics,
    redis_client: Any = None,
    use_default_redis: bool = True,
) -> dict[str, Any]:
    """Read live status and terminal timestamps for all 12 production site watchers."""
    rc = redis_client
    if rc is None and use_default_redis:
        try:
            rc = _default_get_redis()
        except Exception as exc:
            logger.debug("evals live-summary watchers redis client unavailable: %s", exc)
            rc = None

    entries: list[dict[str, Any]] = []
    reporting = 0
    read_errors = 0

    for watcher_id, task_name, sentinel_key in SITE_WATCHERS:
        metrics: Mapping[str, Any] | None = None
        try:
            raw_metrics = get_task_metrics_fn(task_name)
            if isinstance(raw_metrics, Mapping):
                metrics = raw_metrics
        except Exception as exc:
            logger.debug("evals live-summary task metrics failed for %s: %s", task_name, exc)
            read_errors += 1

        sentinel_last_run_at: Optional[str] = None
        if sentinel_key and rc is not None:
            try:
                sentinel_last_run_at = _extract_sentinel_timestamp(rc.get(sentinel_key))
            except Exception as exc:
                logger.debug("evals live-summary sentinel read failed for %s: %s", sentinel_key, exc)

        if metrics is None:
            entries.append(
                {
                    "id": watcher_id,
                    "task_name": task_name,
                    "health": "unavailable",
                    "last_run_at": sentinel_last_run_at,
                    "last_success_at": None,
                    "last_failure_at": None,
                    "consecutive_failures": None,
                    "failures_24h": None,
                    "sentinel_last_run_at": sentinel_last_run_at,
                }
            )
            continue

        health_raw = str(metrics.get("health") or "no_data").strip().lower()
        health = health_raw if health_raw in {"healthy", "degraded", "critical", "no_data"} else "no_data"
        last_success_at = _safe_iso_str(metrics.get("last_success_at"))
        last_failure_at = _safe_iso_str(metrics.get("last_failure_at"))
        last_run_at = _safe_iso_str(metrics.get("last_run_at")) or last_success_at or last_failure_at or sentinel_last_run_at
        if health != "no_data" or last_run_at is not None:
            reporting += 1

        entries.append(
            {
                "id": watcher_id,
                "task_name": task_name,
                "health": health,
                "last_run_at": last_run_at,
                "last_success_at": last_success_at,
                "last_failure_at": last_failure_at,
                "consecutive_failures": _safe_int(metrics.get("consecutive_failures"), 0),
                "failures_24h": _safe_int(metrics.get("failures_24h"), 0),
                "sentinel_last_run_at": sentinel_last_run_at,
            }
        )

    total = len(SITE_WATCHERS)
    if reporting == 0:
        status = "unavailable"
        reason: Optional[str] = "metrics_unavailable" if read_errors >= total else "no_watcher_data"
    elif reporting == total:
        status = "ok"
        reason = None
    else:
        status = "partial"
        reason = "some_watchers_without_data"

    return {
        "status": status,
        "total": total,
        "reporting": reporting,
        "entries": entries,
        "reason": reason,
    }


def _unavailable_latency_window(window_seconds: int, reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "window_seconds": window_seconds,
        "samples": None,
        "p50_ms": None,
        "p95_ms": None,
        "over_2s_count": None,
        "share_over_2s_pct": None,
        "reason": reason,
    }


def build_latency_section(
    *,
    redis_client: Any = None,
    use_default_redis: bool = True,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Summarize GET request latency honestly from Redis.

    ``LatencyMiddleware`` trims sorted sets at ``WINDOW_SECONDS = 3600`` (1 hour),
    so ``rolling_1h`` reports measured nearest-rank p50/p95/share>2s while
    ``trailing_24h`` and ``trailing_7d`` fail closed with ``window_not_retained``
    rather than fabricating zeros or mislabeling 1-hour samples.
    """
    rc = redis_client
    if rc is None and use_default_redis:
        try:
            rc = _default_get_redis()
        except Exception as exc:
            logger.debug("evals live-summary latency redis client unavailable: %s", exc)
            rc = None

    rolling_1h: dict[str, Any]
    if rc is None:
        rolling_1h = _unavailable_latency_window(LATENCY_WINDOW_1H_S, "redis_unavailable")
    else:
        now_ts = time.time() if now_epoch is None else float(now_epoch)
        cutoff = now_ts - LATENCY_WINDOW_1H_S
        try:
            raw_endpoints = rc.smembers("latency:_endpoints") or ()
            endpoints = sorted(
                ep.decode("utf-8") if isinstance(ep, (bytes, bytearray)) else str(ep)
                for ep in raw_endpoints
            )
            samples: list[float] = []
            endpoints_sampled = 0
            for ep in endpoints:
                members = rc.zrangebyscore(f"latency:{ep}", cutoff, "+inf") or ()
                ep_count = 0
                for member in members:
                    text = member.decode("utf-8") if isinstance(member, (bytes, bytearray)) else str(member)
                    parsed = parse_sample_member(text)
                    if parsed is None:
                        continue
                    latency_ms, _bucket = parsed
                    samples.append(latency_ms)
                    ep_count += 1
                if ep_count > 0:
                    endpoints_sampled += 1

            if not samples:
                rolling_1h = _unavailable_latency_window(LATENCY_WINDOW_1H_S, "no_samples_in_window")
            else:
                over_2s = sum(1 for ms in samples if ms > OVER_2S_THRESHOLD_MS)
                ordered = sorted(samples)
                rolling_1h = {
                    "status": "ok",
                    "window_seconds": LATENCY_WINDOW_1H_S,
                    "samples": len(ordered),
                    "endpoints_sampled": endpoints_sampled,
                    "p50_ms": percentile_or_none(ordered, 50),
                    "p95_ms": percentile_or_none(ordered, 95),
                    "over_2s_count": over_2s,
                    "share_over_2s_pct": round((100.0 * over_2s) / len(ordered), 2),
                    "reason": None,
                }
        except Exception as exc:
            logger.debug("evals live-summary latency redis read failed: %s", exc)
            rolling_1h = _unavailable_latency_window(LATENCY_WINDOW_1H_S, "redis_read_failed")

    trailing_24h = _unavailable_latency_window(LATENCY_WINDOW_24H_S, "window_not_retained")
    trailing_7d = _unavailable_latency_window(LATENCY_WINDOW_7D_S, "window_not_retained")
    status = "partial" if rolling_1h["status"] == "ok" else "unavailable"
    return {
        "status": status,
        "rolling_1h": rolling_1h,
        "trailing_24h": trailing_24h,
        "trailing_7d": trailing_7d,
    }


async def build_source_coverage_section(db: AsyncSession) -> dict[str, Any]:
    """Read live game counts (by status) and open market counts (by venue)."""
    try:
        event_rows = (
            await db.execute(
                select(Event.status, func.count(Event.id)).group_by(Event.status)
            )
        ).all()
        market_rows = (
            await db.execute(
                select(FuturesMarket.source, func.count(FuturesMarket.id))
                .where(FuturesMarket.status == "open")
                .group_by(FuturesMarket.source)
            )
        ).all()
    except Exception as exc:
        logger.warning("evals live-summary source_coverage DB read failed: %s", exc)
        return {
            "status": "unavailable",
            "games": None,
            "open_markets": None,
            "reason": "db_unavailable",
        }

    games_by_status: dict[str, int] = {}
    games_total = 0
    for status_raw, count_raw in event_rows:
        key = str(status_raw or "unknown").strip().lower()
        cnt = _safe_int(count_raw, 0)
        games_by_status[key] = games_by_status.get(key, 0) + cnt
        games_total += cnt

    markets_by_venue: dict[str, int] = {}
    markets_total = 0
    for source_raw, count_raw in market_rows:
        key = str(source_raw or "unknown").strip().lower()
        cnt = _safe_int(count_raw, 0)
        markets_by_venue[key] = markets_by_venue.get(key, 0) + cnt
        markets_total += cnt

    return {
        "status": "ok",
        "games": {
            "total": games_total,
            "by_status": dict(sorted(games_by_status.items())),
        },
        "open_markets": {
            "total": markets_total,
            "by_venue": dict(sorted(markets_by_venue.items())),
        },
        "reason": None,
    }


async def build_daily_card_ratings_section(
    db: AsyncSession, *, now: datetime | None = None
) -> dict[str, Any]:
    """Read trailing 14-night aggregate Daily game card ratings (zero user data)."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)
    since_dt = (ref - timedelta(days=DAILY_RATINGS_WINDOW_DAYS)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    try:
        rows = (
            await db.execute(
                select(RankingGrade.graded_at, RankingGrade.grade).where(
                    RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                    RankingGrade.graded_at >= since_dt,
                )
            )
        ).all()
    except Exception as exc:
        logger.warning("evals live-summary daily_card_ratings DB read failed: %s", exc)
        return {
            "status": "unavailable",
            "window_days": DAILY_RATINGS_WINDOW_DAYS,
            "since": since_dt.date().isoformat(),
            "until": ref.date().isoformat(),
            "total": None,
            "by_grade": None,
            "nights_with_ratings": None,
            "nights": [],
            "reason": "db_unavailable",
        }

    overall_by_grade: dict[str, int] = {}
    nights_map: dict[str, dict[str, int]] = {}
    total = 0
    for graded_at, grade_raw in rows:
        if graded_at is None:
            continue
        dt = (
            graded_at.replace(tzinfo=timezone.utc)
            if graded_at.tzinfo is None
            else graded_at.astimezone(timezone.utc)
        )
        day_key = dt.date().isoformat()
        grade_key = str(grade_raw or "unknown").strip().lower()
        overall_by_grade[grade_key] = overall_by_grade.get(grade_key, 0) + 1
        day_bucket = nights_map.setdefault(day_key, {})
        day_bucket[grade_key] = day_bucket.get(grade_key, 0) + 1
        total += 1

    nights = [
        {
            "date": day_key,
            "total": sum(day_bucket.values()),
            "by_grade": dict(sorted(day_bucket.items())),
        }
        for day_key, day_bucket in sorted(nights_map.items(), reverse=True)
    ]

    return {
        "status": "ok",
        "window_days": DAILY_RATINGS_WINDOW_DAYS,
        "since": since_dt.date().isoformat(),
        "until": ref.date().isoformat(),
        "total": total,
        "by_grade": dict(sorted(overall_by_grade.items())),
        "nights_with_ratings": len(nights),
        "nights": nights,
        "reason": None,
    }


async def build_evals_live_summary(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    get_task_metrics_fn: Callable[[str], Mapping[str, Any]] = _default_get_task_metrics,
    redis_client: Any = None,
    use_default_redis: bool = True,
) -> dict[str, Any]:
    """Assemble the complete public read-only live summary with per-section isolation."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)

    watchers = build_watchers_section(
        get_task_metrics_fn=get_task_metrics_fn,
        redis_client=redis_client,
        use_default_redis=use_default_redis,
    )
    latency = build_latency_section(
        redis_client=redis_client,
        use_default_redis=use_default_redis,
        now_epoch=ref.timestamp(),
    )
    source_coverage = await build_source_coverage_section(db)
    daily_card_ratings = await build_daily_card_ratings_section(db, now=ref)

    return {
        "schema_version": LIVE_SUMMARY_SCHEMA,
        "generated_at": ref.isoformat(),
        "cache_ttl_seconds": int(LIVE_SUMMARY_CACHE_TTL_S),
        "watchers": watchers,
        "latency": latency,
        "source_coverage": source_coverage,
        "daily_card_ratings": daily_card_ratings,
    }
