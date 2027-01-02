"""Cached, read-only public live summary builder for /evals and /admin.

Strictly aggregates already-existing production signals with zero secrets, zero
private URLs, zero user identifiers, and per-section fail-closed semantics
(``status: "unavailable"`` — never fabricated zeros) whenever a backing store
read fails or a requested retention window does not exist.

Top-level reader fields (``as_of``, ``watchers``, ``speed``, ``coverage``,
``card_quality``) match the `#17039` frontend reader contract key-for-key; when
a backing source is missing, unavailable, or represents a different population
than the reader card expects, the reader field is ``None`` so `/evals` falls
back honestly instead of labeling static or empty values as ``live``.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, FuturesMarket, GuessCardRating, GuessDailyEdition
from app.utils.guess_daily import extract_edition_writer_meta
from app.utils.latency_stats import parse_sample_member, percentile_or_none

logger = logging.getLogger(__name__)

LIVE_SUMMARY_SCHEMA = "evals-live-summary/v1"
LIVE_SUMMARY_CACHE_TTL_S = 300.0
LIVE_SUMMARY_REDIS_KEY = "evals:live_summary:v1"
LATENCY_WINDOW_1H_S = 3600
LATENCY_WINDOW_24H_S = 86400
LATENCY_WINDOW_7D_S = 604800
LATENCY_SCOPE_LABEL = "retained_samples_across_methods"
LATENCY_SAMPLING_NOTE = (
    "Retained Redis latency samples across HTTP methods; always-sampled paths "
    "carry higher weight than 1-in-10 sampled paths."
)
OVER_2S_THRESHOLD_MS = 2000.0
DAILY_RATINGS_WINDOW_DAYS = 14
PACIFIC_TZ = ZoneInfo("America/Los_Angeles")

#: Exact 12 production site watchers matching frontend/lib/evals/data/watchers-2026-11-06.json.
#: Tuple: (watcher_id, task_name, sentinel_redis_key, cadence_seconds, grace_seconds).
SITE_WATCHERS: tuple[tuple[str, str, Optional[str], int, int], ...] = (
    ("data-quality-watchdog", "data_quality_watchdog", None, 7200, 3600),
    ("matching-reconciliation", "matching_reconciliation", None, 900, 900),
    ("anchor-schedule-sentinel-daily", "anchor_schedule_sentinel", None, 86400, 7200),
    ("flow-sentinel-daily", "flow_sentinel", "bainluck:flow_sentinel:last", 86400, 7200),
    ("grid-sentinel-daily", "grid_sentinel", "bainluck:grid_sentinel:last", 86400, 7200),
    ("grid-register-sentinel-daily", "grid_register_sentinel", "bainluck:grid_register_sentinel:last", 86400, 7200),
    ("tournament-register-sentinel-daily", "tournament_register_sentinel", "bainluck:tournament_register_sentinel:last", 86400, 7200),
    ("horizon-sentinel-daily", "horizon_sentinel", "bainluck:horizon_sentinel:last", 86400, 7200),
    ("settled-concept-sentinel-daily", "settled_concept_sentinel", "bainluck:settled_concept_sentinel:last", 86400, 7200),
    ("typeahead-index-sentinel", "typeahead_index_sentinel", "bainluck:typeahead_index_sentinel:last", 86400, 7200),
    ("board-sentinel-daily", "board_sentinel", "bainluck:board_sentinel:last", 86400, 7200),
    ("schedule-sentinel-daily", "schedule_sentinel", "bainluck:schedule_sentinel:last", 86400, 7200),
)


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_iso_str(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    clean = value.strip()
    if not clean or clean.startswith(("http://", "https://", "postgres://", "postgresql://", "redis://")):
        return None
    return clean[:64]


def _parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _latest_iso_timestamp(*values: Optional[str]) -> Optional[str]:
    best_str: Optional[str] = None
    best_dt: Optional[datetime] = None
    for raw in values:
        clean = _safe_iso_str(raw)
        if not clean:
            continue
        parsed = _parse_iso_utc(clean)
        if parsed is None:
            if best_str is None:
                best_str = clean
            continue
        if best_dt is None or parsed > best_dt:
            best_dt = parsed
            best_str = clean
    return best_str


def _extract_sentinel_timestamp(raw: Any) -> Optional[str]:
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
    now: datetime | None = None,
    get_task_metrics_fn: Callable[[str], Mapping[str, Any]] = _default_get_task_metrics,
    redis_client: Any = None,
    use_default_redis: bool = True,
) -> dict[str, Any]:
    """Read live status and terminal timestamps for all 12 production site watchers.

    Failure and incomplete timestamps advance ``run_at`` whenever they are newer
    than ``last_success_at``. Missing/error/no-data metrics preserve ``None`` for
    failure counters (never fabricating ``0``).
    """
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)

    rc = redis_client
    if rc is None and use_default_redis:
        try:
            rc = _default_get_redis()
        except Exception as exc:
            logger.debug("evals live-summary watchers redis client unavailable: %s", exc)
            rc = None

    entries: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    reporting = 0
    read_errors = 0
    working = 0
    overdue = 0
    stopped = 0
    unknown = 0

    for watcher_id, task_name, sentinel_key, cadence_s, grace_s in SITE_WATCHERS:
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

        metrics_status = (
            str(metrics.get("status") or "").strip().lower()
            if isinstance(metrics, Mapping)
            else ""
        )
        if metrics is None or metrics_status == "error":
            if metrics_status == "error":
                read_errors += 1
            unknown += 1
            entries.append(
                {
                    "id": watcher_id,
                    "task_name": task_name,
                    "health": "unavailable",
                    "execution_health": "unavailable",
                    "issue_verdict": None,
                    "has_issue_evidence": False,
                    "run_at": sentinel_last_run_at,
                    "last_run_at": sentinel_last_run_at,
                    "last_success_at": None,
                    "last_failure_at": None,
                    "last_incomplete_at": None,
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
        last_incomplete_at = _safe_iso_str(metrics.get("last_incomplete_at"))
        last_run_at_raw = _safe_iso_str(metrics.get("last_run_at"))
        run_at = _latest_iso_timestamp(
            last_run_at_raw,
            last_success_at,
            last_failure_at,
            last_incomplete_at,
            sentinel_last_run_at,
        )

        if metrics_status == "no_data" or health == "no_data":
            if run_at is not None:
                reporting += 1
            unknown += 1
            entries.append(
                {
                    "id": watcher_id,
                    "task_name": task_name,
                    "health": "no_data",
                    "execution_health": "no_data",
                    "issue_verdict": None,
                    "has_issue_evidence": False,
                    "run_at": run_at,
                    "last_run_at": run_at,
                    "last_success_at": None,
                    "last_failure_at": None,
                    "last_incomplete_at": last_incomplete_at,
                    "consecutive_failures": None,
                    "failures_24h": None,
                    "sentinel_last_run_at": sentinel_last_run_at,
                }
            )
            continue

        consecutive_failures = _safe_int_or_none(metrics.get("consecutive_failures"))
        failures_24h = _safe_int_or_none(metrics.get("failures_24h"))
        reporting += 1

        parsed_run_at = _parse_iso_utc(run_at)
        parsed_success = _parse_iso_utc(last_success_at)
        parsed_failure = _parse_iso_utc(last_failure_at)
        has_unrecovered_failure = parsed_failure is not None and (
            parsed_success is None or parsed_failure > parsed_success
        )
        is_schedule_overdue = (
            parsed_run_at is not None
            and (ref - parsed_run_at).total_seconds() > float(cadence_s + grace_s)
        )
        # Task execution health ONLY — never fabricate issue-filing verdicts
        # (closed_fixed / red_reporting / red_stopped) without linked issues,
        # closures, or receipt evidence. A historical failure inside the 24h
        # counter does not keep a recovered watcher marked overdue once a newer
        # success resets consecutive_failures to 0 and reports healthy.
        if health == "critical" or (consecutive_failures is not None and consecutive_failures >= 5):
            stopped += 1
            exec_bucket = "stopped"
        elif (
            health == "degraded"
            or (consecutive_failures is not None and consecutive_failures > 0)
            or has_unrecovered_failure
            or is_schedule_overdue
        ):
            overdue += 1
            exec_bucket = "overdue"
        elif health == "healthy":
            working += 1
            exec_bucket = "working"
        else:
            unknown += 1
            exec_bucket = "unknown"

        entries.append(
            {
                "id": watcher_id,
                "task_name": task_name,
                "health": health,
                "execution_health": exec_bucket,
                "issue_verdict": None,
                "has_issue_evidence": False,
                "run_at": run_at,
                "last_run_at": run_at,
                "last_success_at": last_success_at,
                "last_failure_at": last_failure_at,
                "last_incomplete_at": last_incomplete_at,
                "consecutive_failures": consecutive_failures,
                "failures_24h": failures_24h,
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
        "working": working,
        "overdue": overdue,
        "stopped": stopped,
        "unknown": unknown,
        "execution_health": {
            "working": working,
            "overdue": overdue,
            "stopped": stopped,
            "unknown": unknown,
        },
        "items": items,
        "entries": entries,
        "reason": reason,
    }


def _unavailable_latency_window(window_seconds: int, reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "scope": LATENCY_SCOPE_LABEL,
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
    """Summarize retained latency samples across HTTP methods honestly from Redis.

    ``LatencyMiddleware`` trims sorted sets at ``WINDOW_SECONDS = 3600`` (1 hour),
    always-samples selected hot paths while 1-in-10 sampling others, and mixes
    HTTP methods. ``rolling_1h`` reports measured nearest-rank p50/p95/share>2s
    explicitly labeled as retained samples across methods, while ``trailing_24h``
    and ``trailing_7d`` fail closed with ``window_not_retained``.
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
                    "scope": LATENCY_SCOPE_LABEL,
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
        "scope": LATENCY_SCOPE_LABEL,
        "sampling_note": LATENCY_SAMPLING_NOTE,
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


def _classify_edition_source_kind(edition: GuessDailyEdition) -> str:
    """Classify a Daily edition as ``writer`` vs ``scheduled`` matching guess_quality.py."""
    meta = extract_edition_writer_meta(edition)
    pack = edition.pack_json if isinstance(edition.pack_json, Mapping) else {}
    status = str(pack.get("status") or "frozen").strip().lower() if isinstance(pack, Mapping) else "frozen"
    raw_wm = meta.get("writer_metrics")
    if not isinstance(raw_wm, Mapping) and isinstance(pack, Mapping):
        raw_wm = pack.get("writer_metrics")
    writer_metrics: Mapping[str, Any] = raw_wm if isinstance(raw_wm, Mapping) else {}

    fallback_used = bool(meta.get("fallback_used"))
    draft_failed_reason: Optional[str] = None
    if status == "draft" and isinstance(pack, Mapping) and not isinstance(pack.get("draft_day_entry"), Mapping):
        raw_fail = pack.get("writer_failure_reason") or meta.get("writer_failure_reason")
        if isinstance(raw_fail, str) and raw_fail.strip():
            draft_failed_reason = f"writer_failed:{raw_fail.strip()}"
        draft_used = False
    else:
        draft_used = bool(meta.get("draft_used")) or status == "draft"

    if not fallback_used and (draft_used or (writer_metrics and not draft_failed_reason)):
        return "writer"
    return "scheduled"


def _bucket_summary(thumbs_up: int, ratings: int) -> Optional[dict[str, Any]]:
    """Return rate summary for a rated group, or ``None`` when unrated (never 0.0% on 0/0)."""
    if ratings <= 0:
        return None
    thumbs_up_pct = round((thumbs_up / ratings) * 100.0, 1)
    return {
        "thumbs_up_pct": thumbs_up_pct,
        "thumbs_up": thumbs_up,
        "ratings": ratings,
    }


async def build_daily_card_ratings_section(
    db: AsyncSession, *, now: datetime | None = None
) -> dict[str, Any]:
    """Read trailing 14-day Pacific edition Daily card player vote counters.

    Uses ``GuessCardRating`` (never Discover ``RankingGrade`` triage rows) and
    groups by ``writer`` vs ``scheduled`` matching ``frontend/lib/evals/cardQuality.ts``.
    Zero user/account/device data is read or emitted.
    """
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)
    end_day: date = ref.astimezone(PACIFIC_TZ).date()
    start_day: date = end_day - timedelta(days=DAILY_RATINGS_WINDOW_DAYS - 1)

    try:
        rating_rows = (
            await db.execute(
                select(
                    GuessCardRating.day_pt,
                    GuessCardRating.card_id,
                    GuessCardRating.card_up,
                    GuessCardRating.card_down,
                    GuessCardRating.updated_at,
                ).where(
                    GuessCardRating.day_pt >= start_day,
                    GuessCardRating.day_pt <= end_day,
                )
            )
        ).all()
        edition_rows = (
            await db.execute(
                select(GuessDailyEdition).where(
                    GuessDailyEdition.day_pt >= start_day,
                    GuessDailyEdition.day_pt <= end_day,
                )
            )
        ).scalars().all()
    except Exception as exc:
        logger.warning("evals live-summary daily_card_ratings DB read failed: %s", exc)
        return {
            "status": "unavailable",
            "window_days": DAILY_RATINGS_WINDOW_DAYS,
            "start_day_pt": start_day.isoformat(),
            "end_day_pt": end_day.isoformat(),
            "as_of": None,
            "total": None,
            "writer": None,
            "scheduled": None,
            "nights_with_ratings": None,
            "nights": [],
            "reason": "db_unavailable",
        }

    edition_kind_by_day: dict[date, str] = {
        ed.day_pt: _classify_edition_source_kind(ed) for ed in edition_rows
    }

    writer_up = 0
    writer_total = 0
    scheduled_up = 0
    scheduled_total = 0
    nights_map: dict[str, dict[str, Any]] = {}
    latest_updated_at: Optional[datetime] = None

    for day_pt, card_id, card_up_raw, card_down_raw, updated_at in rating_rows:
        if isinstance(card_id, str) and card_id.startswith("srv-"):
            continue
        up = _safe_int(card_up_raw, 0)
        down = _safe_int(card_down_raw, 0)
        card_total = up + down
        if card_total <= 0 or day_pt is None:
            continue

        kind = edition_kind_by_day.get(day_pt, "scheduled")
        if kind == "writer":
            writer_up += up
            writer_total += card_total
        else:
            scheduled_up += up
            scheduled_total += card_total

        day_key = day_pt.isoformat()
        bucket = nights_map.setdefault(
            day_key,
            {"date": day_key, "source_kind": kind, "thumbs_up": 0, "ratings": 0},
        )
        bucket["thumbs_up"] += up
        bucket["ratings"] += card_total

        if updated_at is not None:
            dt = (
                updated_at.replace(tzinfo=timezone.utc)
                if updated_at.tzinfo is None
                else updated_at.astimezone(timezone.utc)
            )
            if latest_updated_at is None or dt > latest_updated_at:
                latest_updated_at = dt

    total = writer_total + scheduled_total
    nights = [
        {
            "date": item["date"],
            "source_kind": item["source_kind"],
            "thumbs_up_pct": round((item["thumbs_up"] / item["ratings"]) * 100.0, 1)
            if item["ratings"] > 0
            else 0.0,
            "thumbs_up": item["thumbs_up"],
            "ratings": item["ratings"],
        }
        for _, item in sorted(nights_map.items(), reverse=True)
    ]

    return {
        "status": "ok" if total > 0 else "no_data",
        "window_days": DAILY_RATINGS_WINDOW_DAYS,
        "start_day_pt": start_day.isoformat(),
        "end_day_pt": end_day.isoformat(),
        "as_of": latest_updated_at.isoformat() if latest_updated_at is not None else None,
        "total": total,
        "writer": _bucket_summary(writer_up, writer_total),
        "scheduled": _bucket_summary(scheduled_up, scheduled_total),
        "nights_with_ratings": len(nights),
        "nights": nights,
        "reason": None if total > 0 else "no_ratings_in_window",
    }


async def build_evals_live_summary(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    get_task_metrics_fn: Callable[[str], Mapping[str, Any]] = _default_get_task_metrics,
    redis_client: Any = None,
    use_default_redis: bool = True,
) -> dict[str, Any]:
    """Assemble the complete public read-only live summary matching `#17039`."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)

    watchers_detail = build_watchers_section(
        now=ref,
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

    watchers_reader = watchers_detail if watchers_detail["reporting"] > 0 else None
    card_quality_reader: Optional[dict[str, Any]] = None
    if daily_card_ratings["status"] == "ok":
        card_quality_reader = {
            "as_of": daily_card_ratings["as_of"] or ref.isoformat(),
            "window_days": daily_card_ratings["window_days"],
            "start_day_pt": daily_card_ratings["start_day_pt"],
            "end_day_pt": daily_card_ratings["end_day_pt"],
            "writer": daily_card_ratings["writer"],
            "scheduled": daily_card_ratings["scheduled"],
        }

    return {
        "schema_version": LIVE_SUMMARY_SCHEMA,
        "as_of": ref.isoformat(),
        "generated_at": ref.isoformat(),
        "cache_ttl_seconds": int(LIVE_SUMMARY_CACHE_TTL_S),
        "section_status": {
            "watchers": watchers_detail["status"],
            "latency": latency["status"],
            "coverage": "unavailable",
            "source_coverage": source_coverage["status"],
            "card_quality": daily_card_ratings["status"],
        },
        # Exact #17039 reader keys (None => reader falls back cleanly, never mislabeled live).
        "watchers": watchers_reader,
        "speed": None,
        "coverage": None,
        "card_quality": card_quality_reader,
        # Detailed per-section diagnostics (always present with explicit status/reason).
        "watchers_detail": watchers_detail,
        "latency": latency,
        "source_coverage": source_coverage,
        "daily_card_ratings": daily_card_ratings,
    }
