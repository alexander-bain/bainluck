"""Lock-coordinated two-day spoiler check & tomorrow story reservation (#15245 Child C).

Coordinates morning reminder mail selection with tomorrow's /guess game day under
the exact same per-day Postgres transaction advisory lock (``_EDITION_LOCK_NS`` +
``YYYYMMDD``) used by ``get_or_freeze_daily_edition`` and ``stage_written_daily_draft``.
Persists only the small public story set in ``durable_state_snapshots`` via CAS
(zero new DB tables or migrations).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot_in_txn,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope
from app.utils.oddly_fun_spoiler_guard import (
    GAME_DAY_RESERVATION_IDENTITY_PREFIX,
    GAME_DAY_RESERVATION_MAX_AGE_S,
    GAME_DAY_RESERVATION_SCHEMA_VERSION,
    GameDayClueSet,
    PublicStoryReservation,
    build_reservation_from_candidates,
    build_two_day_clue_set,
    check_candidate_against_clues,
    scan_email_artifacts,
)

logger = logging.getLogger(__name__)


def reservation_identity(target_day: date | str) -> str:
    """Canonical `durable_state_snapshots.identity` for one game day's mail reservation."""
    day_str = target_day.isoformat() if isinstance(target_day, date) else str(target_day).strip()
    return f"{GAME_DAY_RESERVATION_IDENTITY_PREFIX}{day_str}"


async def read_game_day_reservation_with_generation(
    db: AsyncSession,
    target_day: date | str,
    *,
    now: datetime | None = None,
) -> tuple[PublicStoryReservation | None, int | None]:
    """Read a game day's reserved public stories plus current snapshot generation."""
    identity = reservation_identity(target_day)
    try:
        read = await read_snapshot(
            db,
            identity,
            expected_version=GAME_DAY_RESERVATION_SCHEMA_VERSION,
            max_age_s=GAME_DAY_RESERVATION_MAX_AGE_S,
            now=now,
        )
    except (OperationalError, ProgrammingError):
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        return None, None
    if read.missing or not read.ok or read.envelope is None:
        return None, None
    payload = read.envelope.payload
    if not isinstance(payload, Mapping):
        return None, None
    parsed = PublicStoryReservation.from_dict(payload)
    if parsed is None:
        return None, None
    return parsed, read.envelope.generation


async def read_game_day_reservation(
    db: AsyncSession,
    target_day: date | str,
    *,
    now: datetime | None = None,
) -> PublicStoryReservation | None:
    """Read a game day's reserved public stories, or `None` when absent/unreadable."""
    reservation, _ = await read_game_day_reservation_with_generation(db, target_day, now=now)
    return reservation


async def load_two_day_clues_for_mail(
    db: AsyncSession,
    *,
    mail_day_pt: date,
    schedule: Mapping[str, Any] | None = None,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
    hint_phrases: Iterable[str] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> GameDayClueSet:
    """Gather all D + D+1 clues from frozen packs, drafts, schedule, spares, and stock."""
    from app.utils.guess_daily import load_daily_schedule, synthesize_daily_schedule_day

    tomorrow_day = mail_day_pt + timedelta(days=1)
    sched = schedule if schedule is not None else load_daily_schedule()
    days_map = sched.get("days") or {}

    today_row = await db.scalar(
        select(GuessDailyEdition)
        .where(GuessDailyEdition.day_pt == mail_day_pt)
        .execution_options(populate_existing=True)
    )
    tomorrow_row = await db.scalar(
        select(GuessDailyEdition)
        .where(GuessDailyEdition.day_pt == tomorrow_day)
        .execution_options(populate_existing=True)
    )

    today_sched = days_map.get(mail_day_pt.isoformat())
    tomorrow_sched = days_map.get(tomorrow_day.isoformat())
    tomorrow_stock: Mapping[str, Any] | None = None
    if tomorrow_sched is None:
        tomorrow_stock = synthesize_daily_schedule_day(tomorrow_day, sched)

    tomorrow_draft = None
    if tomorrow_row is not None and isinstance(tomorrow_row.pack_json, Mapping):
        if tomorrow_row.pack_json.get("status") == "draft":
            tomorrow_draft = tomorrow_row.pack_json.get("draft_day_entry")

    return build_two_day_clue_set(
        today_pack=today_row.pack_json if today_row is not None else None,
        today_source_snapshot=today_row.source_snapshot if today_row is not None else None,
        today_schedule_entry=today_sched if isinstance(today_sched, Mapping) else None,
        tomorrow_pack=tomorrow_row.pack_json if tomorrow_row is not None else None,
        tomorrow_source_snapshot=tomorrow_row.source_snapshot if tomorrow_row is not None else None,
        tomorrow_schedule_entry=tomorrow_sched if isinstance(tomorrow_sched, Mapping) else None,
        tomorrow_draft_entry=tomorrow_draft if isinstance(tomorrow_draft, Mapping) else None,
        tomorrow_stock_entry=tomorrow_stock,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
        hint_phrases=hint_phrases,
        market_details=market_details,
    )


async def reserve_public_stories_for_mail(
    db: AsyncSession,
    *,
    mail_day_pt: date,
    candidates: Sequence[Mapping[str, Any]],
    email_artifacts: Mapping[str, Any] | None = None,
    schedule: Mapping[str, Any] | None = None,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
    hint_phrases: Iterable[str] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify against D + D+1 clues and reserve chosen stories under tomorrow's game lock."""
    from app.utils.guess_daily import _EDITION_LOCK_NS, _acquire_advisory_lock

    tomorrow_day = mail_day_pt + timedelta(days=1)
    stamp = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)

    # Lock tomorrow's game day so concurrent draft/freeze/replacement cannot race.
    await _acquire_advisory_lock(db, _EDITION_LOCK_NS, int(tomorrow_day.strftime("%Y%m%d")))

    clues = await load_two_day_clues_for_mail(
        db,
        mail_day_pt=mail_day_pt,
        schedule=schedule,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
        hint_phrases=hint_phrases,
        market_details=market_details,
    )

    for idx, cand in enumerate(candidates):
        hit = check_candidate_against_clues(
            cand,
            clues,
            matched_market_map=matched_market_map,
            market_to_event_map=market_to_event_map,
        )
        if hit:
            await db.rollback()
            return {
                "status": "refused",
                "reason": hit,
                "candidate_index": idx,
                "violations": [{"surface": f"candidate[{idx}]", "reason": hit, "match": str(cand.get("card_id") or cand.get("id") or "")}],
            }

    if email_artifacts:
        violations = scan_email_artifacts(
            clues,
            subject=str(email_artifacts.get("subject") or ""),
            preview=str(email_artifacts.get("preview") or ""),
            text_body=str(email_artifacts.get("text_body") or ""),
            html_body=str(email_artifacts.get("html_body") or ""),
            alt_texts=email_artifacts.get("alt_texts") or (),
            urls=email_artifacts.get("urls") or (),
            dated_answers=email_artifacts.get("dated_answers") or (),
            link_labels=email_artifacts.get("link_labels") or (),
            extra_texts=email_artifacts.get("extra_texts") or (),
        )
        if violations:
            await db.rollback()
            return {
                "status": "refused",
                "reason": violations[0]["reason"],
                "violations": violations,
            }

    existing, expected_gen = await read_game_day_reservation_with_generation(
        db, tomorrow_day, now=stamp
    )
    new_res = build_reservation_from_candidates(
        tomorrow_day.isoformat(),
        mail_day_pt.isoformat(),
        candidates,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
    )
    combined = existing.merge_with(new_res) if existing is not None else new_res

    envelope = DurableEnvelope.build(
        identity=reservation_identity(tomorrow_day),
        schema_version=GAME_DAY_RESERVATION_SCHEMA_VERSION,
        payload=combined.to_dict(),
        generated_at=stamp,
        complete=True,
        source="oddly_fun_spoiler_guard",
    )
    stage = await publish_cas_snapshot_in_txn(
        db, envelope, expected_generation=expected_gen
    )
    if stage.get("status") != "ok":
        await db.rollback()
        return {
            "status": "conflict_retry" if stage.get("status") == STATUS_CAS_MISS else "error",
            "reason": str(stage.get("status") or "error"),
            "detail": stage,
        }

    await db.commit()
    return {
        "status": "reserved",
        "tomorrow_day_pt": tomorrow_day.isoformat(),
        "reservation": combined.to_dict(),
    }
