"""Attended worker for the frozen #1809 coverage roster."""

from __future__ import annotations

import argparse
import asyncio
import base64
from bisect import bisect_left
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from math import ceil
import os
import sys
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any
from uuid import uuid4

from openai import APITimeoutError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.llm import _get_client
from app.services.llm_models import (
    LEGACY_MODEL,
    MODELS,
    cost_upper_bound_usd,
    resolve_model,
)
from app.services.llm_request import (
    LLMCallRefused,
    LLMBudgetExceeded,
    LLMBudgetUnavailable,
    RedisBudgetLedger,
    _get_ledger,
    complete_chat_detailed,
    daily_budget_micros,
    set_ledger,
)
from app.tasks import enrich_markets as writer
from app.tasks.base import _get_task_engine, get_task_session
from app.tasks.task_checkpoint import release_overlap_lock, try_acquire_overlap_lock

from . import budget, store
from .frozen import (
    BASELINE_COUNT,
    BLOCK_SIZE,
    PILOT_SHA256,
    PROMPT_SHA256,
    ROSTER_SHA256,
    SAMPLE_SIZE,
    SOURCE_SHA256,
    approved_block,
    load_roster,
)

INPUT = text(
    """
    SELECT fm.id, fm.name, fm.source, fm.status, fm.resolution_date,
           COALESCE(fm.llm_sport_category, fm.category, 'other') AS category,
           CAST(fm.market_metadata -> 'discover_llm' AS text) AS profile_json,
           fm.event_id AS linked_game_id, e.commence_time AS linked_start,
           e.commence_time_source AS start_source, league.key AS linked_league,
           home_league.key AS home_team_league, away_league.key AS away_team_league,
           (SELECT json_agg(json_build_object(
                'name', fo.name, 'prob', fo.current_probability,
                'move', fo.probability_change_24h
            ) ORDER BY fo.rank ASC NULLS LAST, fo.id)
            FROM futures_outcomes AS fo WHERE fo.market_id = fm.id) AS outcomes
    FROM futures_markets AS fm
    LEFT JOIN events e ON e.id = fm.event_id
    LEFT JOIN sports league ON league.id = e.sport_id
    LEFT JOIN teams home_team ON home_team.id = e.home_team_id
    LEFT JOIN teams away_team ON away_team.id = e.away_team_id
    LEFT JOIN sports home_league ON home_league.id = home_team.sport_id
    LEFT JOIN sports away_league ON away_league.id = away_team.sport_id
    WHERE fm.id = :market_id
"""
)
OUTPUT_TOKENS = 500
TASK = "cu_v2"
# The approved one-off must stop if the registry moves off this model or its rates.
MODEL = LEGACY_MODEL
RATES = (0.15, 0.60)
MAX_LEFT_OUT = 10
MAX_FAILURE_STREAK = 5
ROSTER_SECONDS = 23 * 60 * 60
HALFWAY_CURSOR = BASELINE_COUNT // 2


class PilotStopped(RuntimeError):
    """A planned or protective stop with no additional requests."""


class RosterTimeLimit(PilotStopped):
    """Wait for already-sent requests once the one-off has reached its time limit."""


class MarketStatementTimeout(PilotStopped):
    """A read or write for this market reached its statement limit."""


class PaidInputChanged(PilotStopped):
    """The saved paid answer belongs to an earlier market prompt."""


class PendingSettlement(PilotStopped):
    """A provider result is held in memory while its journal row is locked."""

    def __init__(self, save: Callable[[], Awaitable[None]]) -> None:
        super().__init__("spend journal lock timed out")
        self.save = save


@dataclass(frozen=True)
class LeftOut:
    reason: str
    newly_left_out: bool = False


class CoverageLedger(RedisBudgetLedger):
    """Treat a failed shared settlement as a stop for this attended run."""

    def __init__(self):
        super().__init__()
        self.adjustment_failed = Event()

    def reserve(self, day, task, micros, cap_micros):
        if self.adjustment_failed.is_set():
            raise LLMBudgetUnavailable(
                "an earlier coverage settlement could not reach the ledger"
            )
        return super().reserve(day, task, micros, cap_micros)

    def adjust(self, day, task, delta):
        try:
            super().adjust(day, task, delta)
        except Exception:
            self.adjustment_failed.set()
            raise


def prompt_hash() -> str:
    return sha256(writer._CU_V2_PROMPT.encode()).hexdigest()


def validate_payload(payload: dict) -> None:
    ids = payload["roster_ids"]
    excluded = payload["excluded_sample_ids"]
    recover = payload.get("recover_failed_ids", [])
    left_out = payload.get("left_out_ids", [])
    retry_once = payload.get("retry_once_ids", [])
    if not (
        payload["manifest_sha256"] == ROSTER_SHA256
        and payload["pilot_sha256"] == PILOT_SHA256
        and payload["model"] == MODEL
        and approved_block(payload["start"], payload["end"], ids)
        and len(recover) <= budget.MAX_IN_FLIGHT
        and set(recover).issubset(ids)
        and isinstance(left_out, list)
        and len(left_out) <= MAX_LEFT_OUT
        and all(type(market) is int and market > 0 for market in left_out)
        and len(left_out) == len(set(left_out))
        and isinstance(retry_once, list)
        and len(retry_once) <= budget.MAX_IN_FLIGHT
        and all(type(market) is int for market in retry_once)
        and set(retry_once).issubset(ids)
        and len(excluded) == len(set(excluded)) == 50
        and bool(payload["sample_seed"])
        and type(payload.get("use_elevated_cap", False)) is bool
    ):
        raise PilotStopped("the frozen coverage roster failed validation")
    if writer.CU_WRITER_REV != store.WRITER_REV or prompt_hash() != PROMPT_SHA256:
        raise PilotStopped(
            "the deployed writer differs from the approved prompt or revision"
        )
    require_approved_source()


def require_approved_source() -> None:
    import app.utils.cu_junk_flags as flags
    import app.utils.cu_event_facts as facts

    modules = {"writer": writer, "junk_flags": flags, "event_facts": facts}
    for name, module in modules.items():
        if (
            sha256(Path(module.__file__).read_bytes()).hexdigest()
            != SOURCE_SHA256[name]
        ):
            raise PilotStopped(f"live {name} source differs from the approved release")


def preflight(payload: dict) -> None:
    model = resolve_model(TASK)
    spec = MODELS[model]
    if model != MODEL or (spec.input_per_m, spec.output_per_m) != RATES:
        raise PilotStopped("the worker model or rates differ from the approved plan")
    shared_cap = daily_budget_micros()
    redis = _get_ledger()._client()
    if not redis.ping():
        raise PilotStopped("the shared spend ledger is unavailable")
    day = datetime.now(timezone.utc).date().isoformat()
    int(redis.get(f"bainluck:llm_budget:{day}") or 0)
    if payload["use_elevated_cap"] and shared_cap != budget.ELEVATED_SHARED_MICROS:
        raise PilotStopped("the shared allowance for the elevated run is unavailable")


async def read_market(
    engine, market_id: int
) -> tuple[dict | None, dict | None, dict | None]:
    async with get_task_session(engine=engine) as db, db.begin():
        await db.execute(text("SET TRANSACTION READ ONLY"))
        row = (
            (await db.execute(INPUT, {"market_id": market_id})).mappings().one_or_none()
        )
        if row is None:
            return None, None, None
        before_image = await store._read_undo(db, market_id)
        attempt = await budget.read_attempt(db, market_id)
        return dict(row), before_image, attempt


def market_prompt(row: dict) -> tuple[str, list[float], dict, dict]:
    outcomes = row["outcomes"] or []
    if isinstance(outcomes, str):
        outcomes = json.loads(outcomes)
    lines = [writer._cu_prompt_outcome(outcome) for outcome in outcomes[:8]]
    source = {
        "name": row["name"] or "",
        "category": row["category"],
        "source": row["source"] or "",
        "resolution_date": (
            row["resolution_date"].isoformat() if row["resolution_date"] else "unknown"
        ),
        "outcomes": "\n".join(lines) if lines else "- unknown",
    }
    prompt = writer._CU_V2_PROMPT.format(
        **source,
        measure_vocabulary=", ".join(sorted(writer.CU_FRAME_MEASURES)),
    )
    event_facts = writer.cu_event_facts(
        row["name"] or "",
        linked_game_id=row.get("linked_game_id"),
        linked_start=row.get("linked_start"),
        start_source=row.get("start_source"),
        **fixture_leagues(row),
    )
    if event_facts:
        prompt += (
            f"\n\nOmit these fields. Bain Luck supplies them: {', '.join(event_facts)}."
        )
    source["option_names"] = [outcome.get("name") for outcome in outcomes]
    source["event_facts"] = event_facts
    probabilities = [
        float(outcome["prob"])
        for outcome in outcomes
        if outcome.get("prob") is not None
    ]
    return prompt, probabilities, source, event_facts


def fixture_leagues(row: dict) -> dict:
    return {
        key: row.get(key)
        for key in ("linked_league", "home_team_league", "away_team_league")
    }


async def journal_write(engine, journal_lock, operation, **kwargs):
    # Four provider calls can overlap. The local worker has only one spend row.
    async with journal_lock:
        for number in range(3):
            try:
                async with get_task_session(engine=engine) as db:
                    return await operation(db, **kwargs)
            except (DBAPIError, budget.CoverageJournalWriteError) as error:
                if isinstance(error, DBAPIError) and not (
                    error.connection_invalidated
                    or getattr(error.orig, "sqlstate", None)
                    in {"55P03", "57014", "40P01", "40001"}
                ):
                    raise
                if number == 2:
                    raise
                await asyncio.sleep(0.05 * (number + 1))


async def request_profile(
    engine,
    client,
    payload,
    market_id,
    prompt,
    previous,
    journal_lock,
    *,
    stop_at: float | None = None,
) -> str:
    model = payload["model"]
    digest = sha256(prompt.encode()).hexdigest()
    last_pass = "last_pass_ids" in payload
    saved = previous.get("content") if previous is not None else None
    replace_unreadable = False
    replace_stale = (
        last_pass
        and previous is not None
        and budget.paid_timeout_answer_is_stale(
            previous, model=model, prompt_sha256=digest
        )
    )
    if (
        last_pass
        and market_id == budget.UNREADABLE_ANSWER_MARKET
        and saved is not None
        and not previous.get("last_pass")
    ):
        try:
            writer._json_from_llm_response(saved)
        except ValueError:
            replace_unreadable = True
    if (
        previous is not None
        and not (replace_unreadable or replace_stale)
        and (
            (last_pass and saved is not None)
            or (not last_pass and previous["status"] == "charged")
        )
    ):
        if previous["prompt_sha256"] != digest or previous["model"] != model:
            raise PaidInputChanged(f"input changed after a paid call for {market_id}")
        return saved
    if stop_at is not None and monotonic() >= stop_at:
        raise RosterTimeLimit("23-hour time limit")
    messages = [{"role": "user", "content": prompt}]
    today = datetime.now(timezone.utc).date()
    if resolve_model(TASK, today=today) != model:
        raise PilotStopped("the resolved CU model differs from the pinned model")
    reservation = budget.Reservation(
        market_id,
        today.isoformat(),
        model,
        digest,
        ceil(cost_upper_bound_usd(model, messages, OUTPUT_TOKENS) * 1_000_000),
        unanswered_requests=budget.unanswered_requests(previous),
    )
    await journal_write(
        engine,
        journal_lock,
        budget.reserve,
        manifest_sha256=payload["manifest_sha256"],
        reservation=reservation,
        shared_daily_micros=daily_budget_micros(),
        use_elevated_cap=payload.get("use_elevated_cap", False),
        last_pass=last_pass,
        replace_unreadable=replace_unreadable,
    )

    async def settle(
        actual, content=None, *, refused=False, provider_id=None, timed_out=False
    ):
        return await journal_write(
            engine,
            journal_lock,
            budget.settle,
            manifest_sha256=payload["manifest_sha256"],
            reservation=reservation,
            actual_micros=actual,
            content=content,
            refused=refused,
            provider_response_id=provider_id,
            timed_out=timed_out,
            last_pass=last_pass,
        )

    async def persist_settlement(
        actual,
        content,
        *,
        provider_id=None,
        response_model=None,
        timed_out=False,
        refused=False,
    ) -> None:
        async def save() -> None:
            totals = await settle(
                actual,
                content,
                provider_id=provider_id,
                timed_out=timed_out,
                refused=refused,
            )
            if refused:
                return
            if (not timed_out and response_model != model) or totals["uncertain"]:
                raise PilotStopped(f"unreconciled spend at {market_id}")
            ledger = _get_ledger()
            if isinstance(ledger, CoverageLedger) and ledger.adjustment_failed.is_set():
                raise PilotStopped(
                    "shared spend ledger became unavailable during settlement"
                )

        try:
            await save()
        except DBAPIError as error:
            if not is_lock_timeout(error):
                raise
            raise PendingSettlement(save) from error

    if stop_at is not None and monotonic() >= stop_at:
        await persist_settlement(0, None, refused=True)
        raise RosterTimeLimit("23-hour time limit")

    try:
        result = await asyncio.to_thread(
            complete_chat_detailed,
            TASK,
            client,
            messages=messages,
            max_output_tokens=OUTPUT_TOKENS,
            temperature=0.1,
            max_retries=0,
            today=today,
            response_format={"type": "json_object"},
        )
    except LLMCallRefused as error:
        # The standard request ledger refused before send.
        await persist_settlement(0, None, refused=True)
        if isinstance(error, LLMBudgetExceeded):
            raise budget.CoverageBudgetStopped(
                "shared daily budget exhausted"
            ) from error
        raise PilotStopped(
            f"request refused for {market_id}: {type(error).__name__}"
        ) from error
    except APITimeoutError:
        await persist_settlement(None, None, timed_out=True)
        raise
    except BaseException:
        await settle(None)
        raise

    billed = None if result.cost_usd is None else ceil(result.cost_usd * 1_000_000)
    choices = result.response.choices
    content = (choices[0].message.content or "{}") if choices else "{}"
    await persist_settlement(
        billed,
        content,
        provider_id=getattr(result.response, "id", None),
        response_model=result.model,
    )
    return content


async def build_profile(
    engine,
    row: dict,
    content: str,
    probabilities: list[float],
    model: str,
    source: dict,
    event_facts: dict,
) -> dict:
    raw = writer._json_from_llm_response(content)
    slot_drops: dict[str, str] = {}
    frame, drop = writer.sanitize_cu_frame(
        raw.get("frame"),
        title=row["name"] or "",
        slot_drops=slot_drops,
        settles_on=row["resolution_date"],
    )
    mentions = writer.clean_entity_mentions(raw.get("entities"))
    async with get_task_session(engine=engine) as db, db.begin():
        await db.execute(text("SET TRANSACTION READ ONLY"))
        resolved = await writer._resolve_entity_refs(
            db,
            [mention["name"] for mention in mentions],
            mention_types={mention["name"]: mention["type"] for mention in mentions},
        )
    subjects, subject_ref, subject_id, subject_resolved = writer.ground_subjects(
        mentions, resolved
    )
    return {
        "schema_version": writer.CU_V2_SCHEMA_VERSION,
        "writer_rev": writer.CU_WRITER_REV,
        "model": model,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "topic": raw.get("topic"),
        "subtopic": raw.get("subtopic"),
        "entities": raw.get("entities", []),
        "geography": writer.cu_model_geography(
            raw.get("geography"), **fixture_leagues(row)
        ),
        "story_key": raw.get("story_key"),
        "series_key": writer._cu_series_key(raw.get("series_key")),
        "temporal_class": raw.get("temporal"),
        "event_date": writer.cu_unlinked_event_date(
            raw.get("event_date"), row["resolution_date"]
        ),
        "recurrence": raw.get("recurrence"),
        "stakes": raw.get("stakes"),
        "breadth": raw.get("breadth"),
        "oddity": raw.get("oddity"),
        "arc": raw.get("arc"),
        "hook_facts": raw.get("hook_facts", []),
        "junk_flags": writer.cu_junk_flags(
            source["option_names"], raw.get("junk_flags")
        ),
        "confidence": raw.get("confidence"),
        "liveness": writer._compute_liveness(probabilities, row["status"]),
        "frame": frame,
        "frame_drop_reason": drop,
        "frame_slot_drops": slot_drops,
        "subjects": subjects,
        "subject_ref": subject_ref,
        "subject_entity_id": subject_id,
        "subject_resolved": subject_resolved,
    } | event_facts


def sample_rank(seed: str, market_id: int) -> str:
    return sha256(f"{seed}:{market_id}".encode()).hexdigest()


def is_lock_timeout(error: DBAPIError) -> bool:
    return getattr(error.orig, "sqlstate", None) == "55P03"


async def leave_out(
    engine, journal_lock, payload, market_id: int, reason: str
) -> LeftOut:
    saved, newly_left_out = await journal_write(
        engine,
        journal_lock,
        budget.record_left_out,
        market_id=market_id,
        reason=reason,
        launch_id=payload["launch_id"],
        last_pass="last_pass_ids" in payload,
    )
    return LeftOut(saved, newly_left_out)


async def process_market(
    engine,
    client,
    payload,
    market_id: int,
    journal_lock,
    examples: list,
    stop_at: float | None = None,
) -> str | LeftOut:
    try:
        row, before_image, attempt = await read_market(engine, market_id)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "57014":
            raise MarketStatementTimeout("market read statement timed out") from error
        raise
    last_pass = "last_pass_ids" in payload
    if before_image is None and attempt is not None and attempt["status"] == "left_out":
        reason = attempt["left_out_reason"]
        if (
            not last_pass
            or attempt.get("last_pass_left_out")
            or (
                not reason.endswith("timed out")
                and market_id != budget.UNREADABLE_ANSWER_MARKET
            )
        ):
            return LeftOut(reason)
    if row is None or row["status"] != "open":
        return "market_left_cohort"
    if before_image is not None:
        if store.profile_hash(row["profile_json"]) != before_image["written_sha256"]:
            return "later_writer"
        return "already_written"
    if not last_pass and budget.unanswered_requests(attempt) >= 2:
        return await leave_out(
            engine, journal_lock, payload, market_id, "model retry timed out"
        )
    prompt, probabilities, source, event_facts = market_prompt(row)
    content = await request_profile(
        engine,
        client,
        payload,
        market_id,
        prompt,
        attempt,
        journal_lock,
        stop_at=stop_at,
    )
    if last_pass:
        try:
            writer._json_from_llm_response(content)
        except ValueError:
            return await leave_out(
                engine,
                journal_lock,
                payload,
                market_id,
                "paid answer could not be read as JSON",
            )
    profile = await build_profile(
        engine, row, content, probabilities, payload["model"], source, event_facts
    )
    cutoff = payload["sample_cutoff"]
    sample_candidate = market_id not in payload["excluded_sample_ids"] and (
        cutoff is None or sample_rank(payload["sample_seed"], market_id) <= cutoff
    )
    try:
        async with get_task_session(engine=engine) as db:
            result = await store.write_profile(
                db,
                market_id,
                expected_source=row["source"],
                expected_title=row["name"],
                expected_profile_json=row["profile_json"],
                profile=profile,
                pilot_source=source if sample_candidate else None,
            )
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "57014":
            raise MarketStatementTimeout("market write statement timed out") from error
        raise
    if result == "input_changed":
        raise PaidInputChanged(f"input changed after a paid call for {market_id}")
    if result == "written" and len(examples) < 3:
        examples.append(
            {
                "id": market_id,
                "title": str(row["name"] or "")[:220],
                "topic": str(profile.get("topic") or "")[:80],
                "subtopic": str(profile.get("subtopic") or "")[:80],
                "date": profile.get("event_date"),
            }
        )
    return result


async def process_with_retry(
    engine,
    client,
    payload,
    market_id: int,
    journal_lock,
    examples,
    stop_at: float | None = None,
) -> str | LeftOut:
    if market_id in payload.get("left_out_ids", ()):
        return LeftOut("previously left out")
    pending = None
    attempts = (
        1
        if "last_pass_ids" in payload or market_id in payload.get("retry_once_ids", ())
        else 2
    )
    for number in range(attempts):
        try:
            if pending is not None:
                await pending()
                pending = None
            if stop_at is not None and monotonic() >= stop_at:
                raise RosterTimeLimit("23-hour time limit")
            return await process_market(
                engine, client, payload, market_id, journal_lock, examples, stop_at
            )
        except APITimeoutError:
            reason = "model API timed out"
        except (PaidInputChanged, PendingSettlement, MarketStatementTimeout) as error:
            reason = str(error)
            if isinstance(error, PendingSettlement):
                pending = error.save
        except DBAPIError as error:
            if not is_lock_timeout(error):
                raise
            reason = (
                "spend journal lock timed out"
                if pending
                else "PostgreSQL lock timed out"
            )
        if number + 1 < attempts:
            await asyncio.sleep(0.05)

    # Keep accounting for an answer even when its market is left out.
    if pending is not None:
        await pending()
    return await leave_out(engine, journal_lock, payload, market_id, reason)


async def run_chunk(
    payload: dict,
    engine,
    client,
    *,
    stop_at: float | None = None,
    initial_failure_streak: int = 0,
    initial_new_left_out_count: int = 0,
    launch_id: str | None = None,
    report_progress: bool = True,
) -> dict[str, Any]:
    payload = payload | {"launch_id": launch_id or uuid4().hex}
    manifest = payload["manifest_sha256"]
    if payload.get("recover_failed_ids"):
        async with get_task_session(engine=engine) as db:
            await budget.recover_stopped_attempts(
                db,
                manifest_sha256=manifest,
                market_ids=payload["recover_failed_ids"],
            )
    async with get_task_session(engine=engine) as db:
        await budget.initialize(
            db,
            manifest_sha256=manifest,
            model=payload["model"],
            pilot_sha256=payload["pilot_sha256"],
        )
    counts: Counter[str] = Counter()
    completed = []
    failures = []
    left_out = []
    new_left_out_count = initial_new_left_out_count
    consecutive_failures = initial_failure_streak
    examples = []
    ids = payload["roster_ids"]
    first, end = payload["start"], payload["end"]
    block_start = first // BLOCK_SIZE * BLOCK_SIZE
    selected = set(payload["last_pass_ids"]) if "last_pass_ids" in payload else None
    jobs = [
        (index, market_id)
        for index, market_id in enumerate(
            ids[first - block_start : end - block_start], first
        )
        if selected is None or market_id in selected
    ]
    offset = 0
    next_index = jobs[0][0] if jobs else end
    pause = None
    journal_lock = asyncio.Lock()
    deadline = monotonic() + 1_800 if stop_at is None else stop_at
    time_pause = "worker chunk time limit" if stop_at is None else "23-hour time limit"
    while offset < len(jobs) and pause is None:
        if monotonic() >= deadline:
            pause = time_pause
            break
        if new_left_out_count >= MAX_LEFT_OUT:
            pause = "ten markets left out"
            break
        start = next_index
        batch_size = min(
            budget.MAX_IN_FLIGHT,
            MAX_FAILURE_STREAK - consecutive_failures,
            MAX_LEFT_OUT - new_left_out_count,
        )
        batch = [market_id for _, market_id in jobs[offset : offset + batch_size]]
        results = await asyncio.gather(
            *(
                process_with_retry(
                    engine, client, payload, mid, journal_lock, examples, stop_at
                )
                for mid in batch
            ),
            return_exceptions=True,
        )
        for mid, result in zip(batch, results, strict=True):
            if isinstance(result, RosterTimeLimit):
                pause = str(result)
                continue
            if isinstance(result, budget.CoverageBudgetStopped) and str(result) in {
                "coverage daily budget exhausted",
                "shared daily budget exhausted",
                "coverage run budget exhausted",
            }:
                pause = str(result)
                continue
            if isinstance(result, BaseException):
                failure = {"id": mid, "error": type(result).__name__}
                if isinstance(result, (PilotStopped, budget.CoverageBudgetStopped)):
                    failure["reason"] = str(result)
                if isinstance(result, DBAPIError):
                    failure["sqlstate"] = getattr(result.orig, "sqlstate", None)
                failures.append(failure)
            else:
                if isinstance(result, LeftOut):
                    left_out.append({"id": mid, "reason": result.reason})
                    new_left_out_count += int(result.newly_left_out)
                    consecutive_failures += 1
                    result = "left_out"
                else:
                    consecutive_failures = 0
                counts[result] += 1
                completed.append([mid, result])
        if failures or pause:
            break
        offset += len(batch)
        next_index = jobs[offset][0] if offset < len(jobs) else end
        if consecutive_failures >= MAX_FAILURE_STREAK:
            pause = "five consecutive market failures"
        elif new_left_out_count >= MAX_LEFT_OUT:
            pause = "ten markets left out"
        if report_progress and (start == first or next_index % 100 == 0):
            print(
                "COVERAGE_PROGRESS",
                json.dumps({"cursor": next_index, "counts": dict(counts)}),
                flush=True,
            )

    async with get_task_session(engine=engine) as db:
        snapshot = await budget._load(db, budget.BUDGET_ID)
        if snapshot is None:
            raise PilotStopped("coverage spend ledger missing at stop")
        totals = snapshot.payload
    spent = totals["spent_micros"] / 1_000_000
    held = totals["held_micros"] / 1_000_000
    return {
        "next_index": next_index,
        "completed": completed,
        "pause": pause,
        "counts": dict(counts),
        "failures": failures,
        "left_out": left_out,
        "new_left_out_count": new_left_out_count,
        "consecutive_failures": consecutive_failures,
        "actual_usd": spent,
        "held_usd": held,
        "retained_usd": totals.get("retained_micros", 0) / 1_000_000,
        "reserved_unreconciled_usd": held - spent,
        "in_flight": totals["in_flight"],
        "uncertain": totals["uncertain"],
        "per_utc_day_micros": totals["days"],
        "manifest_sha256": manifest,
        "pilot_sha256": payload["pilot_sha256"],
        "changed_timestamps": 0,
        "changed_story_keys": 0,
        "examples": examples,
    }


def emit(kind: str, data: dict) -> None:
    print("CU1809_" + kind, json.dumps(data, ensure_ascii=True), flush=True)


def roster_block(
    roster: dict, start: int, left_out_ids: list[int], sample_cutoff: str | None
) -> dict:
    block_start = start // BLOCK_SIZE * BLOCK_SIZE
    block_end = min(block_start + BLOCK_SIZE, BASELINE_COUNT)
    end = HALFWAY_CURSOR if start < HALFWAY_CURSOR < block_end else block_end
    return {
        "manifest_sha256": ROSTER_SHA256,
        "pilot_sha256": PILOT_SHA256,
        "model": MODEL,
        "roster_ids": roster["roster_ids"][block_start:block_end],
        "start": start,
        "end": end,
        "sample_seed": roster["sample_seed"],
        "excluded_sample_ids": roster["excluded_sample_ids"],
        "sample_cutoff": sample_cutoff,
        "left_out_ids": left_out_ids,
        "retry_once_ids": (
            roster["failed_ids_at_resume"] if start == roster["resume_cursor"] else []
        ),
        "use_elevated_cap": True,
    }


def emit_rows(completed: list, *, offset: int = 0) -> None:
    for index in range(0, len(completed), 100):
        emit(
            "WRITER_ROWS",
            {"start": offset + index, "rows": completed[index : index + 100]},
        )


async def run_roster(
    payload: dict,
    roster: dict,
    engine,
    client,
    *,
    stop_at: float,
    verify_lock: Callable[[], Awaitable[bool]],
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    rows_reported = 0
    left_out = {}
    explicit_left_out_ids = payload["left_out_ids"]
    left_out_ids = set(explicit_left_out_ids)
    launch_id = uuid4().hex
    new_left_out_count = 0
    last_pass_ids = payload.get("last_pass_ids")
    selected_positions = []
    if last_pass_ids is not None:
        selected = set(last_pass_ids)
        selected_positions = [
            index
            for index, market_id in enumerate(roster["roster_ids"])
            if market_id in selected
        ]
    sample = {
        sample_rank(payload["sample_seed"], mid)
        for mid in roster["sample_ids_at_resume"]
    }
    excluded = set(roster["excluded_sample_ids"])
    failure_streak = 0
    examples = []
    while True:
        validate_payload(payload)
        result = await run_chunk(
            payload,
            engine,
            client,
            stop_at=stop_at,
            initial_failure_streak=failure_streak,
            initial_new_left_out_count=new_left_out_count,
            launch_id=launch_id,
            report_progress=False,
        )
        new_left_out_count = result["new_left_out_count"]
        completed = result.pop("completed")
        emit_rows(completed, offset=rows_reported)
        rows_reported += len(completed)
        counts.update(result["counts"])
        for row in result["left_out"]:
            left_out.setdefault(row["id"], row)
            left_out_ids.add(row["id"])
        examples.extend(result["examples"][: 3 - len(examples)])
        cursor = result["next_index"]
        if cursor == payload["end"] and (
            cursor % BLOCK_SIZE == 0 or cursor == HALFWAY_CURSOR
        ):
            print(
                "COVERAGE_PROGRESS",
                json.dumps(
                    {
                        "cursor": cursor,
                        "counts": dict(counts),
                        "all_in_usd": round(
                            result["actual_usd"]
                            + budget.PRIOR_SPEND_MICROS / 1_000_000,
                            6,
                        ),
                        "in_flight": result["in_flight"],
                        "uncertain": result["uncertain"],
                        "left_out_ids": sorted(left_out_ids),
                        "left_out": list(left_out.values()),
                    }
                ),
                flush=True,
            )
        if (
            result["pause"]
            or result["failures"]
            or result["uncertain"]
            or result["in_flight"]
            or cursor == BASELINE_COUNT
        ):
            break
        if cursor != payload["end"]:
            raise PilotStopped("coverage block stopped without an exit reason")
        if last_pass_ids is not None:
            next_selected = bisect_left(selected_positions, cursor)
            if next_selected == len(selected_positions):
                break
            cursor = selected_positions[next_selected]
        if monotonic() >= stop_at:
            result["pause"] = "23-hour time limit"
            break
        if not await verify_lock():
            result["pause"] = "coverage worker lock connection changed"
            break
        sample.update(
            sample_rank(payload["sample_seed"], mid)
            for mid, status in completed
            if mid not in excluded
            and status in {"written", "already_written", "later_writer"}
        )
        sample = set(sorted(sample)[:SAMPLE_SIZE])
        cutoff = max(sample) if len(sample) == SAMPLE_SIZE else None
        failure_streak = result["consecutive_failures"]
        payload = roster_block(roster, cursor, explicit_left_out_ids, cutoff)
        if last_pass_ids is not None:
            payload["last_pass_ids"] = last_pass_ids

    return result | {
        "counts": dict(counts),
        "left_out": list(left_out.values()),
        "left_out_ids": sorted(left_out_ids),
        "examples": examples,
        "rows_reported": rows_reported,
    }


def parse_launch(argv: list[str], packed_chunk: str | None) -> tuple[dict, dict | None]:
    if packed_chunk is not None:
        if argv:
            raise PilotStopped("select one coverage launch format")
        raw = gzip.decompress(base64.b64decode(packed_chunk, validate=True))
        payload = json.loads(raw)
        if "last_pass_ids" in payload:
            raise PilotStopped("the last pass needs the roster ID arguments")
        return payload, None

    parser = argparse.ArgumentParser(description="Run the frozen #1809 coverage roster")
    launch = parser.add_mutually_exclusive_group(required=True)
    launch.add_argument("--start", type=int, help="next roster cursor")
    launch.add_argument(
        "--market-ids", type=int, nargs="+", help="roster IDs for the last pass"
    )
    parser.add_argument(
        "--left-out",
        type=int,
        nargs="*",
        default=[],
        help="market IDs already left out",
    )
    args = parser.parse_args(argv)
    roster = load_roster()
    if args.market_ids is not None:
        selected = set(args.market_ids)
        if (
            args.left_out
            or len(selected) != len(args.market_ids)
            or not selected.issubset(roster["roster_ids"])
        ):
            parser.error("select distinct roster IDs without a leave-out list")
        args.start = next(
            index
            for index, market_id in enumerate(roster["roster_ids"])
            if market_id in selected
        )
    if not 0 <= args.start < BASELINE_COUNT:
        parser.error("the start cursor must be inside the frozen roster")
    if (
        len(args.left_out) > MAX_LEFT_OUT
        or len(args.left_out) != len(set(args.left_out))
        or not set(args.left_out).issubset(roster["roster_ids"])
    ):
        parser.error(
            "left-out market IDs must be distinct members of the frozen roster"
        )
    cutoff = max(
        sample_rank(roster["sample_seed"], mid)
        for mid in roster["sample_ids_at_resume"]
    )
    payload = roster_block(roster, args.start, args.left_out, cutoff)
    if args.market_ids is not None:
        payload["last_pass_ids"] = args.market_ids
    return payload, roster


async def main(payload: dict, *, roster: dict | None = None) -> None:
    started = monotonic()
    if not os.getenv("DYNO", "").startswith("run.") or os.getenv("HEAVY_APP") != "1":
        raise PilotStopped("coverage writes need a heavy worker one-off")
    validate_payload(payload)
    set_ledger(CoverageLedger())
    preflight(payload)
    client = _get_client()
    if client is None:
        raise PilotStopped("the worker has no configured completion client")
    engine = _get_task_engine(statement_timeout_ms=5_000, lock_timeout_ms=250)
    try:
        async with (
            engine.connect() as connection,
            AsyncSession(bind=connection) as session,
        ):
            if not await try_acquire_overlap_lock(session, store.RUN_ID):
                raise PilotStopped("another coverage chunk owns the run lock")
            try:
                locked_backend = (
                    await session.scalar(text("SELECT pg_backend_pid()"))
                    if roster is not None
                    else None
                )
                await session.commit()

                async def verify_lock() -> bool:
                    try:
                        current_backend = await session.scalar(
                            text("SELECT pg_backend_pid()")
                        )
                        await session.commit()
                    except DBAPIError:
                        return False
                    return current_backend == locked_backend

                emit(
                    "WRITER_START",
                    {
                        "commit": os.getenv("GIT_COMMIT")
                        or os.getenv("HEROKU_SLUG_COMMIT"),
                        "start": payload["start"],
                        "end": payload["end"] if roster is None else BASELINE_COUNT,
                        "selected_markets": len(payload.get("last_pass_ids", ())),
                        "manifest_sha256": ROSTER_SHA256,
                        "model": MODEL,
                    },
                )
                if roster is None:
                    result = await run_chunk(payload, engine, client)
                else:
                    result = await run_roster(
                        payload,
                        roster,
                        engine,
                        client,
                        stop_at=started + ROSTER_SECONDS,
                        verify_lock=verify_lock,
                    )
            finally:
                await release_overlap_lock(session, store.RUN_ID)
        if roster is None:
            completed = result.pop("completed")
            emit_rows(completed)
            result["rows_reported"] = len(completed)
        emit(
            "WRITER_STOP",
            result
            | {
                "active_seconds": round(monotonic() - started, 2),
            },
        )
        if result["failures"] or result["uncertain"] or result["in_flight"]:
            raise SystemExit(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        payload, roster = parse_launch(
            sys.argv[1:], os.environ.pop("CU1809_CHUNK", None)
        )
        asyncio.run(main(payload, roster=roster))
    except PilotStopped as error:
        print("CU1809_WRITER_REASON", str(error), flush=True)
        raise SystemExit(1) from None
    except Exception as error:
        print("CU1809_WRITER_ABORT", type(error).__name__, flush=True)
        raise SystemExit(1) from None
