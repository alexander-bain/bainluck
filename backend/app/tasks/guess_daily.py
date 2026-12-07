"""Scheduled maintenance and nightly card writer for the daily /guess challenge (#12619, #14482).

- `run_write_guess_daily_cards`: evening PT task (`write_guess_daily_cards`,
  03:00 UTC) writes tomorrow's 15-card set + spares using a model under hard
  call/token/USD ceilings and stages the draft in `GuessDailyEdition`.
- `run_guess_daily_maintenance`: morning PT task (08:05 UTC) keeps historical
  /guess rows permanently (470: A) and freezes today's PT pack. If Call 116
  emergency bank fallback was needed, returns `terminal="failed"` loudly.
"""

from __future__ import annotations

import inspect
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from app.services.llm_models import (
    _UNSET,
    MODELS,
    resolve_model,
    validate_effort_override,
)
from app.tasks.base import get_task_session
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    extract_edition_writer_meta,
    get_or_freeze_daily_edition,
    save_guess_daily_levels_snapshot,
    stage_written_daily_draft,
    stage_written_daily_failure,
    sweep_expired_guess_data,
    today_pt,
)
from app.utils.guess_daily_writer import (
    DEFAULT_WRITER_COMPARISON_LEVELS,
    WRITER_TASK_NAME,
    collect_all_played_fingerprints,
    load_candidate_markets_for_writer,
    normalize_writer_level,
    write_guess_daily_day,
)

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - slim test envs without celery

    class SoftTimeLimitExceeded(BaseException):
        """Fallback when celery is not installed."""

logger = logging.getLogger(__name__)


def _empty_writer_metrics(
    reason: str,
    *,
    writer_model: Optional[str] = None,
    writer_effort: Optional[str] = None,
    elapsed_seconds: float = 0.0,
) -> dict[str, Any]:
    return {
        "writer_model": writer_model,
        "writer_effort": writer_effort,
        "elapsed_seconds": round(max(0.0, elapsed_seconds), 3),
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


def _build_client_for_task(
    task: str,
    *,
    now_date: date,
    model_override: Optional[str] = None,
) -> Any:
    resolved_model = resolve_model(task, today=now_date, model_override=model_override)
    if MODELS[resolved_model].provider == "anthropic":
        from app.utils.guess_daily_writer import build_writer_anthropic_client

        try:
            return build_writer_anthropic_client()
        except Exception as exc:
            if task == "guess_daily_second_look":
                logger.error("guess_daily_second_look_error unavailable: %s", exc)
            else:
                logger.warning("Anthropic client unavailable for %s: %s", task, exc)
            return None
    from app.services.llm import _get_client

    client = _get_client()
    if client is None and task == "guess_daily_second_look":
        logger.error("guess_daily_second_look_error client unavailable")
    return client


async def run_write_guess_daily_cards(
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    client: Any = None,
    second_look_client: Any = None,
    model_override: Optional[str] = None,
    effort_override: Any = _UNSET,
    levels: Optional[Sequence[Any]] = None,
    stage: bool = True,
    persist_levels_row: bool = True,
    scorer: Any = None,
) -> dict[str, Any]:
    """Write tomorrow's PT /guess card draft under #14482 (574: A) and optionally sweep levels (#14971)."""
    if levels is not None:
        return await _execute_writer_levels(
            levels,
            now_utc=now_utc,
            target_day=target_day,
            client=client,
            second_look_client=second_look_client,
            stage_first_level=stage,
            persist_levels_row=persist_levels_row,
            scorer=scorer,
        )

    started_mono = time.monotonic()
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))

    # Validate any requested (model, effort) level upfront before acquiring clients or DB.
    resolved_writer_model = resolve_model(
        WRITER_TASK_NAME, today=now.date(), model_override=model_override
    )
    resolved_writer_effort = (
        MODELS[resolved_writer_model].effort
        if effort_override is _UNSET
        else validate_effort_override(resolved_writer_model, effort_override)
    )

    if client is None:
        client = _build_client_for_task(
            WRITER_TASK_NAME, now_date=now.date(), model_override=model_override
        )
    if client is None:
        reason = "llm_client_unavailable"
        metrics = _empty_writer_metrics(
            reason,
            writer_model=resolved_writer_model,
            writer_effort=resolved_writer_effort,
            elapsed_seconds=time.monotonic() - started_mono,
        )
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s",
            day.isoformat(),
            reason,
        )
        if stage:
            async with get_task_session() as db:
                await stage_written_daily_failure(
                    db,
                    day,
                    reason=reason,
                    written_at=now,
                    writer_metrics=metrics,
                )
        result: dict[str, Any] = {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            "staged": False,
            **metrics,
        }
        if not stage:
            result["day_entry"] = None
        return result

    if second_look_client is None:
        second_look_client = _build_client_for_task(
            "guess_daily_second_look", now_date=now.date()
        )

    try:
        # Point 5: read candidates & played claims, close DB session, THEN call model.
        async with get_task_session() as db:
            played_fps = await collect_all_played_fingerprints(db, day)
            candidates, market_details = await load_candidate_markets_for_writer(
                db, reference_time=now, target_day=day, played_fps=played_fps
            )

        day_entry, metrics = await write_guess_daily_day(
            target_day=day,
            candidates=candidates,
            market_details=market_details,
            played_fps=played_fps,
            reference_time=now,
            client=client,
            second_look_client=second_look_client,
            today=now.date(),
            model_override=model_override,
            effort_override=effort_override,
        )
    except SoftTimeLimitExceeded:
        reason = "soft_time_limit_exceeded"
        timeout_metrics = _empty_writer_metrics(
            reason,
            writer_model=resolved_writer_model,
            writer_effort=resolved_writer_effort,
            elapsed_seconds=time.monotonic() - started_mono,
        )
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s",
            day.isoformat(),
            reason,
        )
        if stage:
            async with get_task_session() as db:
                await stage_written_daily_failure(
                    db,
                    day,
                    reason=reason,
                    written_at=now,
                    writer_metrics=timeout_metrics,
                )
        result = {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            "staged": False,
            **timeout_metrics,
        }
        if not stage:
            result["day_entry"] = None
        return result

    if day_entry is None:
        reason = metrics.get("stopped_reason") or "insufficient_valid_cards"
        logger.error(
            "write_guess_daily_cards FAILED for %s PT: reason=%s metrics=%s",
            day.isoformat(),
            reason,
            metrics,
        )
        if stage:
            async with get_task_session() as db:
                await stage_written_daily_failure(
                    db,
                    day,
                    reason=str(reason),
                    written_at=now,
                    writer_metrics=metrics,
                )
        result = {
            "terminal": "failed",
            "reason": reason,
            "target_day": day.isoformat(),
            "staged": False,
            **metrics,
        }
        if not stage:
            result["day_entry"] = None
        return result

    if stage:
        async with get_task_session() as db:
            await stage_written_daily_draft(
                db,
                day,
                day_entry,
                written_at=now,
                writer_metrics=metrics,
            )

    result = {
        "terminal": "complete",
        "reason": "draft_staged" if stage else "not_staged",
        "target_day": day.isoformat(),
        "staged": stage,
        **metrics,
    }
    if not stage:
        result["day_entry"] = day_entry
    return result


async def _execute_writer_levels(
    levels: Sequence[Any],
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    client: Any = None,
    second_look_client: Any = None,
    second_look_enabled: bool = True,
    stage_first_level: bool = False,
    persist_levels_row: bool = True,
    scorer: Any = None,
) -> dict[str, Any]:
    """Run every ``(model, effort)`` level on one pool & brief, log each set, keep an unserved row, and optionally stage only level 1."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))

    # Validate every level upfront so an unrecorded model refuses before any spend.
    normalized_levels = [normalize_writer_level(item, today=now.date()) for item in levels]
    if not normalized_levels:
        raise ValueError("levels must contain at least one (model, effort) entry")

    client_by_provider: dict[str, Any] = {}
    if client is None:
        for spec in normalized_levels:
            provider = MODELS[spec.model].provider
            if provider not in client_by_provider:
                built = _build_client_for_task(
                    WRITER_TASK_NAME, now_date=now.date(), model_override=spec.model
                )
                if built is None:
                    raise RuntimeError(f"LLM client unavailable for model {spec.model!r}")
                client_by_provider[provider] = built

    if second_look_enabled and second_look_client is None:
        second_look_client = _build_client_for_task("guess_daily_second_look", now_date=now.date())

    async with get_task_session() as db:
        played_fps = await collect_all_played_fingerprints(db, day)
        candidates, market_details = await load_candidate_markets_for_writer(
            db, reference_time=now, target_day=day, played_fps=played_fps
        )

    rows: list[dict[str, Any]] = []
    for spec in normalized_levels:
        provider = MODELS[spec.model].provider
        level_client = client if client is not None else client_by_provider[provider]
        day_entry, metrics = await write_guess_daily_day(
            target_day=day,
            candidates=candidates,
            market_details=market_details,
            played_fps=played_fps,
            reference_time=now,
            client=level_client,
            second_look_client=second_look_client,
            second_look_enabled=second_look_enabled,
            today=now.date(),
            model_override=spec.model,
            effort_override=spec.effort,
            set_name=spec.label,
        )
        terminal = "complete" if day_entry is not None else "failed"
        reason = "not_staged" if day_entry is not None else (metrics.get("stopped_reason") or "insufficient_valid_cards")
        row: dict[str, Any] = {
            "set_name": spec.label,
            "level": spec.label,
            "model": spec.model,
            "effort": spec.effort,
            "terminal": terminal,
            "reason": reason,
            "staged": False,
            "cards_written": metrics.get("cards_written", 0),
            "spares_written": metrics.get("spares_written", 0),
            "estimated_cost_usd": metrics.get("estimated_cost_usd"),
            "writer_cost_usd": metrics.get("writer_cost_usd"),
            "second_look_cost_usd": metrics.get("second_look_cost_usd"),
            "prompt_tokens": metrics.get("prompt_tokens", 0),
            "completion_tokens": metrics.get("completion_tokens", 0),
            "total_tokens": metrics.get("total_tokens", 0),
            "elapsed_seconds": metrics.get("elapsed_seconds", 0.0),
            "metrics": metrics,
            "day_entry": day_entry,
        }
        if scorer is not None and day_entry is not None:
            scored = scorer(
                day_entry=day_entry,
                market_details=market_details,
                played_fps=played_fps,
                target_day=day,
                reference_time=now,
                level=spec,
            )
            if inspect.isawaitable(scored):
                scored = await scored
            row["score"] = scored
        logger.info(
            "guess_daily_levels_set day=%s set=%s model=%s effort=%s terminal=%s cards=%d spares=%d prompt_tokens=%d completion_tokens=%d total_tokens=%d cost_usd=%s seconds=%.3f",
            day.isoformat(),
            spec.label,
            spec.model,
            spec.effort or "none",
            terminal,
            row["cards_written"],
            row["spares_written"],
            row["prompt_tokens"],
            row["completion_tokens"],
            row["total_tokens"],
            f"{row['estimated_cost_usd']:.6f}" if row["estimated_cost_usd"] is not None else "unknown",
            row["elapsed_seconds"],
        )
        rows.append(row)

    levels_persisted = False
    if persist_levels_row:
        snapshot_payload = {
            "target_day": day.isoformat(),
            "generated_at": now.isoformat(),
            "candidate_count": len(candidates),
            "complete": all(r["terminal"] == "complete" for r in rows),
            "served_level": rows[0]["set_name"] if stage_first_level else None,
            "rows": rows,
        }
        async with get_task_session() as db:
            saved_row = await save_guess_daily_levels_snapshot(
                db,
                target_day=day,
                payload=snapshot_payload,
                generated_at=now,
                source="write_guess_daily_cards" if stage_first_level else "run_write_guess_daily_levels",
            )
            levels_persisted = saved_row is not None

    staged = False
    first = rows[0]
    first_metrics = dict(first["metrics"])
    if stage_first_level:
        async with get_task_session() as db:
            if first["day_entry"] is not None:
                await stage_written_daily_draft(
                    db,
                    day,
                    first["day_entry"],
                    written_at=now,
                    writer_metrics=first_metrics,
                )
                staged = True
                first["staged"] = True
                first["reason"] = "draft_staged"
            else:
                await stage_written_daily_failure(
                    db,
                    day,
                    reason=str(first["reason"]),
                    written_at=now,
                    writer_metrics=first_metrics,
                )
                first["reason"] = str(first["reason"])

    return {
        "target_day": day.isoformat(),
        "terminal": first["terminal"],
        "reason": first["reason"],
        "staged": staged,
        "levels_persisted": levels_persisted,
        "candidate_count": len(candidates),
        "rows": rows,
        **first_metrics,
    }


async def run_write_guess_daily_levels(
    levels: Optional[Sequence[Any]] = None,
    *,
    now_utc: Optional[datetime] = None,
    target_day: Optional[date] = None,
    client: Any = None,
    second_look_client: Any = None,
    second_look_enabled: bool = True,
    persist_levels_row: bool = True,
    scorer: Any = None,
) -> dict[str, Any]:
    """Run multiple ``(model, effort)`` writer levels against one shared pool without serving (#14971)."""
    selected_levels = levels if levels is not None else DEFAULT_WRITER_COMPARISON_LEVELS
    return await _execute_writer_levels(
        selected_levels,
        now_utc=now_utc,
        target_day=target_day,
        client=client,
        second_look_client=second_look_client,
        second_look_enabled=second_look_enabled,
        stage_first_level=False,
        persist_levels_row=persist_levels_row,
        scorer=scorer,
    )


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


async def run_refresh_guess_rodeo_cards(
    *,
    now_utc: Optional[datetime] = None,
    client: Any = None,
    max_per_topic: int = 50,
    max_new_cards: int = 40,
) -> dict[str, Any]:
    """Refresh Stage 2 Rodeo cards table from open Discover-profiled markets (#14919, 671: A)."""
    from app.services.llm import _get_client
    from app.utils.guess_rodeo_bank import refresh_guess_rodeo_cards_bank

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    resolved_client = client if client is not None else _get_client()

    async with get_task_session() as db:
        return await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=resolved_client,
            max_per_topic=max_per_topic,
            max_new_cards=max_new_cards,
        )
