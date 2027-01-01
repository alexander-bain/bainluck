"""Scheduled maintenance and nightly card writer for the daily /guess challenge (#12619, #14482).

- `run_write_guess_daily_cards`: evening PT task (`write_guess_daily_cards`,
  03:00 UTC) writes tomorrow's 15-card set + spares using a model under hard
  call/token/USD ceilings and stages the draft in `GuessDailyEdition`.
- `run_guess_daily_maintenance`: morning PT task (08:05 UTC) keeps historical
  /guess rows permanently (470: A) and freezes today's PT pack. If Call 116
  emergency bank fallback was needed, returns `terminal="failed"` loudly.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.models.models import GuessDailyEdition
from app.tasks.base import get_task_session
from app.utils.fun_pairs import load_owner_great_pairings
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    _is_draft_edition,
    extract_edition_writer_meta,
    get_or_freeze_daily_edition,
    load_daily_schedule,
    load_passed_writer_cards,
    load_site_market_details,
    stage_written_daily_draft,
    stage_written_daily_failure,
    sweep_expired_guess_data,
    today_pt,
)
from app.utils.guess_daily_lead_questions import (
    lead_card_for_writer,
    lead_question_market_ids,
    lead_question_refusal,
    load_daily_lead_questions,
    markets_held_for_other_days,
)
from app.utils.guess_daily_precheck import _freeze_moment_utc
from app.utils.guess_daily_writer import (
    collect_all_played_fingerprints,
    collect_scheduled_main_market_ids_near_day,
    is_candidate_load_statement_timeout,
    load_candidate_markets_for_writer,
    write_guess_daily_day,
)
from app.utils.guess_rodeo_rules import (
    RODEO_MAX_NEW_CARDS_PER_RUN,
    RODEO_MAX_PER_TOPIC,
)
from app.utils.guess_sheet_v3_pairings import DAILY_MAX_TWO_MARKET_CARDS

# 787: A + 789 + Call 321 — protect Dec 18, 20, 22, 24, 26 written main cards across all
# server-written days from Dec 17 through Jan 1 (6-day window picks up nearby written sets).
_TRANSITION_WRITTEN_DAYS = frozenset(
    {
        date(2026, 12, 18),
        date(2026, 12, 20),
        date(2026, 12, 22),
        date(2026, 12, 24),
        date(2026, 12, 26),
    }
)
_TRANSITION_WRITER_START = date(2026, 12, 17)
_TRANSITION_WRITER_END = date(2027, 1, 1)

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - slim test envs without celery

    class SoftTimeLimitExceeded(BaseException):
        """Fallback when celery is not installed."""

logger = logging.getLogger(__name__)

EVENING_WRITER_MAX_RECOVERY_DISPATCHES = 2
EVENING_WRITER_RECOVERY_DELAY_S = 60.0
EVENING_WRITER_RECOVERY_COOLDOWN_S = 1200
EVENING_WRITER_FREEZE_GUARD = timedelta(minutes=35)
_FIRST_PRECHECK_UTC = time(3, 25, tzinfo=timezone.utc)


def _recovery_keys(target_day: date) -> tuple[str, str]:
    day_key = target_day.isoformat()
    return (
        f"guess_daily:writer_recovery_count:{day_key}",
        f"guess_daily:writer_recovery_inflight:{day_key}",
    )


def _clear_evening_recovery_inflight(target_day: date) -> None:
    try:
        from app.tasks.redis_state import get_redis_client

        redis = get_redis_client()
        if redis is not None:
            _, inflight_key = _recovery_keys(target_day)
            redis.delete(inflight_key)
    except Exception as exc:  # noqa: BLE001 — best-effort lock cleanup
        logger.debug("guess_daily recovery inflight clear skipped: %s", type(exc).__name__)


def _reserve_evening_writer_recovery(
    target_day: date,
    *,
    now_utc: datetime,
    trigger: str,
    delay_s: float = EVENING_WRITER_RECOVERY_DELAY_S,
) -> bool:
    """Reserve one bounded in-process evening retry for tomorrow's PT Daily writer run."""
    now = now_utc if now_utc.tzinfo is not None else now_utc.replace(tzinfo=timezone.utc)
    if target_day != today_pt(now) + timedelta(days=1):
        return False
    wait_s = max(0.0, float(delay_s))
    if now + timedelta(seconds=wait_s) >= _freeze_moment_utc(target_day) - EVENING_WRITER_FREEZE_GUARD:
        return False

    count_key, inflight_key = _recovery_keys(target_day)
    redis = None
    acquired = False
    incremented = False
    try:
        from app.tasks.redis_state import get_redis_client

        redis = get_redis_client()
        if redis is None:
            return False
        if int(redis.get(count_key) or 0) >= EVENING_WRITER_MAX_RECOVERY_DISPATCHES:
            return False
        acquired = bool(
            redis.set(
                inflight_key,
                trigger,
                nx=True,
                ex=max(EVENING_WRITER_RECOVERY_COOLDOWN_S, int(wait_s) + 300),
            )
        )
        if not acquired:
            return False
        new_count = int(redis.incr(count_key))
        redis.expire(count_key, 86400)
        incremented = True
        if new_count > EVENING_WRITER_MAX_RECOVERY_DISPATCHES:
            redis.delete(inflight_key)
            return False

        logger.warning(
            "Reserved in-process evening recovery #%d/%d for write_guess_daily_cards (%s PT, trigger=%s, delay=%.1fs)",
            new_count,
            EVENING_WRITER_MAX_RECOVERY_DISPATCHES,
            target_day.isoformat(),
            trigger,
            wait_s,
        )
        return True
    except Exception as exc:  # noqa: BLE001 — fail closed without crashing caller
        if redis is not None:
            try:
                if acquired:
                    redis.delete(inflight_key)
                if incremented:
                    redis.decr(count_key)
            except Exception:  # noqa: BLE001
                pass
        logger.warning(
            "Could not reserve evening recovery for write_guess_daily_cards (%s PT, trigger=%s): %s",
            target_day.isoformat(),
            trigger,
            type(exc).__name__,
        )
        return False


async def _check_existing_daily_readiness(
    db: Any, target_day: date
) -> tuple[bool, str, int, int]:
    """Return ``(ready, reason, cards_written, spares_written)`` if ``target_day`` is already covered."""
    sched_day = (load_daily_schedule().get("days") or {}).get(target_day.isoformat())
    if isinstance(sched_day, Mapping):
        return True, "scheduled_in_code", 15, 0
    if not callable(getattr(db, "scalar", None)):
        return False, "", 0, 0
    try:
        existing = await db.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
        )
    except (OperationalError, ProgrammingError):
        return False, "", 0, 0
    if existing is None:
        return False, "", 0, 0
    pack = existing.pack_json if isinstance(existing.pack_json, Mapping) else {}
    if not _is_draft_edition(existing):
        cards = pack.get("cards")
        return True, "edition_already_frozen", len(cards) if isinstance(cards, Sequence) else 0, 0
    if isinstance(pack.get("draft_day_entry"), Mapping):
        w_meta = pack.get("writer_metrics") if isinstance(pack.get("writer_metrics"), Mapping) else {}
        cards_w = int(w_meta.get("cards_written") or 15)
        spares_w = int(w_meta.get("spares_written") or 0)
        return True, "draft_already_staged", cards_w, spares_w
    return False, "", 0, 0


async def _run_write_guess_daily_cards_once(
    *,
    now: datetime,
    day: date,
    client: Any = None,
    second_look_client: Any = None,
    candidate_load_max_attempts: int = 2,
    candidate_load_retry_delay_s: float = 10.0,
    avoid_main_market_ids: Optional[Sequence[int] | set[int]] = None,
    effective_skip_if_ready: bool = False,
) -> dict[str, Any]:
    """Run one attempt of tomorrow's PT /guess card draft writer."""
    if effective_skip_if_ready:
        async with get_task_session() as db:
            is_ready, ready_reason, cards_w, spares_w = await _check_existing_daily_readiness(db, day)
        if is_ready:
            _clear_evening_recovery_inflight(day)
            logger.info(
                "write_guess_daily_cards skipped for %s PT: %s",
                day.isoformat(),
                ready_reason,
            )
            return {
                "terminal": "complete",
                "reason": ready_reason,
                "target_day": day.isoformat(),
                "skipped": True,
                "cards_written": cards_w,
                "spares_written": spares_w,
                "our_cards_count": 0,
                "plain_restatement_share": 0.0,
                "llm_calls": 0,
                "writer_prompt_tokens": 0,
                "writer_completion_tokens": 0,
                "writer_total_tokens": 0,
                "writer_cost_usd": 0.0,
                "second_look_prompt_tokens": 0,
                "second_look_completion_tokens": 0,
                "second_look_total_tokens": 0,
                "second_look_cost_usd": 0.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
            }

    if client is None:
        from app.services.llm_models import MODELS, resolve_model

        resolved_model = resolve_model("guess_daily_writer", today=now.date())
        if MODELS[resolved_model].provider == "anthropic":
            from app.utils.guess_daily_writer import build_writer_anthropic_client

            try:
                client = build_writer_anthropic_client()
            except Exception as exc:
                logger.warning("Anthropic client unavailable for guess_daily_writer: %s", exc)
                client = None
        else:
            from app.services.llm import _get_client

            client = _get_client()
    if client is None:
        reason = "llm_client_unavailable"
        metrics: dict[str, Any] = {
            "stopped_reason": reason,
            "cards_written": 0,
            "spares_written": 0,
            "our_cards_count": "not measured",
            "plain_restatement_share": "not measured",
            "llm_calls": 0,
            "writer_prompt_tokens": 0,
            "writer_completion_tokens": 0,
            "writer_total_tokens": 0,
            "writer_cost_usd": 0.0,
            "second_look_prompt_tokens": 0,
            "second_look_completion_tokens": 0,
            "second_look_total_tokens": 0,
            "second_look_cost_usd": 0.0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
        }
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s",
            day.isoformat(),
            reason,
        )
        async with get_task_session() as db:
            await stage_written_daily_failure(
                db,
                day,
                reason=reason,
                written_at=now,
                writer_metrics=metrics,
            )
        return {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            **metrics,
        }

    if second_look_client is None and client is not None:
        from app.services.llm_models import MODELS, resolve_model

        sl_model = resolve_model("guess_daily_second_look", today=now.date())
        if MODELS[sl_model].provider == "anthropic":
            from app.utils.guess_daily_writer import build_writer_anthropic_client

            try:
                second_look_client = build_writer_anthropic_client()
            except Exception as exc:
                logger.error("guess_daily_second_look_error unavailable: %s", exc)
                second_look_client = None
        else:
            from app.services.llm import _get_client

            second_look_client = _get_client()
            if second_look_client is None:
                logger.error("guess_daily_second_look_error client unavailable")

    # What this try has passed so far. A try that fails leaves it for the next one.
    passed_cards: dict[str, list[dict[str, Any]]] = {}
    dropped_card_ids: set[str] = set()
    try:
        # Point 5: read candidates & played claims, close DB session, THEN call model.
        reserved_stories = None
        approved_pairs: Optional[frozenset[tuple[int, int]]] = None
        lead_questions = load_daily_lead_questions()
        lead_card = lead_questions.get(day)
        max_attempts = max(1, int(candidate_load_max_attempts))
        for attempt in range(1, max_attempts + 1):
            try:
                async with get_task_session() as db:
                    from app.services.oddly_fun_reservation_reader import read_game_day_reservation

                    played_fps = await collect_all_played_fingerprints(db, day)
                    candidates, market_details = await load_candidate_markets_for_writer(
                        db, reference_time=now, target_day=day, played_fps=played_fps
                    )
                    reserved_stories = await read_game_day_reservation(db, day, now=now)
                    approved_pairs = await load_owner_great_pairings(db)
                    kept_cards = await load_passed_writer_cards(db, day)
                    if lead_card is not None:
                        market_details = {
                            **market_details,
                            **await load_site_market_details(db, sorted(lead_question_market_ids(lead_card))),
                        }
                break
            except Exception as exc:
                if not is_candidate_load_statement_timeout(exc):
                    raise
                if attempt < max_attempts:
                    logger.warning(
                        "write_guess_daily_cards candidate load statement_timeout for %s PT (attempt %d/%d); retrying in %.1fs",
                        day.isoformat(),
                        attempt,
                        max_attempts,
                        candidate_load_retry_delay_s,
                    )
                    if candidate_load_retry_delay_s > 0:
                        await asyncio.sleep(candidate_load_retry_delay_s)
                    continue

                reason = "candidate_load_statement_timeout"
                load_timeout_metrics: dict[str, Any] = {
                    "stopped_reason": reason,
                    "cards_written": 0,
                    "spares_written": 0,
                    "our_cards_count": "not measured",
                    "plain_restatement_share": "not measured",
                    "llm_calls": 0,
                    "writer_prompt_tokens": 0,
                    "writer_completion_tokens": 0,
                    "writer_total_tokens": 0,
                    "writer_cost_usd": 0.0,
                    "second_look_prompt_tokens": 0,
                    "second_look_completion_tokens": 0,
                    "second_look_total_tokens": 0,
                    "second_look_cost_usd": 0.0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                }
                logger.error(
                    "write_guess_daily_cards FAILED for %s PT: reason=%s (after %d attempts)",
                    day.isoformat(),
                    reason,
                    max_attempts,
                )
                try:
                    async with get_task_session() as db:
                        await stage_written_daily_failure(
                            db,
                            day,
                            reason=reason,
                            written_at=now,
                            writer_metrics=load_timeout_metrics,
                        )
                except Exception as stage_exc:
                    logger.warning(
                        "write_guess_daily_cards could not stage failure row for %s PT (%s)",
                        day.isoformat(),
                        type(stage_exc).__name__,
                    )
                return {
                    "terminal": "failed",
                    "reason": reason,
                    "target_day": day.isoformat(),
                    **load_timeout_metrics,
                }

        resolved_avoid_main_market_ids = (
            list(avoid_main_market_ids)
            if avoid_main_market_ids is not None
            else (
                collect_scheduled_main_market_ids_near_day(
                    day,
                    window_days=6,
                    only_days=_TRANSITION_WRITTEN_DAYS,
                )
                if _TRANSITION_WRITER_START <= day <= _TRANSITION_WRITER_END
                else None
            )
        )

        held_market_ids = markets_held_for_other_days(lead_questions, day)
        if held_market_ids:
            candidates = [c for c in candidates if int(c["id"]) not in held_market_ids]
        lead_refusal = None
        if lead_card is not None:
            lead_refusal = lead_question_refusal(
                lead_card,
                day=day,
                market_details=market_details,
                reference_time=now,
                played_fps=played_fps,
            )
            if lead_refusal is not None:
                logger.error(
                    "guess_daily_lead_question refused day=%s reason=%s", day.isoformat(), lead_refusal
                )
                lead_card = None

        day_entry, metrics = await write_guess_daily_day(
            target_day=day,
            candidates=candidates,
            market_details=market_details,
            played_fps=played_fps,
            reference_time=now,
            client=client,
            second_look_client=second_look_client,
            today=now.date(),
            reserved_stories=reserved_stories,
            avoid_main_market_ids=resolved_avoid_main_market_ids,
            approved_pairs=approved_pairs,
            max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS if approved_pairs is not None else None,
            enforce_pairing_groups=approved_pairs is not None,
            require_owner_pair_approval=False,
            lead_card=lead_card_for_writer(lead_card) if lead_card is not None else None,
            kept_cards=kept_cards,
            passed_cards_out=passed_cards,
            dropped_card_ids_out=dropped_card_ids,
        )
        if lead_refusal is not None:
            metrics["lead_question_refused"] = lead_refusal
    except SoftTimeLimitExceeded:
        reason = "soft_time_limit_exceeded"
        timeout_metrics: dict[str, Any] = {
            "stopped_reason": reason,
            "cards_written": 0,
            "spares_written": 0,
            "our_cards_count": "not measured",
            "plain_restatement_share": "not measured",
            "llm_calls": 0,
            "writer_prompt_tokens": 0,
            "writer_completion_tokens": 0,
            "writer_total_tokens": 0,
            "writer_cost_usd": 0.0,
            "second_look_prompt_tokens": 0,
            "second_look_completion_tokens": 0,
            "second_look_total_tokens": 0,
            "second_look_cost_usd": 0.0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
        }
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s",
            day.isoformat(),
            reason,
        )
        async with get_task_session() as db:
            await stage_written_daily_failure(
                db,
                day,
                reason=reason,
                written_at=now,
                writer_metrics=timeout_metrics,
                passed_cards=passed_cards,
                dropped_card_ids=dropped_card_ids,
            )
        return {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            **timeout_metrics,
        }
    if day_entry is None:
        reason = metrics.get("stopped_reason") or "insufficient_valid_cards"
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s metrics=%s",
            day.isoformat(),
            reason,
            metrics,
        )
        async with get_task_session() as db:
            await stage_written_daily_failure(
                db,
                day,
                reason=str(reason),
                written_at=now,
                writer_metrics=metrics,
                passed_cards=passed_cards,
                dropped_card_ids=dropped_card_ids,
            )
        return {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            **metrics,
        }

    async with get_task_session() as db:
        await stage_written_daily_draft(
            db,
            day,
            day_entry,
            written_at=now,
            writer_metrics=metrics,
        )

    return {
        "terminal": "complete",
        "reason": "draft_staged",
        "target_day": day.isoformat(),
        **metrics,
    }


async def run_write_guess_daily_cards(
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    client: Any = None,
    second_look_client: Any = None,
    candidate_load_max_attempts: int = 2,
    candidate_load_retry_delay_s: float = 10.0,
    avoid_main_market_ids: Optional[Sequence[int] | set[int]] = None,
    skip_if_ready: Optional[bool] = None,
    schedule_recovery: Optional[bool] = None,
    recovery_retry_delay_s: float = EVENING_WRITER_RECOVERY_DELAY_S,
) -> dict[str, Any]:
    """Write and stage tomorrow's PT /guess card draft under #14482 (574: A)."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))
    effective_skip_if_ready = (target_day is None) if skip_if_ready is None else bool(skip_if_ready)
    effective_schedule_recovery = (
        (target_day is None) if schedule_recovery is None else bool(schedule_recovery)
    )

    current_now = now
    recovery_attempts_run = 0
    while True:
        res = await _run_write_guess_daily_cards_once(
            now=current_now,
            day=day,
            client=client,
            second_look_client=second_look_client,
            candidate_load_max_attempts=candidate_load_max_attempts,
            candidate_load_retry_delay_s=candidate_load_retry_delay_s,
            avoid_main_market_ids=avoid_main_market_ids,
            effective_skip_if_ready=effective_skip_if_ready,
        )
        if res.get("terminal") == "complete":
            if effective_schedule_recovery:
                _clear_evening_recovery_inflight(day)
            if recovery_attempts_run > 0:
                return {**res, "recovery_attempts": recovery_attempts_run}
            return res

        if not effective_schedule_recovery or res.get("reason") == "soft_time_limit_exceeded":
            return (
                {**res, "recovery_attempts": recovery_attempts_run}
                if effective_schedule_recovery
                else res
            )

        reserved = _reserve_evening_writer_recovery(
            day,
            now_utc=current_now,
            trigger=f"writer_failed:{res.get('reason')}",
            delay_s=recovery_retry_delay_s,
        )
        if not reserved:
            return {**res, "recovery_attempts": recovery_attempts_run}

        try:
            await asyncio.sleep(max(0.0, float(recovery_retry_delay_s)))
        finally:
            _clear_evening_recovery_inflight(day)
        recovery_attempts_run += 1
        if now_utc is None:
            current_now = datetime.now(timezone.utc)


async def run_guess_daily_maintenance(
    *,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Keep historical /guess rows intact (470: A) and freeze today's PT edition."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = today_pt(now)

    async with get_task_session() as db:
        from app.routes.guess_showdown import sweep_expired_showdown_rounds

        swept = await sweep_expired_guess_data(db, today=today)
        edition_frozen = False
        edition_error: Optional[str] = None
        fallback_used = False
        fallback_reason: Optional[str] = None
        try:
            edition = await get_or_freeze_daily_edition(db, today, now_utc=now)
            edition_frozen = True
            meta = extract_edition_writer_meta(edition)
            fallback_used = bool(meta.get("fallback_used"))
            fallback_reason = meta.get("fallback_reason")
        except GuessEditionUnavailableError as exc:
            edition_error = str(exc)
            logger.warning("guess_daily_maintenance could not freeze %s: %s", today, exc)

        showdown_swept = {"deleted_showdown_rounds": 0}
        try:
            showdown_swept = await sweep_expired_showdown_rounds(db, now_utc=now)
        except Exception as exc:
            rollback_fn = getattr(db, "rollback", None)
            if callable(rollback_fn):
                await rollback_fn()
            logger.warning(
                "guess_daily_maintenance showdown sweep failed: %s",
                type(exc).__name__,
            )
        swept = {**swept, **showdown_swept}

    if edition_frozen:
        if fallback_used:
            logger.error(
                "guess_daily_maintenance frozen %s PT from stock cards (reason=%s); game is playable and heartbeat stays green.",
                today.isoformat(),
                fallback_reason or "no_written_draft",
            )
        from app.utils.heartbeat import ping_heartbeat_async

        await ping_heartbeat_async("HEARTBEAT_URL_GUESS_DAILY")

    terminal = "failed" if (not edition_frozen or fallback_used) else "complete"
    reason = edition_error or fallback_reason or "frozen"
    return {
        "terminal": terminal,
        "reason": reason,
        "day_pt": today.isoformat(),
        "edition_frozen": edition_frozen,
        "edition_error": edition_error,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason,
        **swept,
    }


async def run_compute_guess_return_forecast(
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    client: Any = None,
) -> dict[str, Any]:
    """Nightly PT task recording 28d Door G return counts for tomorrow's /guess set (Call 146: no LLM)."""
    from app.utils.guess_return_forecast import run_nightly_return_forecast

    del client  # Call 146: nightly model call stays off.
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))

    async with get_task_session() as db:
        return await run_nightly_return_forecast(
            db,
            target_day=day,
            reference_time=now,
            client=None,
        )


async def run_grade_guess_return_forecast(
    *,
    now_utc: Optional[datetime] = None,
    graded_day: Optional[date] = None,
) -> dict[str, Any]:
    """Morning PT task grading yesterday's /guess return forecasts against plain rate (#14564)."""
    from app.utils.guess_return_forecast import run_morning_return_forecast_grade

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = graded_day or (today_pt(now) - timedelta(days=2))

    async with get_task_session() as db:
        return await run_morning_return_forecast_grade(
            db,
            graded_day=day,
            reference_time=now,
        )


async def run_precheck_tomorrow_guess_daily(
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    file_issues: bool = True,
    enqueue_recovery: Optional[bool] = None,
) -> dict[str, Any]:
    """Check tomorrow during the nightly window, or recheck an explicit PT date."""
    from app.utils.guess_daily_precheck import precheck_tomorrow_daily_pack

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))
    del enqueue_recovery

    # Both UTC beats fall on the target date. At PT midnight the inferred day
    # advances. Skip a late delivery before it can file for the next night (#16900).
    if target_day is None and now < datetime.combine(day, _FIRST_PRECHECK_UTC):
        return {
            "terminal": "skipped",
            "status": "skipped",
            "reason": "precheck_before_window",
        }

    async with get_task_session() as db:
        return await precheck_tomorrow_daily_pack(
            db,
            target_day=day,
            now_utc=now,
            file_issues=file_issues,
        )


async def run_refresh_guess_rodeo_cards(
    *,
    now_utc: Optional[datetime] = None,
    client: Any = None,
    max_per_topic: int = RODEO_MAX_PER_TOPIC,
    max_new_cards: int = RODEO_MAX_NEW_CARDS_PER_RUN,
) -> dict[str, Any]:
    """Refresh Stage 2 Rodeo cards table from open Discover-profiled markets (#14919, 671: A)."""
    from app.services.llm_models import MODELS, resolve_model
    from app.utils.guess_rodeo_bank import refresh_guess_rodeo_cards_bank

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if client is not None:
        resolved_client = client
    else:
        provider = MODELS[resolve_model("guess_rodeo_writer")].provider
        if provider == "anthropic":
            from app.utils.guess_daily_writer import build_writer_anthropic_client

            try:
                resolved_client = build_writer_anthropic_client()
            except Exception as exc:
                logger.warning("Rodeo card writer Anthropic client unavailable: %s", exc)
                resolved_client = None
        else:
            from app.services.llm import _get_client

            resolved_client = _get_client()

    async with get_task_session() as db:
        return await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=resolved_client,
            max_per_topic=max_per_topic,
            max_new_cards=max_new_cards,
        )
